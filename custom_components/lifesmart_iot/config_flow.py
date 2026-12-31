import asyncio
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_REGION, CONF_TYPE, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import AbortFlow, FlowResult
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .core.client.local_tcp_client import LifeSmartTCPClient
from .core.client.local_web_client import LifeSmartLocalWebClient
from .core.client.openapi_client import LifeSmartOpenAPIClient
from .core.config_state import ConfigFlowStateManager
from .core.const import (
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_USERID,
    CONF_LOCAL_WEB_GATEWAYS,
    CONN_TYPE_CLOUD_PUSH,
    CONN_TYPE_LOCAL_PUSH,
    CONN_TYPE_LOCAL_WEB,
    DEFAULT_LOCAL_PORT,
    DEFAULT_LOCAL_WEB_PORT,
    DEVICE_ID_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from .core.error_mapping import get_error_advice
from .core.exceptions import LifeSmartAPIError, LifeSmartAuthError
from .core.flow_helpers import (
    REMOVED_OPTION_KEYS,
    add_remote_schema,
    async_update_and_reload,
    auth_error,
    auth_params_schema,
    auth_password_schema,
    auth_token_schema,
    build_openapi_client,
    build_remote_id,
    check_local_login,
    cloud_password_schema,
    cloud_step_schema,
    cloud_token_schema,
    connection_schema,
    default_title,
    drop_server_address,
    get_category_label,
    is_same_cloud_account,
    is_same_local_gateway,
    is_same_local_web_gateway,
    local_remote_schema,
    local_step_schema,
    local_web_client,
    local_web_gateways,
    local_web_reauth_schema,
    local_web_step_schema,
    main_params_schema,
    registered_local_gateways,
    select_brand_schema,
    select_category_fallback_schema,
    select_category_schema,
    select_model_schema,
    user_step_schema,
    validate_cloud_input,
    validate_local_web_input,
)
from .core.ir_remotes import is_ir_transmitter
from .core.local_web_discovery import async_discover_gateways
from .core.log_redaction import get_logger
from .core.platform.platform_detection import safe_get

_LOGGER = get_logger(__name__)


async def validate_input(hass: HomeAssistant, data: dict[str, Any]):
    """验证用户输入允许我们连接到LifeSmart服务。"""
    return await validate_cloud_input(hass, data, client_cls=LifeSmartOpenAPIClient)


async def _check_local_login(data: dict[str, Any]) -> set[str]:
    """登录一次 8888 网关，返回登录回包给出的网关标识。"""
    return await check_local_login(data, client_cls=LifeSmartTCPClient)


async def validate_local_input(
    hass: HomeAssistant, data: dict[str, Any]
) -> dict[str, Any]:
    """验证用户输入的本地连接配置。"""
    await _check_local_login(data)
    return data


def _local_web_client(
    hass: HomeAssistant, data: dict[str, Any]
) -> LifeSmartLocalWebClient:
    """构造本地 Web 通道客户端（保留薄入口以兼容测试 patch）。"""
    return local_web_client(hass, data, client_cls=LifeSmartLocalWebClient)


async def _validate_local_web(
    hass: HomeAssistant, data: dict[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    """取一次设备表校验本地 Web 配置，返回（设备表, 错误键）。"""
    return await validate_local_web_input(hass, data, client_factory=_local_web_client)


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
                    CONF_TYPE, CONN_TYPE_CLOUD_PUSH
                )
                == CONN_TYPE_CLOUD_PUSH
            ):
                return self._async_finish_cloud_update(
                    self._reauth_entry,
                    data,
                    reason="reauth_successful",
                    retitle=False,
                )
            async_update_and_reload(self.hass, self._reauth_entry, data)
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
        """判断验证通过的云端新配置是否属于原条目的账号。"""
        return is_same_cloud_account(
            entry, self._state.config_data.get(CONF_LIFESMART_USERID), data
        )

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
        async_update_and_reload(self.hass, entry, data, retitle=retitle)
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
        if entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_PUSH:
            return await self.async_step_reconfigure_local()
        if entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
            return await self.async_step_reconfigure_local_web()
        self._state = ConfigFlowStateManager.create_reauth_state(entry)
        return await self.async_step_cloud()

    def _registered_gateways(
        self, entry: config_entries.ConfigEntry
    ) -> set[str]:
        """更新前本条目连接的 8888 网关；取不到时为空。"""
        return registered_local_gateways(self.hass, entry)

    def _is_same_local_gateway(
        self, entry: config_entries.ConfigEntry, gateways: set[str]
    ) -> bool:
        """新旧两边的 8888 网关标识都取得到且没有交集时才认定换了网关。"""
        return is_same_local_gateway(self.hass, entry, gateways)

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
                async_update_and_reload(self.hass, entry, data, retitle=True)
                return self.async_abort(reason="reconfigure_successful")

        return self.async_show_form(
            step_id="reconfigure_local",
            data_schema=connection_schema(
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
                gateways = local_web_gateways(devices)
                if not is_same_local_web_gateway(entry, gateways):
                    return self.async_abort(reason="wrong_gateway")
                data[CONF_LOCAL_WEB_GATEWAYS] = sorted(gateways)
                async_update_and_reload(self.hass, entry, data, retitle=True)
                return self.async_abort(reason="reconfigure_successful")
            errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure_local_web",
            data_schema=connection_schema(
                user_input or entry.data, DEFAULT_LOCAL_WEB_PORT
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理配置流程的入口步骤。"""
        if user_input is not None:
            if user_input[CONF_TYPE] == CONN_TYPE_LOCAL_PUSH:
                return await self.async_step_local()
            if user_input[CONF_TYPE] == CONN_TYPE_LOCAL_WEB:
                return await self.async_step_local_web()
            return await self.async_step_cloud()

        return self.async_show_form(step_id="user", data_schema=user_step_schema())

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
                    CONF_TYPE: CONN_TYPE_LOCAL_PUSH,
                }
                return self.async_create_entry(title=default_title(data), data=data)
            except (asyncio.TimeoutError, ConnectionRefusedError, ConfigEntryNotReady):
                errors["base"] = "cannot_connect"
            except ConfigEntryAuthFailed:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("本地连接流程发生未知错误")
                errors["base"] = "unknown"

        values = user_input or (entry.data if entry else {})
        return self.async_show_form(
            step_id="local",
            data_schema=local_step_schema(values, is_reauth=bool(entry)),
            errors=errors,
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

        return self.async_show_form(
            step_id="local_web",
            data_schema=local_web_step_schema(user_input or {}, self._discovered),
            errors=errors,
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
        return self.async_create_entry(title=default_title(data), data=data)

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
                gateways = local_web_gateways(devices)
                if not is_same_local_web_gateway(entry, gateways):
                    return self.async_abort(reason="wrong_gateway")
                return await self._async_finish_flow({"data": data})
            errors["base"] = error

        return self.async_show_form(
            step_id="local_web_reauth",
            data_schema=local_web_reauth_schema(data[CONF_USERNAME]),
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
                # 重新认证或重新配置时留空 appkey/apptoken 表示保留已存凭据
                filtered_input = dict(user_input)
                if entry:
                    for secret_key in (
                        CONF_LIFESMART_APPKEY,
                        CONF_LIFESMART_APPTOKEN,
                    ):
                        raw_secret = filtered_input.get(secret_key)
                        if (
                            raw_secret is None
                            or (isinstance(raw_secret, str) and not raw_secret.strip())
                        ) and base_config.get(secret_key):
                            filtered_input.pop(secret_key, None)
                # 使用状态管理器更新配置，会自动验证
                try:
                    self._state.update_config(base_config, filtered_input)
                except vol.Invalid:
                    errors["base"] = "invalid_auth"

            if user_input is not None and not errors:
                # 重新认证或重新配置时换了区域或账号，原账号的服务地址不再适用
                if any(
                    self._state.config_data.get(key) != base_config.get(key)
                    for key in (CONF_REGION, CONF_LIFESMART_USERID)
                ):
                    drop_server_address(self._state.config_data)

                # 根据认证方式跳转到下一步
                if self._state.config_data[CONF_LIFESMART_AUTH_METHOD] == "token":
                    return await self.async_step_cloud_token()
                return await self.async_step_cloud_password()

            # 使用状态管理器获取默认值，可以处理重认证情况
            if entry:
                self._state.set_reauth_entry(entry)
            defaults = self._state.get_default_values("cloud")

            return self.async_show_form(
                step_id="cloud",
                data_schema=cloud_step_schema(defaults, is_existing=bool(entry)),
                errors=errors,
            )
        except Exception as e:
            _LOGGER.exception("Unexpected error in async_step_cloud: %s", e)
            return self.async_abort(reason="unknown_error")

    async def _async_submit_cloud_secret(
        self, user_input: dict[str, Any]
    ) -> tuple[FlowResult | None, dict[str, str], dict[str, str] | None]:
        """提交云端第二步凭据并完成校验；失败返回错误字典与占位符。"""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] | None = None
        self._state.update_config({}, user_input)
        try:
            validation_result = await validate_input(self.hass, self._cloud_input())
            return await self._async_finish_flow(validation_result), errors, None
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
            errors["base"], placeholders = auth_error(e)
        except ConfigEntryNotReady:
            errors["base"] = "cannot_connect"
        except Exception as e:
            _LOGGER.error("Config flow encountered unknown error: %s", e, exc_info=True)
            errors["base"] = "unknown"
        return None, errors, placeholders

    async def async_step_cloud_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理云端配置第二步：输入用户 Token。"""
        errors: dict[str, str] = {}
        placeholders = None
        if user_input is not None:
            result, errors, placeholders = await self._async_submit_cloud_secret(
                user_input
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="cloud_token",
            data_schema=cloud_token_schema(),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_cloud_password(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理云端配置第二步：输入用户密码。"""
        errors: dict[str, str] = {}
        placeholders = None
        if user_input is not None:
            result, errors, placeholders = await self._async_submit_cloud_secret(
                user_input
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="cloud_password",
            data_schema=cloud_password_schema(),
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
            CONN_TYPE_LOCAL_PUSH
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
            CONF_TYPE, CONN_TYPE_CLOUD_PUSH
        )

        if connection_type == CONN_TYPE_CLOUD_PUSH:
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
            for key in REMOVED_OPTION_KEYS:
                self.options_data.pop(key, None)
            return self.async_create_entry(title="", data=self.options_data)

        return self.async_show_form(
            step_id="main_params",
            data_schema=main_params_schema(self.options_data),
        )

    async def async_step_auth_params(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理认证设置更新第一步。"""
        # 检查是否为本地TCP模式，如果是则不应该显示认证参数选项
        config_data = self.config_entry.data

        if config_data.get(CONF_TYPE) == CONN_TYPE_LOCAL_PUSH:
            return self.async_abort(reason="local_no_auth_params")

        self.temp_data = config_data.copy()

        if user_input is not None:
            self.temp_data.update(user_input)
            if user_input[CONF_LIFESMART_AUTH_METHOD] == "token":
                return await self.async_step_auth_token()
            return await self.async_step_auth_password()

        return self.async_show_form(
            step_id="auth_params",
            data_schema=auth_params_schema(
                self.temp_data.get(CONF_LIFESMART_AUTH_METHOD, "token")
            ),
        )

    @callback
    def _async_save_auth(self) -> FlowResult:
        """保存已验证的认证数据并使其生效。"""
        async_update_and_reload(self.hass, self.config_entry, self.temp_data)
        # data 会整体替换条目选项，原样写回已有选项
        return self.async_create_entry(title="", data=self.options_data)

    async def _async_submit_options_auth(
        self, user_input: dict[str, Any]
    ) -> tuple[FlowResult | None, dict[str, str], dict[str, str] | None]:
        """校验选项流中提交的新凭据；成功直接保存并返回结果。"""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] | None = None
        self.temp_data.update(user_input)
        try:
            await validate_input(self.hass, self.temp_data)
            return self._async_save_auth(), errors, None
        except ConfigEntryAuthFailed as e:
            errors["base"], placeholders = auth_error(e)
        except ConfigEntryNotReady:
            errors["base"] = "cannot_connect"
        except Exception:
            errors["base"] = "unknown"
        return None, errors, placeholders

    async def async_step_auth_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理认证更新第二步：输入用户 Token。"""
        errors: dict[str, str] = {}
        placeholders = None
        if user_input is not None:
            result, errors, placeholders = await self._async_submit_options_auth(
                user_input
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="auth_token",
            data_schema=auth_token_schema(),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_auth_password(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理认证更新第二步：输入用户密码。"""
        errors: dict[str, str] = {}
        placeholders = None
        if user_input is not None:
            result, errors, placeholders = await self._async_submit_options_auth(
                user_input
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="auth_password",
            data_schema=auth_password_schema(),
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
            data_schema=add_remote_schema(),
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
            client = build_openapi_client(
                self.hass,
                self.config_entry.data,
                client_cls=LifeSmartOpenAPIClient,
            )
            categories = await client.get_ir_categories_async()
            return self.async_show_form(
                step_id="select_category",
                data_schema=select_category_schema(
                    categories, label_fn=self._get_category_label
                ),
                errors=errors,
            )
        except Exception as e:
            _LOGGER.error("Failed to get device category: %s", e)
            errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="select_category",
            data_schema=select_category_fallback_schema(),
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
            client = build_openapi_client(
                self.hass,
                self.config_entry.data,
                client_cls=LifeSmartOpenAPIClient,
            )
            brands = await client.get_ir_brands_async(self.temp_data["category"])
            return self.async_show_form(
                step_id="select_brand",
                data_schema=select_brand_schema(brands),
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
            remotes = self.options_data.get("remotes", {})
            return self._async_save_remote(build_remote_id(remotes, remote), remote)

        try:
            client = build_openapi_client(
                self.hass,
                self.config_entry.data,
                client_cls=LifeSmartOpenAPIClient,
            )
            models = await client.get_ir_remote_indexes_async(
                self.temp_data["category"], self.temp_data["brand"]
            )
            return self.async_show_form(
                step_id="select_model",
                data_schema=select_model_schema(models),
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
                if is_ir_transmitter(device)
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

        return self.async_show_form(
            step_id="local_remote",
            data_schema=local_remote_schema(remotes, spots),
        )

    def _get_category_label(self, category: str) -> str:
        """获取设备类别的显示名称"""
        return get_category_label(category)
