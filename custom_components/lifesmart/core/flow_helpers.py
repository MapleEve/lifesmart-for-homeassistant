"""LifeSmart 配置流与选项流的通道校验、表单构造和辅助函数。

仅包含无状态工具、表单 schema 构造与客户端校验逻辑，不依赖 config_flow 或 core.hub。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_REGION,
    CONF_TYPE,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, selector
from homeassistant.helpers.selector import SelectSelectorMode

from .client.local_tcp_client import LifeSmartTCPClient, gateway_id
from .client.local_web_client import LifeSmartLocalWebClient
from .client.openapi_client import LifeSmartOpenAPIClient, authorized_server
from .config_state import resolve_cloud_region
from .const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_SVRRGNID,
    CONF_LIFESMART_SVRURL,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERPASSWORD,
    CONF_LIFESMART_USERTOKEN,
    CONF_LOCAL_WEB_GATEWAYS,
    CONN_TYPE_CLOUD_PUSH,
    CONN_TYPE_LOCAL_PUSH,
    CONN_TYPE_LOCAL_WEB,
    DEFAULT_LOCAL_PORT,
    DEFAULT_LOCAL_WEB_PORT,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DOMAIN,
    HUB_ID_KEY,
    LIFESMART_REGION_OPTIONS,
)
from .error_mapping import is_credential_error
from .exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
    LifeSmartConnectionError,
    LifeSmartResponseError,
)
from .ir_remotes import IR_TRANSMITTER_TYPES
from .log_redaction import get_logger

_LOGGER = get_logger(__name__)

# 与红外自动发现共享同一份红外发射器型号集合（保持 SPOT_TYPES 导出兼容）
SPOT_TYPES = IR_TRANSMITTER_TYPES

# 已移除的无效果旧选项键；保存通用设置时清理，旧条目加载时静默忽略
REMOVED_OPTION_KEYS = (
    "ai_include_agt",
    "ai_include_me",
    "ws_network_mode",
    "ws_heartbeat_interval",
    "ws_max_reconnect_attempts",
)

IR_CATEGORY_LABELS: dict[str, str] = {
    "tv": "电视机",
    "ac": "空调",
    "stb": "机顶盒",
    "dvd": "录像机",
    "box": "网络盒子",
    "fan": "风扇",
    "acl": "空气净化器",
    "custom": "自定义",
}


def auth_error(err: ConfigEntryAuthFailed) -> tuple[str, dict[str, str] | None]:
    """把认证异常转成表单错误的翻译键与占位符，不把服务端原文当作翻译键。

    登录接口的拒绝原因除密码错误外没有文档，显示服务端原文，不说成凭据错误；
    没有错误码的（本地校验不通过）与签名错误 10004 仍提示检查凭据。
    """
    if str(err) == "invalid_response":
        return "invalid_response", None
    cause = err.__cause__
    if (
        isinstance(cause, LifeSmartAuthError)
        and cause.code not in (None, 10004)
        and not is_credential_error(cause)
    ):
        return "login_rejected", {"reason": str(cause)}
    return "invalid_auth", None


def drop_server_address(data: dict[str, Any]) -> None:
    """去掉上次授权返回的服务地址，改按区域代码选择服务器。"""
    data.pop(CONF_LIFESMART_SVRURL, None)
    data.pop(CONF_LIFESMART_SVRRGNID, None)


def default_title(data: dict[str, Any]) -> str:
    """按连接类型生成条目的默认标题；没有类型键的是云端条目。"""
    if data.get(CONF_TYPE) == CONN_TYPE_LOCAL_PUSH:
        return f"Local Hub ({data.get(CONF_HOST)})"
    if data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
        return f"Local Web ({data.get(CONF_HOST)})"
    return f"LifeSmart ({data.get(CONF_LIFESMART_USERID)})"


def build_openapi_client(
    hass: HomeAssistant,
    config_data: dict[str, Any],
    *,
    client_cls: Any = LifeSmartOpenAPIClient,
) -> LifeSmartOpenAPIClient:
    """按条目云端配置构造 OpenAPI 客户端（用于遥控器查询等轻量请求）。"""
    return client_cls(
        hass,
        resolve_cloud_region(config_data),
        config_data.get(CONF_LIFESMART_APPKEY),
        config_data.get(CONF_LIFESMART_APPTOKEN),
        config_data.get(CONF_LIFESMART_USERTOKEN),
        config_data.get(CONF_LIFESMART_USERID),
        svrurl=config_data.get(CONF_LIFESMART_SVRURL),
    )


async def validate_cloud_input(
    hass: HomeAssistant,
    data: dict[str, Any],
    *,
    client_cls: Any = LifeSmartOpenAPIClient,
) -> dict[str, Any]:
    """验证云端配置是否可连接 LifeSmart 服务，成功返回标题与归一化数据。"""
    if data.get(CONF_LIFESMART_AUTH_METHOD) == "token":
        # 选择令牌方式时丢弃条目中遗留的密码，不再用它登录或保存
        data.pop(CONF_LIFESMART_USERPASSWORD, None)

    try:
        client = client_cls(
            hass,
            resolve_cloud_region(data),
            data.get(CONF_LIFESMART_APPKEY),
            data.get(CONF_LIFESMART_APPTOKEN),
            data.get(CONF_LIFESMART_USERTOKEN),
            data.get(CONF_LIFESMART_USERID),
            user_password=data.get(CONF_LIFESMART_USERPASSWORD),
            svrurl=data.get(CONF_LIFESMART_SVRURL),
            svrrgnid=data.get(CONF_LIFESMART_SVRRGNID),
        )

        if data.get(CONF_LIFESMART_USERPASSWORD):
            _LOGGER.info("Attempting login with user password...")
            login_response = await client.login_async()
            if not login_response:
                _LOGGER.error("Authentication failed with provided password.")
                raise ConfigEntryAuthFailed("invalid_auth")
            _LOGGER.info("Login successful, obtained user token.")
            data[CONF_LIFESMART_USERTOKEN] = login_response.get(
                "usertoken", data.get(CONF_LIFESMART_USERTOKEN, "")
            )
            if "rgn" not in login_response:
                _LOGGER.error("Login response missing required rgn field.")
                raise LifeSmartAuthError("invalid_response")
            data[CONF_REGION] = login_response["rgn"]
            drop_server_address(data)
            data.update(authorized_server(login_response))
            # 同步 API 返回的规范化 userid。
            if "userid" in login_response:
                data[CONF_LIFESMART_USERID] = login_response.get(
                    "userid", data.get(CONF_LIFESMART_USERID, "")
                )

        devices = await client.async_get_all_devices()

        if not isinstance(devices, list):
            _LOGGER.error("API did not return a valid devices list: %s", devices)
            raise ConfigEntryAuthFailed("invalid_response")
        if len(devices) == 0:
            _LOGGER.warning("No devices found for this user.")

        return {
            "title": default_title(data),
            "data": data,
        }
    except ConfigEntryAuthFailed:
        raise
    except LifeSmartAuthError as e:
        _LOGGER.error("Authentication failed: %s", e)
        raise ConfigEntryAuthFailed(str(e)) from e
    except Exception as e:
        _LOGGER.error("Unknown error during validation: %s", str(e), exc_info=True)
        raise ConfigEntryNotReady("Unknown error during validation") from e


async def check_local_login(
    data: dict[str, Any],
    *,
    client_cls: Any = LifeSmartTCPClient,
) -> set[str]:
    """登录一次 8888 网关，返回登录回包给出的网关标识。"""
    try:
        dev = client_cls(
            data[CONF_HOST],
            data[CONF_PORT],
            data[CONF_USERNAME],
            data[CONF_PASSWORD],
        )
        await dev.check_login()
    except (ConnectionResetError, asyncio.InvalidStateError) as e:
        _LOGGER.error(
            "Local connection failed, likely due to invalid credentials: %s", e
        )
        raise ConfigEntryAuthFailed("invalid_auth") from e
    except (asyncio.TimeoutError, OSError) as e:
        _LOGGER.error("Local connection error: %s", e)
        raise ConfigEntryNotReady("cannot_connect") from e
    except Exception as e:
        _LOGGER.error(
            "Local input validation encountered an unknown error: %s",
            str(e),
            exc_info=True,
        )
        raise ConfigEntryNotReady("unknown") from e
    return dev.gateway_ids


def local_web_client(
    hass: HomeAssistant,
    data: dict[str, Any],
    *,
    client_cls: Any = LifeSmartLocalWebClient,
) -> LifeSmartLocalWebClient:
    """构造本地 Web 通道客户端。"""
    return client_cls(
        hass,
        data[CONF_HOST],
        data.get(CONF_PORT, DEFAULT_LOCAL_WEB_PORT),
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
    )


async def validate_local_web_input(
    hass: HomeAssistant,
    data: dict[str, Any],
    *,
    client_factory: Callable[[HomeAssistant, dict[str, Any]], Any] = local_web_client,
) -> tuple[list[dict[str, Any]], str | None]:
    """取一次设备表校验本地 Web 配置，返回（设备表, 错误键）。

    日志只记异常类型，不带请求内容。
    """
    try:
        devices = await client_factory(hass, data).async_get_all_devices()
    except LifeSmartAuthError:
        return [], "invalid_auth"
    except LifeSmartConnectionError:
        return [], "cannot_connect"
    except LifeSmartResponseError:
        return [], "invalid_response"
    except LifeSmartAPIError as err:
        # 兜底兼容直接抛出带/不带 __cause__ 的通用 LifeSmartAPIError
        return [], "cannot_connect" if err.__cause__ else "invalid_response"
    except Exception as err:
        _LOGGER.error("本地 Web 校验发生未知错误: %s", type(err).__name__)
        return [], "unknown"
    return devices, None


def password_selector() -> selector.TextSelector:
    """构造密码输入框选择器。"""
    return selector.TextSelector(selector.TextSelectorConfig(type="password"))


def dropdown_selector(
    options: list[Any],
    *,
    translation_key: str | None = None,
    custom_value: bool = False,
) -> selector.SelectSelector:
    """构造下拉选择器；仅在需要时填入可选键以保持配置字典一致。"""
    config: dict[str, Any] = {
        "options": options,
        "mode": SelectSelectorMode.DROPDOWN,
    }
    if translation_key is not None:
        config["translation_key"] = translation_key
    if custom_value:
        config["custom_value"] = True
    return selector.SelectSelector(selector.SelectSelectorConfig(**config))


def connection_schema(values: dict[str, Any], default_port: int) -> vol.Schema:
    """本地条目重新配置的表单；密码不回显。"""
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=values.get(CONF_PORT, default_port)): int,
            vol.Required(CONF_USERNAME, default=values.get(CONF_USERNAME, "")): str,
            vol.Required(CONF_PASSWORD): password_selector(),
        }
    )


def user_step_schema() -> vol.Schema:
    """连接方式选择表单。"""
    return vol.Schema(
        {
            vol.Required(
                CONF_TYPE, default=CONN_TYPE_CLOUD_PUSH
            ): dropdown_selector(
                [
                    CONN_TYPE_LOCAL_PUSH,
                    CONN_TYPE_CLOUD_PUSH,
                    CONN_TYPE_LOCAL_WEB,
                ],
                translation_key="connection_type",
            )
        }
    )


def local_step_schema(values: dict[str, Any], *, is_reauth: bool) -> vol.Schema:
    """本地 8888 连接表单；重新认证时不展示主机与端口。"""
    address = {
        vol.Required(CONF_HOST, default=""): str,
        vol.Required(CONF_PORT, default=DEFAULT_LOCAL_PORT): int,
    }
    username = values.get(CONF_USERNAME, "admin")
    password_key = (
        vol.Required(CONF_PASSWORD)
        if is_reauth
        else vol.Required(CONF_PASSWORD, default="admin")
    )
    return vol.Schema(
        {
            **({} if is_reauth else address),
            vol.Required(CONF_USERNAME, default=username): str,
            password_key: password_selector(),
        }
    )


def local_web_step_schema(
    values: dict[str, Any], discovered: list[Any]
) -> vol.Schema:
    """本地 Web 添加表单；有局域网发现结果时提供可手工输入的下拉框。"""
    host_field: Any = str
    if discovered:
        host_field = dropdown_selector(
            [
                {
                    "value": gateway.host,
                    "label": f"{gateway.name or gateway.model} "
                    f"({gateway.host}, {gateway.serial})",
                }
                for gateway in discovered
            ],
            custom_value=True,
        )
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): host_field,
            vol.Required(
                CONF_PORT, default=values.get(CONF_PORT, DEFAULT_LOCAL_WEB_PORT)
            ): int,
            vol.Required(CONF_USERNAME, default=values.get(CONF_USERNAME, "")): str,
            vol.Required(CONF_PASSWORD): password_selector(),
        }
    )


def local_web_reauth_schema(username: str) -> vol.Schema:
    """本地 Web 重新登录表单。"""
    return vol.Schema(
        {
            vol.Required(CONF_USERNAME, default=username): str,
            vol.Required(CONF_PASSWORD): password_selector(),
        }
    )


def cloud_step_schema(defaults: dict[str, Any]) -> vol.Schema:
    """云端配置第一步表单：凭据基础信息、区域与认证方式。"""
    return vol.Schema(
        {
            vol.Required(
                CONF_LIFESMART_APPKEY,
                default=defaults.get(CONF_LIFESMART_APPKEY, ""),
            ): str,
            vol.Required(
                CONF_LIFESMART_APPTOKEN,
                default=defaults.get(CONF_LIFESMART_APPTOKEN, ""),
            ): str,
            vol.Required(
                CONF_LIFESMART_USERID,
                default=defaults.get(CONF_LIFESMART_USERID, ""),
            ): str,
            vol.Required(
                CONF_REGION, default=defaults.get(CONF_REGION, "cn2")
            ): dropdown_selector(LIFESMART_REGION_OPTIONS, translation_key="region"),
            vol.Required(
                CONF_LIFESMART_AUTH_METHOD,
                default=defaults.get(CONF_LIFESMART_AUTH_METHOD, "token"),
            ): dropdown_selector(["token", "password"], translation_key="auth_method"),
        }
    )


def cloud_token_schema(defaults: dict[str, Any]) -> vol.Schema:
    """云端配置第二步：用户令牌输入表单。"""
    return vol.Schema(
        {
            vol.Required(
                CONF_LIFESMART_USERTOKEN,
                default=defaults.get(CONF_LIFESMART_USERTOKEN, ""),
            ): str
        }
    )


def cloud_password_schema() -> vol.Schema:
    """云端配置第二步：用户密码输入表单。"""
    return vol.Schema({vol.Required(CONF_LIFESMART_USERPASSWORD): password_selector()})


def main_params_schema(options_data: dict[str, Any]) -> vol.Schema:
    """选项流通用设置表单。"""
    return vol.Schema(
        {
            vol.Optional(
                CONF_EXCLUDE_ITEMS,
                default=options_data.get(CONF_EXCLUDE_ITEMS, ""),
            ): str,
            vol.Optional(
                CONF_EXCLUDE_AGTS,
                default=options_data.get(CONF_EXCLUDE_AGTS, ""),
            ): str,
        }
    )


def auth_params_schema(default_method: str) -> vol.Schema:
    """选项流认证方式选择表单。"""
    return vol.Schema(
        {
            vol.Required(
                CONF_LIFESMART_AUTH_METHOD, default=default_method
            ): dropdown_selector(["token", "password"], translation_key="auth_method")
        }
    )


def auth_token_schema() -> vol.Schema:
    """选项流更新令牌表单。"""
    return vol.Schema({vol.Required(CONF_LIFESMART_USERTOKEN): str})


def auth_password_schema() -> vol.Schema:
    """选项流更新密码表单。"""
    return vol.Schema({vol.Required(CONF_LIFESMART_USERPASSWORD): password_selector()})


def add_remote_schema() -> vol.Schema:
    """选项流添加云端红外遥控器第 1 步表单。"""
    return vol.Schema(
        {
            vol.Required("remote_name"): str,
            vol.Required(
                "hub_id"
            ): str,  # NOTE(低优先级): 后续可改为设备选择器下拉框，需 HA selector API 支持
            vol.Required("device_id"): str,  # SPOT设备的me ID
        }
    )


def select_category_schema(
    categories: list[str],
    *,
    label_fn: Callable[[str], str] | None = None,
) -> vol.Schema:
    """选项流选择红外设备类别下拉表单。"""
    resolve_label = label_fn or get_category_label
    category_options = [
        {"value": cat, "label": resolve_label(cat)} for cat in categories
    ]
    return vol.Schema({vol.Required("category"): dropdown_selector(category_options)})


def select_category_fallback_schema() -> vol.Schema:
    """选项流获取类别失败时的手工输入回退表单。"""
    return vol.Schema({vol.Required("category"): str})


def select_brand_schema(brands: dict[str, Any]) -> vol.Schema:
    """选项流选择红外品牌下拉表单。"""
    brand_options = [{"value": name, "label": name} for name in brands.keys()]
    return vol.Schema({vol.Required("brand"): dropdown_selector(brand_options)})


def select_model_schema(models: list[Any]) -> vol.Schema:
    """选项流选择红外型号下拉表单。"""
    model_options = [{"value": idx, "label": f"型号 {idx}"} for idx in models]
    return vol.Schema({vol.Required("idx"): dropdown_selector(model_options)})


def local_remote_schema(
    remotes: dict[str, dict[str, Any]],
    spots: dict[str, dict[str, Any]],
) -> vol.Schema:
    """选项流本地 Web 选择已有遥控器与超级碗表单。"""
    return vol.Schema(
        {
            vol.Required("ai"): dropdown_selector(
                [
                    {
                        "value": ai,
                        "label": f"{info.get('name') or ai} "
                        f"({info['category']} {info.get('brand', '')})",
                    }
                    for ai, info in remotes.items()
                ]
            ),
            vol.Required("spot"): dropdown_selector(
                [
                    {
                        "value": key,
                        "label": f"{device.get(DEVICE_NAME_KEY) or ''} "
                        f"({device[DEVICE_ID_KEY]})",
                    }
                    for key, device in spots.items()
                ]
            ),
            vol.Optional("remote_name"): str,
        }
    )


def local_web_gateways(devices: list[dict[str, Any]]) -> set[str]:
    """从本地 Web 设备表提取非空网关标识集合。"""
    return {
        device[HUB_ID_KEY]
        for device in devices
        if isinstance(device, dict) and device.get(HUB_ID_KEY)
    }


def is_same_local_web_gateway(
    entry: config_entries.ConfigEntry, gateways: set[str]
) -> bool:
    """原条目记录了网关且新结果非空时必须有交集；取不到时不误拒。"""
    old = set(entry.data.get(CONF_LOCAL_WEB_GATEWAYS, []))
    return not (old and gateways and not old & gateways)


def registered_local_gateways(
    hass: HomeAssistant, entry: config_entries.ConfigEntry
) -> set[str]:
    """更新前本条目连接的 8888 网关；取不到时为空。"""
    if (
        entry.state is config_entries.ConfigEntryState.LOADED
        and hasattr(entry, "runtime_data")
        and entry.runtime_data is not None
    ):
        agts = [d.get(HUB_ID_KEY) for d in entry.runtime_data.get_devices()]
    else:
        registry = dr.async_get(hass)
        agts = [
            identifier[1]
            for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
            for identifier in device.identifiers
            if identifier[0] == DOMAIN
        ]
    return {gateway_id(agt) for agt in agts if agt}


def is_same_local_gateway(
    hass: HomeAssistant, entry: config_entries.ConfigEntry, gateways: set[str]
) -> bool:
    """新旧两边的 8888 网关标识都取得到且没有交集时才认定换了网关。"""
    old = registered_local_gateways(hass, entry)
    return not (old and gateways and not old & gateways)


def is_same_cloud_account(
    entry: config_entries.ConfigEntry,
    typed_userid: Any,
    data: dict[str, Any],
) -> bool:
    """判断验证通过的云端新配置是否属于原条目的账号。

    账号按条目里的用户 ID 判断，不看唯一标识（历史上有 appkey、空、userid 三种）。
    填写值或登录返回的用户 ID 与原值相同即为同一账号；条目没有用户 ID 时判断
    不了，放行。
    """
    old = entry.data.get(CONF_LIFESMART_USERID)
    return not old or old in (typed_userid, data.get(CONF_LIFESMART_USERID))


@callback
def async_update_and_reload(
    hass: HomeAssistant,
    entry: config_entries.ConfigEntry,
    data: dict[str, Any],
    *,
    retitle: bool = False,
) -> None:
    """保存已验证的条目数据并使其生效，只重载一次。

    retitle 时，仍是默认值的标题随新数据更新，用户改过的不动。

    条目已加载、带更新监听器且数据有变化时由更新监听器重载；未加载、没有监听器或
    数据没有变化时监听器不会触发重载（但推送可能因凭据失效暂停），在这里调度一次
    重载。监听器在更新时就开始重载并改变条目状态，所以先记下更新前的状态。
    """
    was_loaded = entry.state is config_entries.ConfigEntryState.LOADED
    has_listener = bool(entry.update_listeners)
    changes: dict[str, Any] = {"data": data}
    if retitle and entry.title == default_title(entry.data):
        changes["title"] = default_title(data)
    changed = hass.config_entries.async_update_entry(entry, **changes)
    if not (changed and was_loaded and has_listener):
        hass.config_entries.async_schedule_reload(entry.entry_id)


def build_remote_id(remotes: dict[str, Any], remote: dict[str, Any]) -> str:
    """生成遥控器保存键；同型号另一遥控器追加序号，已有键保持不变。"""
    base = f"{remote['category']}_{remote['brand']}_{remote['idx']}"
    remote_id, number = base, 1
    while remote_id in remotes and any(
        remotes[remote_id].get(key) != remote[key]
        for key in ("name", "hub_id", "device_id")
    ):
        number += 1
        remote_id = f"{base}_{number}"
    return remote_id


def get_category_label(category: str) -> str:
    """获取设备类别的显示名称。"""
    return IR_CATEGORY_LABELS.get(category, category)
