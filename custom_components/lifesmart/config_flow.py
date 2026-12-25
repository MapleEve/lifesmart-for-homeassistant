import asyncio
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import (
    CONF_TYPE,
    CONF_HOST,
    CONF_PORT,
    CONF_REGION,
    CONF_USERNAME,
    CONF_PASSWORD,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult, AbortFlow
from homeassistant.exceptions import ConfigEntryNotReady, ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr, selector
from homeassistant.helpers.selector import SelectSelectorMode

from .core.client.local_tcp_client import LifeSmartTCPClient, gateway_id
from .core.client.local_web_client import LifeSmartLocalWebClient
from .core.client.openapi_client import LifeSmartOpenAPIClient, authorized_server
from .core.config_state import ConfigFlowStateManager, resolve_cloud_region
from .core.const import (
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_SVRRGNID,
    CONF_LIFESMART_SVRURL,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERTOKEN,
    CONF_LIFESMART_USERPASSWORD,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LOCAL_WEB_GATEWAYS,
    CONN_TYPE_LOCAL_WEB,
    DEFAULT_LOCAL_PORT,
    DEFAULT_LOCAL_WEB_PORT,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
    DOMAIN,
    LIFESMART_REGION_OPTIONS,
)
from .core.error_mapping import get_error_advice
from .core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
    LifeSmartConnectionError,
    LifeSmartResponseError,
)
from .core.hub import is_credential_error
from .core.local_web_discovery import async_discover_gateways
from .core.log_redaction import get_logger
from .core.platform.platform_detection import safe_get

_LOGGER = get_logger(__name__)

# 能发红外的超级碗型号
_SPOT_TYPES = frozenset({"MSL_IRCTL", "OD_WE_IRCTL", "SL_SPOT", "SL_P_IR"})

# 已移除的无效果旧选项键；保存通用设置时清理，旧条目加载时静默忽略
_REMOVED_OPTION_KEYS = (
    "ai_include_agt",
    "ai_include_me",
    "ws_network_mode",
    "ws_heartbeat_interval",
    "ws_max_reconnect_attempts",
)


def _auth_error(err: ConfigEntryAuthFailed) -> tuple[str, dict[str, str] | None]:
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


def _drop_server_address(data: dict[str, Any]) -> None:
    """去掉上次授权返回的服务地址，改按区域代码选择服务器。"""
    data.pop(CONF_LIFESMART_SVRURL, None)
    data.pop(CONF_LIFESMART_SVRRGNID, None)


def _default_title(data: dict[str, Any]) -> str:
    """按连接类型生成条目的默认标题；没有类型键的是云端条目。"""
    if data.get(CONF_TYPE) == config_entries.CONN_CLASS_LOCAL_PUSH:
        return f"Local Hub ({data.get(CONF_HOST)})"
    if data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
        return f"Local Web ({data.get(CONF_HOST)})"
    return f"LifeSmart ({data.get(CONF_LIFESMART_USERID)})"


async def validate_input(hass: HomeAssistant, data: dict[str, Any]):
    """
    验证用户输入允许我们连接到LifeSmart服务。

    Args:
        hass: Home Assistant核心实例
        data: 用户输入的配置数据

    Returns:
        验证成功时返回包含连接信息的字典

    Raises:
        vol.Invalid: 当配置数据验证失败时
        ConfigEntryAuthFailed: 当认证失败时
    """
    # 注意：这个函数现在只在成功时返回值，失败时直接抛出异常
    # 错误处理逻辑移至调用方 (各个 step 中)
    if data.get(CONF_LIFESMART_AUTH_METHOD) == "token":
        # 选择令牌方式时丢弃条目中遗留的密码，不再用它登录或保存
        data.pop(CONF_LIFESMART_USERPASSWORD, None)

    try:
        client = LifeSmartOpenAPIClient(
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
            _drop_server_address(data)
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
            "title": _default_title(data),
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


async def validate_local_input(
    hass: HomeAssistant, data: dict[str, Any]
) -> dict[str, Any]:
    """
    验证用户输入的本地连接配置。

    Args:
        hass: Home Assistant核心实例
        data: 用户输入的本地连接配置数据

    Returns:
        验证成功时返回包含本地连接信息的字典

    Raises:
        vol.Invalid: 当配置数据验证失败时
        ConfigEntryNotReady: 当本地连接测试失败时
    """
    await _check_local_login(data)
    return data


async def _check_local_login(data: dict[str, Any]) -> set[str]:
    """登录一次 8888 网关，返回登录回包给出的网关标识。"""
    try:
        dev = LifeSmartTCPClient(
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


def _local_web_client(
    hass: HomeAssistant, data: dict[str, Any]
) -> LifeSmartLocalWebClient:
    return LifeSmartLocalWebClient(
        hass,
        data[CONF_HOST],
        data.get(CONF_PORT, DEFAULT_LOCAL_WEB_PORT),
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
    )


async def _validate_local_web(
    hass: HomeAssistant, data: dict[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    """取一次设备表校验本地 Web 配置，返回（设备表, 错误键）。

    日志只记异常类型，不带请求内容。
    """
    try:
        devices = await _local_web_client(hass, data).async_get_all_devices()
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


def _password_selector() -> selector.TextSelector:
    return selector.TextSelector(selector.TextSelectorConfig(type="password"))


def _connection_schema(values: dict[str, Any], default_port: int) -> vol.Schema:
    """本地条目重新配置的表单；密码不回显。"""
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=values.get(CONF_PORT, default_port)): int,
            vol.Required(CONF_USERNAME, default=values.get(CONF_USERNAME, "")): str,
            vol.Required(CONF_PASSWORD): _password_selector(),
        }
    )


def _local_web_gateways(devices: list[dict[str, Any]]) -> set[str]:
    """从本地 Web 设备表提取非空网关标识集合。"""
    return {
        device[HUB_ID_KEY]
        for device in devices
        if isinstance(device, dict) and device.get(HUB_ID_KEY)
    }


def _is_same_local_web_gateway(
    entry: config_entries.ConfigEntry, gateways: set[str]
) -> bool:
    """原条目记录了网关且新结果非空时必须有交集；取不到时不误拒。"""
    old = set(entry.data.get(CONF_LOCAL_WEB_GATEWAYS, []))
    return not (old and gateways and not old & gateways)


@callback
def _async_update_and_reload(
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
    if retitle and entry.title == _default_title(entry.data):
        changes["title"] = _default_title(data)
    changed = hass.config_entries.async_update_entry(entry, **changes)
    if not (changed and was_loaded and has_listener):
        hass.config_entries.async_schedule_reload(entry.entry_id)


@config_entries.HANDLERS.register(DOMAIN)
class LifeSmartConfigFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """处理 LifeSmart 配置流程。"""

    VERSION = 1
    _reauth_entry: config_entries.ConfigEntry | None = None
    _reconfigure_entry: config_entries.ConfigEntry | None = None

    def __init__(self) -> None:
        """初始化配置流程状态。"""
        super().__init__()
        # 使用新的状态管理器替代简单的config_data字典
        self._state = ConfigFlowStateManager.create_state()
        # 本次流程搜到的本地网关；None 表示还没有搜过
        self._discovered = None

    # 统一的流程结束处理函数
    async def _async_finish_flow(self, validation_result: dict[str, Any]) -> FlowResult:
        """统一处理配置流程的最后一步，区分首次设置、重新认证和重新配置。"""
        if self._reconfigure_entry:
            return self._async_finish_cloud_update(
                self._reconfigure_entry,
                validation_result["data"],
                reason="reconfigure_successful",
                retitle=True,
            )

        # 检查是否处于重新认证流程
        if self._reauth_entry:
            _LOGGER.info("Re-authentication successful, updating config entry...")
            data = safe_get(validation_result, "data", default={})
            if (
                self._reauth_entry.data.get(
                    CONF_TYPE, config_entries.CONN_CLASS_CLOUD_PUSH
                )
                == config_entries.CONN_CLASS_CLOUD_PUSH
            ):
                return self._async_finish_cloud_update(
                    self._reauth_entry,
                    data,
                    reason="reauth_successful",
                    retitle=False,
                )
            _async_update_and_reload(self.hass, self._reauth_entry, data)
            return self.async_abort(reason="reauth_successful")

        # 检查此用户是否已配置
        userid = safe_get(validation_result, "data", CONF_LIFESMART_USERID, default="")
        if userid:
            await self.async_set_unique_id(userid)
        self._abort_if_unique_id_configured()

        # 首次设置，创建新的配置条目
        _LOGGER.info("Initial setup successful, creating new config entry...")
        return self.async_create_entry(
            title=validation_result["title"], data=validation_result["data"]
        )

    def _is_same_cloud_account(
        self, entry: config_entries.ConfigEntry, data: dict[str, Any]
    ) -> bool:
        """判断验证通过的云端新配置是否属于原条目的账号。

        账号按条目里的用户 ID 判断，不看唯一标识（历史上有 appkey、空、userid 三种）。
        填写值或登录返回的用户 ID 与原值相同即为同一账号；条目没有用户 ID 时判断
        不了，放行。
        """
        old = entry.data.get(CONF_LIFESMART_USERID)
        typed = self._state.config_data.get(CONF_LIFESMART_USERID)
        return not old or old in (typed, data.get(CONF_LIFESMART_USERID))

    @callback
    def _async_finish_cloud_update(
        self,
        entry: config_entries.ConfigEntry,
        data: dict[str, Any],
        *,
        reason: str,
        retitle: bool,
    ) -> FlowResult:
        """验证通过的云端新配置：同一账号才保存；条目唯一标识不改写，且只重载一次。"""
        if not self._is_same_cloud_account(entry, data):
            return self.async_abort(reason="wrong_account")
        _async_update_and_reload(self.hass, entry, data, retitle=retitle)
        return self.async_abort(reason=reason)

    def _cloud_input(self) -> dict[str, Any]:
        """交给 validate_input 的数据。

        它会就地写入登录结果；重新认证与重新配置时给副本，保留用户填写的账号供比较。
        """
        data = self._state.config_data
        return (
            dict(data)
            if (self._reauth_entry or self._reconfigure_entry)
            else data
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """HA 的"重新配置"入口：按连接类型进入对应表单。"""
        entry = self._get_reconfigure_entry()
        self._reconfigure_entry = entry
        if entry.data.get(CONF_TYPE) == config_entries.CONN_CLASS_LOCAL_PUSH:
            return await self.async_step_reconfigure_local()
        if entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
            return await self.async_step_reconfigure_local_web()
        self._state = ConfigFlowStateManager.create_reauth_state(entry)
        return await self.async_step_cloud()

    def _registered_gateways(
        self, entry: config_entries.ConfigEntry
    ) -> set[str]:
        """更新前本条目连接的 8888 网关；取不到时为空。"""
        if (
            entry.state is config_entries.ConfigEntryState.LOADED
            and hasattr(entry, "runtime_data")
            and entry.runtime_data is not None
        ):
            agts = [d.get(HUB_ID_KEY) for d in entry.runtime_data.get_devices()]
        else:
            registry = dr.async_get(self.hass)
            agts = [
                identifier[1]
                for device in dr.async_entries_for_config_entry(
                    registry, entry.entry_id
                )
                for identifier in device.identifiers
                if identifier[0] == DOMAIN
            ]
        return {gateway_id(agt) for agt in agts if agt}

    def _is_same_local_gateway(
        self, entry: config_entries.ConfigEntry, gateways: set[str]
    ) -> bool:
        """新旧两边的 8888 网关标识都取得到且没有交集时才认定换了网关。"""
        old = self._registered_gateways(entry)
        return not (old and gateways and not old & gateways)

    async def async_step_reconfigure_local(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """改 8888 网关的地址、端口和账号密码。

        新旧两边的网关标识都取得到且没有交集时才认定换了网关。
        """
        errors = {}
        entry = self._reconfigure_entry
        if user_input is not None:
            data = {**entry.data, **user_input}
            try:
                gateways = await _check_local_login(data)
            except ConfigEntryAuthFailed:
                errors["base"] = "invalid_auth"
            except ConfigEntryNotReady as err:
                errors["base"] = str(err)
            else:
                if not self._is_same_local_gateway(entry, gateways):
                    return self.async_abort(reason="wrong_gateway")
                _async_update_and_reload(self.hass, entry, data, retitle=True)
                return self.async_abort(reason="reconfigure_successful")

        return self.async_show_form(
            step_id="reconfigure_local",
            data_schema=_connection_schema(
                user_input or entry.data, DEFAULT_LOCAL_PORT
            ),
            errors=errors,
        )

    async def async_step_reconfigure_local_web(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """改本地 Web 网关的地址、端口和账号密码。"""
        errors = {}
        entry = self._reconfigure_entry
        if user_input is not None:
            data = {**entry.data, **user_input}
            devices, error = await _validate_local_web(self.hass, data)
            if error is None and not devices:
                error = "local_web_no_devices"
            if error is None:
                gateways = _local_web_gateways(devices)
                if not _is_same_local_web_gateway(entry, gateways):
                    return self.async_abort(reason="wrong_gateway")
                data[CONF_LOCAL_WEB_GATEWAYS] = sorted(gateways)
                _async_update_and_reload(self.hass, entry, data, retitle=True)
                return self.async_abort(reason="reconfigure_successful")
            errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure_local_web",
            data_schema=_connection_schema(
                user_input or entry.data, DEFAULT_LOCAL_WEB_PORT
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理配置流程的入口步骤。"""
        if user_input is not None:
            if user_input[CONF_TYPE] == config_entries.CONN_CLASS_LOCAL_PUSH:
                return await self.async_step_local()
            if user_input[CONF_TYPE] == CONN_TYPE_LOCAL_WEB:
                return await self.async_step_local_web()
            return await self.async_step_cloud()

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_TYPE, default=config_entries.CONN_CLASS_CLOUD_PUSH
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            config_entries.CONN_CLASS_LOCAL_PUSH,
                            config_entries.CONN_CLASS_CLOUD_PUSH,
                            CONN_TYPE_LOCAL_WEB,
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="connection_type",
                    )
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_local(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理本地连接配置；重新认证时只填用户名和密码，网关地址沿用条目。"""
        errors = {}
        entry = self._reauth_entry
        if user_input is not None:
            merged = {**entry.data, **user_input} if entry else user_input
            try:
                if entry:
                    gateways = await _check_local_login(merged)
                    if not self._is_same_local_gateway(entry, gateways):
                        return self.async_abort(reason="wrong_gateway")
                    return await self._async_finish_flow({"data": merged})
                await validate_local_input(self.hass, merged)
                data = {
                    **merged,
                    CONF_TYPE: config_entries.CONN_CLASS_LOCAL_PUSH,
                }
                return self.async_create_entry(title=_default_title(data), data=data)
            except (asyncio.TimeoutError, ConnectionRefusedError, ConfigEntryNotReady):
                errors["base"] = "cannot_connect"
            except ConfigEntryAuthFailed:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("本地连接流程发生未知错误")
                errors["base"] = "unknown"

        address = {
            vol.Required(CONF_HOST, default=""): str,
            vol.Required(CONF_PORT, default=DEFAULT_LOCAL_PORT): int,
        }
        values = user_input or (entry.data if entry else {})
        username = values.get(CONF_USERNAME, "admin")
        password_key = (
            vol.Required(CONF_PASSWORD)
            if entry
            else vol.Required(CONF_PASSWORD, default="admin")
        )
        local_schema = vol.Schema(
            {
                **({} if entry else address),
                vol.Required(CONF_USERNAME, default=username): str,
                password_key: _password_selector(),
            }
        )
        return self.async_show_form(
            step_id="local", data_schema=local_schema, errors=errors
        )

    async def async_step_local_web(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """添加本地 Web 网关：搜到的网关列为可选项，地址也可以手工填。"""
        errors = {}
        if user_input is not None:
            devices, error = await _validate_local_web(self.hass, user_input)
            if error is None and not devices:
                # 设备表里没有设备时认不出网关，不建条目
                error = "local_web_no_devices"
            if error is None:
                return await self._async_add_local_web(user_input, devices)
            errors["base"] = error

        if self._discovered is None:
            self._discovered = await async_discover_gateways()

        values = user_input or {}
        host_field: Any = str
        if self._discovered:
            host_field = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        {
                            "value": gateway.host,
                            "label": f"{gateway.name or gateway.model} "
                            f"({gateway.host}, {gateway.serial})",
                        }
                        for gateway in self._discovered
                    ],
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): host_field,
                vol.Required(
                    CONF_PORT, default=values.get(CONF_PORT, DEFAULT_LOCAL_WEB_PORT)
                ): int,
                vol.Required(
                    CONF_USERNAME, default=values.get(CONF_USERNAME, "")
                ): str,
                vol.Required(CONF_PASSWORD): _password_selector(),
            }
        )
        return self.async_show_form(
            step_id="local_web", data_schema=schema, errors=errors
        )

    async def _async_add_local_web(
        self, user_input: dict[str, Any], devices: list[dict[str, Any]]
    ) -> FlowResult:
        """建本地 Web 条目；与已有条目有相同网关时改为更新它的地址和账号。"""
        gateways = sorted({device[HUB_ID_KEY] for device in devices})
        # 网关集合取自条目数据：等待重试的条目没有 hub，拿不到设备表
        existing = next(
            (
                entry
                for entry in self._async_current_entries()
                if entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB
                and set(gateways) & set(entry.data.get(CONF_LOCAL_WEB_GATEWAYS, []))
            ),
            None,
        )
        if existing:
            await self.async_set_unique_id(existing.unique_id)
            # 已加载的条目由 update listener 重载；等待重试的没有 listener，在此重载
            self._abort_if_unique_id_configured(
                updates=user_input,
                reload_on_update=existing.state
                is config_entries.ConfigEntryState.SETUP_RETRY,
                error="local_web_updated",
            )

        await self.async_set_unique_id(f"{CONN_TYPE_LOCAL_WEB}_{gateways[0]}")
        self._abort_if_unique_id_configured()
        data = {
            **user_input,
            CONF_TYPE: CONN_TYPE_LOCAL_WEB,
            CONF_LOCAL_WEB_GATEWAYS: gateways,
        }
        return self.async_create_entry(title=_default_title(data), data=data)

    async def async_step_local_web_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """本地 Web 重新登录：只填用户名和密码，地址沿用条目。"""
        errors = {}
        entry = self._reauth_entry
        data = entry.data
        if user_input is not None:
            data = {**data, **user_input}
            devices, error = await _validate_local_web(self.hass, data)
            if error is None:
                gateways = _local_web_gateways(devices)
                if not _is_same_local_web_gateway(entry, gateways):
                    return self.async_abort(reason="wrong_gateway")
                return await self._async_finish_flow({"data": data})
            errors["base"] = error

        return self.async_show_form(
            step_id="local_web_reauth",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=data[CONF_USERNAME]): str,
                    vol.Required(CONF_PASSWORD): _password_selector(),
                }
            ),
            errors=errors,
        )

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理云端配置第一步：基础信息和认证方式。"""
        try:
            # 使用状态管理器的统一状态管理
            entry = self._reauth_entry or self._reconfigure_entry
            base_config = entry.data.copy() if entry else {}
            errors = {}

            if user_input is not None:
                # 使用状态管理器更新配置，会自动验证
                try:
                    self._state.update_config(base_config, user_input)
                except vol.Invalid:
                    errors["base"] = "invalid_auth"

            if user_input is not None and not errors:
                # 重新认证或重新配置时换了区域或账号，原账号的服务地址不再适用
                if any(
                    self._state.config_data.get(key) != base_config.get(key)
                    for key in (CONF_REGION, CONF_LIFESMART_USERID)
                ):
                    _drop_server_address(self._state.config_data)

                # 根据认证方式跳转到下一步
                if self._state.config_data[CONF_LIFESMART_AUTH_METHOD] == "token":
                    return await self.async_step_cloud_token()
                return await self.async_step_cloud_password()

            # 使用状态管理器获取默认值，可以处理重认证情况
            if entry:
                self._state.set_reauth_entry(entry)
            defaults = self._state.get_default_values("cloud")

            cloud_schema = vol.Schema(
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
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=LIFESMART_REGION_OPTIONS,
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key="region",
                        )
                    ),
                    vol.Required(
                        CONF_LIFESMART_AUTH_METHOD,
                        default=defaults.get(CONF_LIFESMART_AUTH_METHOD, "token"),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=["token", "password"],
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key="auth_method",
                        )
                    ),
                }
            )
            return self.async_show_form(
                step_id="cloud", data_schema=cloud_schema, errors=errors
            )
        except Exception as e:
            _LOGGER.exception("Unexpected error in async_step_cloud: %s", e)
            return self.async_abort(reason="unknown_error")

    async def async_step_cloud_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理云端配置第二步：输入用户 Token。"""
        errors = {}
        placeholders = None
        if user_input is not None:
            # 使用状态管理器更新配置
            self._state.update_config({}, user_input)
            try:
                validation_result = await validate_input(
                    self.hass, self._cloud_input()
                )
                return await self._async_finish_flow(validation_result)
            except AbortFlow:
                raise
            except LifeSmartAuthError as e:
                _LOGGER.error("Config flow authentication failed: %s", e)
                # 使用统一的错误处理机制
                if e.code:
                    _, advice, _ = get_error_advice(e.code, self.hass)
                    errors["base"] = advice
                else:
                    errors["base"] = "invalid_auth"
            except ConfigEntryAuthFailed as e:
                errors["base"], placeholders = _auth_error(e)
            except ConfigEntryNotReady:
                errors["base"] = "cannot_connect"
            except Exception as e:
                _LOGGER.error(
                    "Config flow encountered unknown error: %s", e, exc_info=True
                )
                errors["base"] = "unknown"

        # 使用状态管理器获取默认值
        defaults = self._state.get_default_values("cloud_token")

        return self.async_show_form(
            step_id="cloud_token",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_LIFESMART_USERTOKEN,
                        default=defaults.get(CONF_LIFESMART_USERTOKEN, ""),
                    ): str
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_cloud_password(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理云端配置第二步：输入用户密码。"""
        errors = {}
        placeholders = None
        if user_input is not None:
            # 使用状态管理器更新配置
            self._state.update_config({}, user_input)
            try:
                validation_result = await validate_input(
                    self.hass, self._cloud_input()
                )
                return await self._async_finish_flow(validation_result)
            except AbortFlow:
                raise
            except LifeSmartAuthError as e:
                _LOGGER.error("Config flow authentication failed: %s", e)
                if e.code:
                    _, advice, _ = get_error_advice(e.code, self.hass)
                    errors["base"] = advice
                else:
                    errors["base"] = "invalid_auth"
            except ConfigEntryAuthFailed as e:
                errors["base"], placeholders = _auth_error(e)
            except ConfigEntryNotReady:
                errors["base"] = "cannot_connect"
            except Exception as e:
                _LOGGER.error(
                    "Config flow encountered unknown error: %s", e, exc_info=True
                )
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="cloud_password",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LIFESMART_USERPASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type="password")
                    )
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        """处理重新认证流程。"""
        # 检查上下文中是否有 entry_id
        entry_id = self.context.get("entry_id")
        if not entry_id:
            _LOGGER.error("Re-authentication failed: missing entry_id in context")
            return self.async_abort(reason="reauth_entry_not_found")

        self._reauth_entry = self.hass.config_entries.async_get_entry(entry_id)

        # 检查配置条目是否存在
        if self._reauth_entry is None:
            _LOGGER.error(
                "Re-authentication failed: cannot find config entry %s", entry_id
            )
            return self.async_abort(reason="reauth_entry_not_found")

        # 本地条目只需要网关的用户名和密码，不进入云端表单
        if self._reauth_entry.data.get(CONF_TYPE) == (
            config_entries.CONN_CLASS_LOCAL_PUSH
        ):
            return await self.async_step_local()
        if self._reauth_entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
            return await self.async_step_local_web_reauth()

        # 使用状态管理器初始化重认证状态
        self._state = ConfigFlowStateManager.create_reauth_state(self._reauth_entry)

        # 直接进入云端配置的第一步
        return await self.async_step_cloud()

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """返回当前配置条目的选项流程处理器。"""
        return LifeSmartOptionsFlowHandler()


class LifeSmartOptionsFlowHandler(config_entries.OptionsFlow):
    """处理 LifeSmart 选项流程。"""

    def __init__(self) -> None:
        """初始化选项流程状态。"""
        super().__init__()

        # config_entry 由 HA 在流程绑定后按 self.handler 提供，
        # 选项副本在首次访问 options_data 时再从 config_entry 复制。
        self._options_data: dict[str, Any] | None = None
        self.temp_data = {}

    @property
    def options_data(self) -> dict[str, Any]:
        """返回本次选项流程使用的选项副本（首次访问时从配置条目复制）。"""
        if self._options_data is None:
            self._options_data = dict(self.config_entry.options)
        return self._options_data

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """展示并处理选项菜单。"""
        # 根据连接类型决定显示的菜单选项
        menu_options = ["main_params"]

        # 只有云端模式才显示认证参数选项和遥控器配置
        # 没有类型键的条目是云端条目，与 hub 的判断一致
        connection_type = self.config_entry.data.get(
            CONF_TYPE, config_entries.CONN_CLASS_CLOUD_PUSH
        )

        if connection_type == config_entries.CONN_CLASS_CLOUD_PUSH:
            menu_options.append("auth_params")
            menu_options.append("add_remote")  # 添加遥控器配置选项
        elif connection_type == CONN_TYPE_LOCAL_WEB:
            menu_options.append("add_remote")

        return self.async_show_menu(
            step_id="init",
            menu_options=menu_options,
        )

    async def async_step_main_params(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理通用设置。"""
        if user_input is not None:
            self.options_data.update(user_input)
            for key in _REMOVED_OPTION_KEYS:
                self.options_data.pop(key, None)
            return self.async_create_entry(title="", data=self.options_data)

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_EXCLUDE_ITEMS,
                    default=self.options_data.get(CONF_EXCLUDE_ITEMS, ""),
                ): str,
                vol.Optional(
                    CONF_EXCLUDE_AGTS,
                    default=self.options_data.get(CONF_EXCLUDE_AGTS, ""),
                ): str,
            }
        )
        return self.async_show_form(step_id="main_params", data_schema=schema)

    async def async_step_auth_params(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理认证设置更新第一步。"""
        # 检查是否为本地TCP模式，如果是则不应该显示认证参数选项
        config_data = self.config_entry.data

        if config_data.get(CONF_TYPE) == config_entries.CONN_CLASS_LOCAL_PUSH:
            return self.async_abort(reason="local_no_auth_params")

        self.temp_data = config_data.copy()

        if user_input is not None:
            self.temp_data.update(user_input)
            if user_input[CONF_LIFESMART_AUTH_METHOD] == "token":
                return await self.async_step_auth_token()
            return await self.async_step_auth_password()

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_LIFESMART_AUTH_METHOD,
                    default=self.temp_data.get(CONF_LIFESMART_AUTH_METHOD, "token"),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=["token", "password"],
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="auth_method",
                    )
                )
            }
        )
        return self.async_show_form(step_id="auth_params", data_schema=schema)

    @callback
    def _async_save_auth(self) -> FlowResult:
        """保存已验证的认证数据并使其生效。"""
        _async_update_and_reload(self.hass, self.config_entry, self.temp_data)
        # data 会整体替换条目选项，原样写回已有选项
        return self.async_create_entry(title="", data=self.options_data)

    async def async_step_auth_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理认证更新第二步：输入用户 Token。"""
        errors = {}
        placeholders = None
        if user_input is not None:
            self.temp_data.update(user_input)
            try:
                await validate_input(self.hass, self.temp_data)
                return self._async_save_auth()
            except ConfigEntryAuthFailed as e:
                errors["base"], placeholders = _auth_error(e)
            except ConfigEntryNotReady:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="auth_token",
            data_schema=vol.Schema({vol.Required(CONF_LIFESMART_USERTOKEN): str}),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_auth_password(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理认证更新第二步：输入用户密码。"""
        errors = {}
        placeholders = None
        if user_input is not None:
            self.temp_data.update(user_input)
            try:
                await validate_input(self.hass, self.temp_data)
                return self._async_save_auth()
            except ConfigEntryAuthFailed as e:
                errors["base"], placeholders = _auth_error(e)
            except ConfigEntryNotReady:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="auth_password",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LIFESMART_USERPASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type="password")
                    )
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_add_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """添加遥控器配置 - 第1步：基本信息"""
        if self.config_entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
            return await self.async_step_local_remote()
        if user_input is not None:
            self.temp_data = user_input.copy()
            return await self.async_step_select_category()

        return self.async_show_form(
            step_id="add_remote",
            data_schema=vol.Schema(
                {
                    vol.Required("remote_name"): str,
                    vol.Required(
                        "hub_id"
                    ): str,  # NOTE(低优先级): 后续可改为设备选择器下拉框，需 HA selector API 支持
                    vol.Required("device_id"): str,  # SPOT设备的me ID
                }
            ),
        )

    async def async_step_select_category(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """选择设备类别"""
        errors = {}

        if user_input is not None:
            self.temp_data.update(user_input)
            return await self.async_step_select_brand()

        try:
            # 获取云端客户端实例
            config_data = self.config_entry.data
            client = LifeSmartOpenAPIClient(
                self.hass,
                resolve_cloud_region(config_data),
                config_data.get(CONF_LIFESMART_APPKEY),
                config_data.get(CONF_LIFESMART_APPTOKEN),
                config_data.get(CONF_LIFESMART_USERTOKEN),
                config_data.get(CONF_LIFESMART_USERID),
                svrurl=config_data.get(CONF_LIFESMART_SVRURL),
            )

            categories = await client.get_ir_categories_async()

            # 转换为选择器选项
            category_options = []
            for cat in categories:
                label = self._get_category_label(cat)
                category_options.append({"value": cat, "label": label})

            return self.async_show_form(
                step_id="select_category",
                data_schema=vol.Schema(
                    {
                        vol.Required("category"): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=category_options,
                                mode=SelectSelectorMode.DROPDOWN,
                            )
                        )
                    }
                ),
                errors=errors,
            )
        except Exception as e:
            _LOGGER.error("Failed to get device category: %s", e)
            errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="select_category",
            data_schema=vol.Schema(
                {
                    vol.Required("category"): str,
                }
            ),
            errors=errors,
        )

    async def async_step_select_brand(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """选择品牌"""
        if user_input is not None:
            self.temp_data.update(user_input)
            return await self.async_step_select_model()

        try:
            config_data = self.config_entry.data
            client = LifeSmartOpenAPIClient(
                self.hass,
                resolve_cloud_region(config_data),
                config_data.get(CONF_LIFESMART_APPKEY),
                config_data.get(CONF_LIFESMART_APPTOKEN),
                config_data.get(CONF_LIFESMART_USERTOKEN),
                config_data.get(CONF_LIFESMART_USERID),
                svrurl=config_data.get(CONF_LIFESMART_SVRURL),
            )

            brands = await client.get_ir_brands_async(self.temp_data["category"])

            brand_options = []
            for brand_name in brands.keys():
                brand_options.append({"value": brand_name, "label": brand_name})

            return self.async_show_form(
                step_id="select_brand",
                data_schema=vol.Schema(
                    {
                        vol.Required("brand"): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=brand_options, mode=SelectSelectorMode.DROPDOWN
                            )
                        )
                    }
                ),
            )
        except Exception as e:
            _LOGGER.error("Failed to get brand list: %s", e)
            return self.async_abort(reason="api_error")

    async def async_step_select_model(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """选择遥控器型号"""
        if user_input is not None:
            self.temp_data.update(user_input)

            remote = {
                "name": self.temp_data["remote_name"],
                "hub_id": self.temp_data["hub_id"],
                "device_id": self.temp_data["device_id"],
                "category": self.temp_data["category"],
                "brand": self.temp_data["brand"],
                "idx": self.temp_data["idx"],
            }
            base = f"{remote['category']}_{remote['brand']}_{remote['idx']}"
            # 同型号的另一个遥控器另起保存键；名称和超级碗都相同才是重新保存同一个。
            # 已有的键不变，实体唯一标识由它生成
            remotes = self.options_data.get("remotes", {})
            remote_id, number = base, 1
            while remote_id in remotes and any(
                remotes[remote_id].get(key) != remote[key]
                for key in ("name", "hub_id", "device_id")
            ):
                number += 1
                remote_id = f"{base}_{number}"
            return self._async_save_remote(remote_id, remote)

        try:
            config_data = self.config_entry.data
            client = LifeSmartOpenAPIClient(
                self.hass,
                resolve_cloud_region(config_data),
                config_data.get(CONF_LIFESMART_APPKEY),
                config_data.get(CONF_LIFESMART_APPTOKEN),
                config_data.get(CONF_LIFESMART_USERTOKEN),
                config_data.get(CONF_LIFESMART_USERID),
                svrurl=config_data.get(CONF_LIFESMART_SVRURL),
            )

            models = await client.get_ir_remote_indexes_async(
                self.temp_data["category"], self.temp_data["brand"]
            )

            model_options = []
            for idx in models:
                model_options.append({"value": idx, "label": f"型号 {idx}"})

            return self.async_show_form(
                step_id="select_model",
                data_schema=vol.Schema(
                    {
                        vol.Required("idx"): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=model_options, mode=SelectSelectorMode.DROPDOWN
                            )
                        )
                    }
                ),
            )
        except Exception as e:
            _LOGGER.error("Failed to get remote control model: %s", e)
            return self.async_abort(reason="api_error")

    @callback
    def _async_save_remote(
        self, remote_id: str, remote: dict[str, Any]
    ) -> FlowResult:
        # 复制一份再改：原字典与条目共享，就地修改会让 HA 判断为没有变化
        remotes = dict(self.options_data.get("remotes", {}))
        remotes[remote_id] = remote
        self.options_data["remotes"] = remotes
        return self.async_create_entry(title="", data=self.options_data)

    async def async_step_local_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """本地 Web：从网关已建好的遥控器里选一个（超级碗分册 p3-4）。"""
        if user_input is not None:
            ai = user_input["ai"]
            found = self.temp_data["remotes"][ai]
            hub_id, device_id = self.temp_data["spots"][user_input["spot"]]
            return self._async_save_remote(
                ai,
                {
                    "name": user_input.get("remote_name") or found.get("name") or ai,
                    "hub_id": hub_id,
                    "device_id": device_id,
                    "category": found["category"],
                    "brand": found.get("brand", ""),
                    "ai": ai,
                },
            )

        client = _local_web_client(self.hass, self.config_entry.data)
        try:
            spots = {
                f"{device[HUB_ID_KEY]}/{device[DEVICE_ID_KEY]}": device
                for device in await client.async_get_all_devices()
                if device.get(DEVICE_TYPE_KEY) in _SPOT_TYPES
            }
            if not spots:
                return self.async_abort(reason="no_spot")
            listed = await client.async_get_ir_remote_list(
                next(iter(spots.values()))[HUB_ID_KEY]
            )
        except (LifeSmartAPIError, LifeSmartAuthError) as err:
            _LOGGER.error("获取网关上的遥控器失败: %s", err)
            return self.async_abort(reason="api_error")
        remotes = {
            ai: info
            for ai, info in listed.items()
            if isinstance(info, dict) and info.get("category")
        }
        if not remotes:
            return self.async_abort(reason="no_remotes")

        self.temp_data = {
            "remotes": remotes,
            "spots": {
                key: (device[HUB_ID_KEY], device[DEVICE_ID_KEY])
                for key, device in spots.items()
            },
        }

        def _dropdown(options: list[dict[str, str]]) -> selector.SelectSelector:
            return selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=options, mode=SelectSelectorMode.DROPDOWN
                )
            )

        return self.async_show_form(
            step_id="local_remote",
            data_schema=vol.Schema(
                {
                    vol.Required("ai"): _dropdown(
                        [
                            {
                                "value": ai,
                                "label": f"{info.get('name') or ai} "
                                f"({info['category']} {info.get('brand', '')})",
                            }
                            for ai, info in remotes.items()
                        ]
                    ),
                    vol.Required("spot"): _dropdown(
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
            ),
        )

    def _get_category_label(self, category: str) -> str:
        """获取设备类别的显示名称"""
        category_labels = {
            "tv": "电视机",
            "ac": "空调",
            "stb": "机顶盒",
            "dvd": "录像机",
            "box": "网络盒子",
            "fan": "风扇",
            "acl": "空气净化器",
            "custom": "自定义",
        }
        return category_labels.get(category, category)
