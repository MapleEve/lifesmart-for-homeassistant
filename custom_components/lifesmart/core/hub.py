"""LifeSmart 集成的 hub：每个 config entry 一个实例。

- 客户端生命周期：按 entry 的连接类型在一处建立客户端（云端 OpenAPI、本地 8888
  TCP 或本地 Web），完成认证并在卸载时释放；不认识的类型直接报加载失败。
- 设备表：setup 时取全量设备并注册网关设备，之后每 10 分钟全量刷新一次。
- 推送分发：把云端 WebSocket 与本地连接收到的设备状态推送按实体信号分发，
  按 entry 选项过滤设备与网关、识别 AI 事件；刷新与推送信号都带 entry_id，
  多个 entry 并存时互不影响。
- 可用性：由 device_available 一处计算，设备在表里、设备在线、所属网关在线、通道
  能取数四者都满足才可用。设备表的 stat 为 0 表示设备离线；网关离线只由推送给出，
  每次取到设备表时清除。本地连接断开时实体不可用；云端刷新失败时沿用上一次设备表。
- idx 为 s 的推送（云平台服务接口 PDF p122-125）：上下线立即改可用性，上线后补一次
  全量刷新；设备、网关的增删与全量同步触发刷新；同一批事件合并为一次。
- 后台任务：定时刷新、云端 WebSocket 状态管理器（LifeSmartStateManager）与本地连接任务
  都绑定在 entry 上，随卸载或 setup 失败一起取消。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional, Dict, Any

import aiohttp
from homeassistant.config_entries import (
    CONN_CLASS_CLOUD_PUSH,
    CONN_CLASS_LOCAL_PUSH,
    ConfigEntry,
    ConfigEntryState,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_REGION,
    CONF_TYPE,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from .client import (
    LifeSmartLocalWebClient,
    LifeSmartOpenAPIClient,
    LifeSmartTCPClient,
)
from .client.local_tcp_client import gateway_id
from .client.openapi_client import authorized_server
from .client_base import LifeSmartClientBase
from .concurrency_manager import ConcurrencyManager
from .const import (
    CONF_AI_INCLUDE_AGTS,
    CONF_AI_INCLUDE_ITEMS,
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
    CONF_WS_HEARTBEAT_INTERVAL,
    CONF_WS_MAX_RECONNECT_ATTEMPTS,
    CONF_WS_NETWORK_MODE,
    CONN_TYPE_LOCAL_WEB,
    LOCAL_WEB_GATEWAY_SUFFIX,
    DEFAULT_LOCAL_WEB_PORT,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
    MANUFACTURER,
    SUBDEVICE_INDEX_KEY,
)
from .data.conversion import is_invalid_io_type, normalize_io_type
from .error_mapping import ERROR_CODE_MAPPING
from .exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
    LifeSmartCredentialError,
)
from .helpers import generate_unique_id, push_signal, refresh_signal
from .log_redaction import get_logger
from .network_quality_detector import NetworkQualityDetector, calculate_reconnect_delay
from .resolver import get_device_resolver

if TYPE_CHECKING:
    from .resolver.static_device_resolver import DeviceConfig, StaticDeviceResolver

_LOGGER = get_logger(__name__)

# 设备 IO 与推送中表示取值的字段（云平台服务接口 PDF p123）；valts 是取值的时间
_IO_VALUE_KEYS = frozenset({"type", "val", "v", "valts"})

# 设备表的在线状态字段：0 离线、1 在线（云平台服务接口 PDF p20）
_STAT_KEY = "stat"
# 非 IO 事件的 idx；没有 info 时是上下线，v 为 1 上线、2 离线（PDF p122-125）
_EVENT_IDX = "s"
_ONLINE_VALUE, _OFFLINE_VALUE = 1, 2
# 收到上线、增删、全量同步后等这么久再取设备表，期间的同类事件合并为一次
_EVENT_REFRESH_DELAY = 5


def _error_code(code: Any) -> int | None:
    """把服务端给出的 code 整理为整数；数字字符串换成整数，其他类型为 None。"""
    if isinstance(code, str) and code.isdecimal():
        return int(code)
    return code if isinstance(code, int) else None


def is_credential_error(err: Exception) -> bool:
    """服务端明确表示凭据失效时为 True：10005、10006，或登录时密码错误。"""
    return isinstance(err, LifeSmartCredentialError) or (
        isinstance(err, LifeSmartAuthError)
        and ERROR_CODE_MAPPING.get(_error_code(err.code), (None, None))[1]
        == "user_authorization"
    )


def _setup_error(
    err: LifeSmartAPIError | TimeoutError,
) -> ConfigEntryAuthFailed | ConfigEntryNotReady:
    """把云端 setup 的客户端异常映射为 HA 的 setup 异常。"""
    if is_credential_error(err):
        return ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="auth_failed"
        )
    return ConfigEntryNotReady(
        translation_domain=DOMAIN,
        translation_key="cannot_connect",
        translation_placeholders={"error": str(err) or type(err).__name__},
    )


def resolve_device_table(
    devices: list[dict[str, Any]],
    excluded_devices: set[str],
    excluded_hubs: set[str],
    resolver: StaticDeviceResolver,
) -> tuple[
    tuple[tuple[dict[str, Any], DeviceConfig], ...],
    tuple[tuple[dict[str, Any], str], ...],
]:
    """按设备表顺序解析设备配置，返回（解析成功组，解析失败组）。

    被排除的设备或网关两组都不含；每台设备只调用一次 resolver。
    纯函数：不记日志、不读 hub 状态、不缓存。
    """
    resolved: list[tuple[dict[str, Any], DeviceConfig]] = []
    failed: list[tuple[dict[str, Any], str]] = []
    for device in devices:
        if (
            device.get(DEVICE_ID_KEY) in excluded_devices
            or device.get(HUB_ID_KEY) in excluded_hubs
        ):
            continue
        result = resolver.resolve_device_config(device)
        if result is not None and result.success and result.device_config is not None:
            resolved.append((device, result.device_config))
        else:
            failed.append(
                (device, (result.error_message if result else None) or "unknown error")
            )
    return tuple(resolved), tuple(failed)


def _merge_pushes(
    devices: list[dict[str, Any]],
    pushes: dict[tuple[str, str], dict[str, dict[str, Any]]],
) -> list[dict[str, Any]]:
    """把请求期间收到的 IO 与上下线推送合并进全量快照，返回新的设备表。

    推送给出的取值（见 _IO_VALUE_KEYS）整组替换快照中的旧值，其余字段（如 name）保留。
    上下线推送改写设备的 stat。快照中没有的设备不补。
    """
    if not pushes:
        return devices
    merged = []
    for device in devices:
        ios = pushes.get((device.get(HUB_ID_KEY), device.get(DEVICE_ID_KEY)))
        if ios:
            data = dict(device.get(DEVICE_DATA_KEY) or {})
            state = None
            for idx, push in ios.items():
                if idx == _EVENT_IDX:
                    state = int(push.get("v") == _ONLINE_VALUE)
                    continue
                old = data.get(idx)
                kept = old if isinstance(old, dict) else {}
                data[idx] = {
                    **{k: v for k, v in kept.items() if k not in _IO_VALUE_KEYS},
                    **{k: v for k, v in push.items() if k in _IO_VALUE_KEYS},
                }
            device = {**device, DEVICE_DATA_KEY: data}
            if state is not None:
                device[_STAT_KEY] = state
        merged.append(device)
    return merged


# P1 的工作模式决定建哪些实体的型号（规格 PDF p62-65）
_CONTROLLER_TYPES = frozenset({"SL_P", "SL_JEMA"})


def _work_mode(io: Any) -> int | None:
    """P1 上报值里的工作模式 (val>>24)&0xE；val 缺失、非整数或是无效数据时为 None。"""
    # 值来自设备推送，这里是外部数据边界
    if not isinstance(io, dict):
        return None
    io_type = normalize_io_type(io.get("type"))
    if io_type is not None and is_invalid_io_type(io_type):
        return None
    val = io.get("val")
    return (val >> 24) & 0xE if type(val) is int else None


def _loaded_work_mode(io: Any) -> int:
    """建实体时的工作模式，与解析器一样只看值、不看类型码；取不到时为自由模式 0。"""
    if isinstance(io, dict):
        val = io.get("val")
        io = {"val": io.get("v") if val is None else val}
    return _work_mode(io) or 0


def _parse_id_list(value: str) -> set[str]:
    """把选项中逗号分隔的 ID 串解析为集合，忽略空白项。"""
    return {item.strip() for item in value.split(",") if item.strip()}


def _with_web_suffix(hubs: set[str]) -> set[str]:
    """网关标识列表同时认带与不带本地 Web 后缀的写法。"""
    return hubs | {
        hub.removesuffix(LOCAL_WEB_GATEWAY_SUFFIX) + LOCAL_WEB_GATEWAY_SUFFIX
        for hub in hubs
    }


class LifeSmartHub:
    """一个 config entry 的 hub：客户端、设备表、推送分发与后台任务。

    Attributes:
        hass: Home Assistant 实例
        config_entry: 所属 config entry
        client: setup 时按连接类型建立的客户端
        devices: 当前设备表
        platforms: setup 时转发的平台，卸载时按它卸载
        connection_type: entry 的连接类型；经 UI 创建的云端 entry 不存该键，即为云端
    """

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        """初始化 LifeSmart Hub。

        Args:
            hass: Home Assistant 核心实例
            config_entry: 配置条目实例
        """
        self.hass = hass
        self.config_entry = config_entry
        self.client: Optional[LifeSmartClientBase] = None
        self.devices: list[dict] = []
        self._gateway_device_ids: dict[str, str] = {}
        self._resolved_devices: tuple[tuple[dict[str, Any], DeviceConfig], ...] = ()
        self._state_manager: Optional[LifeSmartStateManager] = None
        self._local_task: Optional[asyncio.Task] = None
        self._refresh_task_unsub: Optional[Callable[[], None]] = None
        self.platforms: list[Platform] = []
        self.connection_type: str = config_entry.data.get(
            CONF_TYPE, CONN_CLASS_CLOUD_PUSH
        )

        # 选项变化时 update listener 会重载 entry，所以只在构造时解析一次
        options = config_entry.options
        self._excluded_devices = _parse_id_list(options.get(CONF_EXCLUDE_ITEMS, ""))
        self._excluded_hubs = _parse_id_list(options.get(CONF_EXCLUDE_AGTS, ""))
        self._ai_include_hubs = _parse_id_list(options.get(CONF_AI_INCLUDE_AGTS, ""))
        self._ai_include_items = _parse_id_list(options.get(CONF_AI_INCLUDE_ITEMS, ""))
        if self.connection_type == CONN_TYPE_LOCAL_WEB:
            # 用户填的是 App 里的网关标识，本通道的设备表带后缀
            self._excluded_hubs = _with_web_suffix(self._excluded_hubs)
            self._ai_include_hubs = _with_web_suffix(self._ai_include_hubs)

        # 本次加载所用的数据与选项，供 update listener 判断是否需要重载
        self._loaded_data = dict(config_entry.data)
        self._loaded_options = dict(options)
        # 加载完成时云端客户端在用的令牌；之后与它不同说明后台换过令牌
        self._loaded_client_token: Optional[str] = None

        # 能否取到数据：只有本地连接会改变它
        self._connected = True
        # 加载时设备表里的设备，用来认出之后新增的设备
        self._loaded_devices: Optional[set[tuple[str, str, str]]] = None
        # 云端收到过设备或网关的添加、全量同步：之后的刷新要对照出新增设备
        self._watch_additions = False
        # 推送报告离线的网关
        self._offline_hubs: set[str] = set()
        # 上线、增删事件要求的刷新
        self._event_refresh_wanted = False
        self._event_refresh_task: Optional[asyncio.Task] = None
        # 建实体时各通用控制器的工作模式，用来认出之后的切换
        self._work_modes: dict[tuple[str, str], int] = {}
        # 本实例已安排过重载，之后的变化由重载后的新实例处理
        self._reload_scheduled = False

        # 全量刷新：按发起顺序编号；未返回的请求各自记下期间收到的推送
        self._refresh_seq = 0
        self._applied_refresh_seq = 0
        self._pending_refreshes: dict[
            int, dict[tuple[str, str], dict[str, dict[str, Any]]]
        ] = {}

        # 初始化并发控制管理器
        self._concurrency_manager = ConcurrencyManager()

    async def async_setup(self) -> bool:
        """异步设置 Hub，包括客户端创建、设备获取和后台任务启动。

        Returns:
            如果设置成功返回 True，否则返回 False

        Raises:
            ConfigEntryNotReady: 如果设置过程中发生可重试的错误
            ConfigEntryAuthFailed: 云端凭据无效或已过期，或本地登录被拒
        """
        # 1. 创建客户端并获取设备
        auth_response = await self._async_create_client_and_get_devices()

        # 2. 注册中枢设备
        await self._async_register_hubs()
        if self.connection_type == CONN_CLASS_LOCAL_PUSH:
            has_devices = self._has_registered_devices()
            self._adopt_devices_from_other_entries()
            if not has_devices:
                self._warn_unloaded_sources()

        # 3. 设置后台任务
        await self._async_setup_background_tasks(auth_response)

        return True

    async def _async_create_client_and_get_devices(self) -> Optional[dict]:
        """创建客户端并获取设备列表。

        Returns:
            认证响应数据（OAPI 模式）或 None（本地模式）

        Raises:
            ConfigEntryAuthFailed: 云端凭据错误（10005、10006），或本地登录被拒
            ConfigEntryNotReady: 其余 API 错误、超时与本地连接失败
            ConfigEntryError: 不认识的连接类型
        """
        config_data = self.config_entry.data.copy()
        auth_response = None

        if self.connection_type == CONN_CLASS_CLOUD_PUSH:
            # OAPI 模式
            auth_response = await self._setup_oapi_client(config_data)
        else:
            # 本地模式
            await self._setup_local_client()

        return auth_response

    def _create_client(self) -> LifeSmartClientBase:
        """按连接类型创建客户端；新通道在这里登记。

        没有类型键是云端，local_push 是 8888，local_web 是本地 Web。不认识的类型不能按任何一种协议去连。

        Raises:
            ConfigEntryError: 不认识的连接类型
        """
        data = self.config_entry.data
        if self.connection_type == CONN_CLASS_CLOUD_PUSH:
            return LifeSmartOpenAPIClient(
                self.hass,
                data.get(CONF_REGION),
                data.get(CONF_LIFESMART_APPKEY),
                data.get(CONF_LIFESMART_APPTOKEN),
                data.get(CONF_LIFESMART_USERTOKEN),
                data.get(CONF_LIFESMART_USERID),
                data.get(CONF_LIFESMART_USERPASSWORD),
                svrurl=data.get(CONF_LIFESMART_SVRURL),
                svrrgnid=data.get(CONF_LIFESMART_SVRRGNID),
            )
        if self.connection_type == CONN_CLASS_LOCAL_PUSH:
            return LifeSmartTCPClient(
                data[CONF_HOST],
                data[CONF_PORT],
                data[CONF_USERNAME],
                data[CONF_PASSWORD],
                self.config_entry.entry_id,
            )
        if self.connection_type == CONN_TYPE_LOCAL_WEB:
            return LifeSmartLocalWebClient(
                self.hass,
                data[CONF_HOST],
                data.get(CONF_PORT, DEFAULT_LOCAL_WEB_PORT),
                data[CONF_USERNAME],
                data[CONF_PASSWORD],
            )
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unknown_connection_type",
            translation_placeholders={"type": str(self.connection_type)},
        )

    async def _setup_oapi_client(self, config_data: dict) -> dict:
        """设置 OAPI 客户端。

        Args:
            config_data: 配置数据

        Returns:
            认证响应数据

        Raises:
            ConfigEntryAuthFailed: 凭据错误（10005、10006）
            ConfigEntryNotReady: 其余 API 错误与超时
        """
        try:
            self.client = self._create_client()

            # 处理认证和令牌刷新
            auth_response = await self._handle_oapi_authentication(config_data)

            # 获取设备列表
            self.devices = await self.client.async_get_all_devices()
            self._loaded_devices = self._device_keys()
            return auth_response

        except (LifeSmartAPIError, TimeoutError) as err:
            raise _setup_error(err) from err

    async def _handle_oapi_authentication(self, config_data: dict) -> dict:
        """处理 OAPI 认证流程。

        Args:
            config_data: 配置数据

        Returns:
            认证响应数据
        """
        auth_response = None
        updates: dict[str, Any] = {}

        # 如果使用密码登录，先获取初始令牌
        if config_data.get(CONF_LIFESMART_AUTH_METHOD) == "password":
            _LOGGER.info("通过密码登录获取初始令牌...")
            auth_response = await self.client.login_async()
            updates.update(authorized_server(auth_response))

        # 刷新令牌以确保状态同步
        _LOGGER.info("正在刷新令牌以确保状态同步...")
        try:
            auth_response = await self._concurrency_manager.safe_token_refresh(
                self.client.async_refresh_token
            )
            updates[CONF_LIFESMART_USERTOKEN] = auth_response["usertoken"]
        except LifeSmartAuthError:
            # 刷新失败且不是密码登录时原样上抛，由 _setup_oapi_client 映射
            if config_data.get(CONF_LIFESMART_AUTH_METHOD) != "password":
                raise

        # 等待期间用户已改过凭据时不覆盖
        entry = self.config_entry
        if entry.data.get(CONF_LIFESMART_USERTOKEN) == config_data.get(
            CONF_LIFESMART_USERTOKEN
        ):
            new_data = {**entry.data, **updates}
            if new_data != entry.data:
                await self._concurrency_manager.safe_config_update(
                    lambda: self.hass.config_entries.async_update_entry(
                        entry, data=new_data
                    )
                )
                self._loaded_data = new_data

        self._loaded_client_token = self.client.usertoken
        return auth_response

    def needs_reload(self) -> bool:
        """entry 的数据或选项与正在使用的不同时为 True。

        后台换令牌时客户端已在用新令牌，不算变化；后台换过之后用户再填回加载时的
        旧令牌，客户端用的不是它，算变化。
        """
        entry = self.config_entry
        if entry.options != self._loaded_options:
            return True
        data = dict(entry.data)
        if self.connection_type == CONN_CLASS_CLOUD_PUSH:
            in_use = self.client.usertoken
            if data.get(CONF_LIFESMART_USERTOKEN) == in_use:
                data[CONF_LIFESMART_USERTOKEN] = self._loaded_data.get(
                    CONF_LIFESMART_USERTOKEN
                )
            elif in_use != self._loaded_client_token:
                return True
        return data != self._loaded_data

    async def _setup_local_client(self) -> None:
        """设置本地客户端（8888 或本地 Web）。

        首次加载失败时立即结束并给出原因，退避重试由 HA 负责。

        Raises:
            ConfigEntryAuthFailed: 网关拒绝登录
            ConfigEntryNotReady: 连接失败、没有取到设备表或表中没有本机设备
        """
        host = self.config_entry.data.get(CONF_HOST)
        try:
            self.client = self._create_client()

            # 创建连接任务（绑定到 entry，卸载或 setup 失败时由 HA 取消）
            self._local_task = self.config_entry.async_create_background_task(
                self.hass,
                self.client.async_connect(self._local_update_callback),
                name=f"lifesmart_local_{self.config_entry.entry_id}",
            )

            # 获取设备列表
            self.devices = await self.client.async_get_all_devices()

        except ConfigEntryError:
            raise  # 不认识的连接类型，重试也不会成功
        except Exception as e:
            await self._cleanup_local_task()
            reason = str(e) or type(e).__name__
            if is_credential_error(e):
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="local_login_rejected",
                    translation_placeholders={"host": str(host), "error": reason},
                ) from e
            if not isinstance(e, LifeSmartAPIError):
                _LOGGER.error("设置本地连接失败: %s", e, exc_info=True)
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="local_cannot_connect",
                translation_placeholders={"host": str(host), "error": reason},
            ) from e

        if not self.devices:
            await self._cleanup_local_task()
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="local_no_devices",
                translation_placeholders={"host": str(host)},
            )
        self._loaded_devices = self._device_keys()

    async def _local_update_callback(self, data: dict) -> None:
        """本地连接的数据更新回调函数。

        Args:
            data: 接收到的数据，种类见各本地客户端的 async_connect
        """
        kind = data.get("type")
        if kind == "refresh" and isinstance(data.get("devices"), list):
            self.devices = data["devices"]
            self._connected = True
            async_dispatcher_send(self.hass, refresh_signal(self.config_entry.entry_id))
            self._reload_for_added_devices()
            self._reload_for_changed_modes()
        elif kind == "disconnected":
            self._connected = False
            async_dispatcher_send(self.hass, refresh_signal(self.config_entry.entry_id))
        elif kind == "resync":
            # 推送中断期间可能漏掉增删与状态；取表放后台，不挡住推送读取
            self._watch_additions = True
            self.config_entry.async_create_background_task(
                self.hass,
                self._async_periodic_refresh(),
                name=f"lifesmart_resync_{self.config_entry.entry_id}",
            )
        elif kind == "login_rejected":
            self.config_entry.async_start_reauth(self.hass)
        elif data.get("reload"):
            # 增删后先取设备表：删除的设备随刷新变为不可用，新增的设备再重载条目
            await self.client.async_request_devices()
        else:
            await self.data_update_handler(data)

    def _device_keys(self) -> set[tuple[str, str, str]]:
        """当前设备表里未被排除的设备：（网关, 设备号, 型号）。"""
        return {
            (d.get(HUB_ID_KEY), d.get(DEVICE_ID_KEY), d.get(DEVICE_TYPE_KEY))
            for d in self.devices
            if not self._should_filter_device(d.get(DEVICE_ID_KEY), d.get(HUB_ID_KEY))
        }

    @callback
    def _reload_for_added_devices(self) -> None:
        """设备表里出现加载时没有的设备：重载条目，由各平台建立它们的实体。"""
        if self._loaded_devices is None:
            return
        added = self._device_keys() - self._loaded_devices
        if added:
            self._loaded_devices |= added
            _LOGGER.info("网关新增了 %d 台设备，重载条目以建立实体。", len(added))
            self._schedule_reload()

    @callback
    def _schedule_reload(self) -> None:
        """安排一次条目重载；本实例只安排一次。"""
        if self._reload_scheduled:
            return
        self._reload_scheduled = True
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    @callback
    def _reload_if_mode_changed(self, agt: str, me: str, io: Any) -> None:
        """通用控制器切换工作模式后重载条目，让开关、窗帘等实体更换。

        条目正在加载或卸载时不触发，之后的推送或刷新会再比对。
        """
        loaded = self._work_modes.get((agt, me))
        mode = _work_mode(io)
        if loaded is None or mode is None or mode == loaded:
            return
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return
        if not self._reload_scheduled:
            _LOGGER.info("设备 %s 的工作模式已改变，重载条目以更换实体。", me)
        self._schedule_reload()

    @callback
    def _reload_for_changed_modes(self) -> None:
        """对照最新设备表检查各通用控制器的工作模式。"""
        if not self._work_modes:
            return
        for device in self.get_devices():
            self._reload_if_mode_changed(
                device.get(HUB_ID_KEY),
                device.get(DEVICE_ID_KEY),
                (device.get(DEVICE_DATA_KEY) or {}).get("P1"),
            )

    def _has_registered_devices(self) -> bool:
        """本条目以前是否建立过设备；网关自身（标识里没有设备号）不算。"""
        return any(
            len(identifier) > 2
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), self.config_entry.entry_id
            )
            for identifier in device.identifiers
        )

    @callback
    def _adopt_devices_from_other_entries(self) -> None:
        """把误建在其他本地条目下、实际属于本网关的设备与实体迁到本条目。

        多台网关会互相同步设备，早先的版本把同步来的设备也建在登录的那台网关下。
        依据是双方当前的设备表：对方的表标明该设备属于本网关，本机表里有同号同型号的
        设备。多个条目都建过，或本条目已有对应实体时分不出该留哪个，全部保留。
        """
        sources = [
            entry
            for entry in self.hass.config_entries.async_loaded_entries(DOMAIN)
            if entry.entry_id != self.config_entry.entry_id
            and entry.runtime_data.connection_type == CONN_CLASS_LOCAL_PUSH
        ]
        registry = dr.async_get(self.hass)
        kept = []
        for device in self.devices if sources else ():
            agt, me = device.get(HUB_ID_KEY), device.get(DEVICE_ID_KEY)
            found = []
            for source in sources:
                synced = source.runtime_data.client.foreign_devices(gateway_id(agt))
                old = synced.get(me)
                if old is None or old[DEVICE_TYPE_KEY] != device[DEVICE_TYPE_KEY]:
                    continue
                identifier = (DOMAIN, old[HUB_ID_KEY], me)
                found += [
                    (old, entry)
                    for entry in dr.async_entries_for_config_entry(
                        registry, source.entry_id
                    )
                    if identifier in entry.identifiers
                ]
            if found and (len(found) > 1 or not self._adopt_device(device, *found[0])):
                kept.append(me)
        if kept:
            _LOGGER.warning(
                "设备 %s 在其他本地条目下建过实体，但归属不唯一或本条目已有对应实体，"
                "没有自动迁移，原实体保留。",
                ", ".join(kept),
            )

    def _adopt_device(
        self, device: dict[str, Any], old: dict[str, Any], entry: dr.DeviceEntry
    ) -> bool:
        """迁移一台设备的注册表记录；实体 ID、名称、停用状态不变。不能迁移时返回 False。"""
        agt, me, devtype = (
            device[key] for key in (HUB_ID_KEY, DEVICE_ID_KEY, DEVICE_TYPE_KEY)
        )
        entry_id = self.config_entry.entry_id
        devices, entities = dr.async_get(self.hass), er.async_get(self.hass)
        identifier = (DOMAIN, agt, me)
        if any(
            identifier in own.identifiers
            for own in dr.async_entries_for_config_entry(devices, entry_id)
        ):
            return False

        old_prefix = generate_unique_id(devtype, old[HUB_ID_KEY], me)
        new_prefix = generate_unique_id(devtype, agt, me)
        moves = {}
        for entity in er.async_entries_for_device(
            entities, entry.id, include_disabled_entities=True
        ):
            if entity.platform != DOMAIN:
                continue
            suffix = entity.unique_id.removeprefix(old_prefix)
            unique_id = new_prefix + suffix
            if suffix == entity.unique_id or entities.async_get_entity_id(
                entity.domain, DOMAIN, unique_id
            ):
                return False
            moves[entity.entity_id] = unique_id

        # 先迁实体再迁设备：设备换条目时，HA 会删掉仍挂在原条目下的实体
        for entity_id, unique_id in moves.items():
            entities.async_update_entity(
                entity_id, config_entry_id=entry_id, new_unique_id=unique_id
            )
        devices.async_update_device(
            entry.id,
            new_config_entry_id=entry_id,
            new_identifiers={identifier},
            via_device_id=self.gateway_device_id(agt),
        )
        _LOGGER.info("设备 %s 的 %d 个实体已迁移到所属网关的条目。", me, len(moves))
        return True

    @callback
    def _warn_unloaded_sources(self) -> None:
        """本条目首次建立设备时，若未加载的本地条目下有同号同型号的记录，提示用户。

        那个条目没有设备表，分不出记录是它自己的设备还是从本网关同步来的，所以不迁移；
        本条目建好自己的实体之后，旧实体就不会再自动迁移。已经在用的条目新增设备时
        不提示：照提示删除重加，会丢掉它已有的实体登记。
        """
        sources = [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.entry_id != self.config_entry.entry_id
            and entry.state is not ConfigEntryState.LOADED
            and entry.data.get(CONF_TYPE) == CONN_CLASS_LOCAL_PUSH
        ]
        if not sources:
            return
        registry, entities = dr.async_get(self.hass), er.async_get(self.hass)
        registered = {
            identifier
            for own in dr.async_entries_for_config_entry(
                registry, self.config_entry.entry_id
            )
            for identifier in own.identifiers
        }
        new = {
            device[DEVICE_ID_KEY]: device
            for device in self.devices
            if (DOMAIN, device[HUB_ID_KEY], device[DEVICE_ID_KEY]) not in registered
        }
        for source in sources:
            found = set()
            for entity in er.async_entries_for_config_entry(entities, source.entry_id):
                entry = entity.device_id and registry.async_get(entity.device_id)
                for identifier in entry.identifiers if entry else ():
                    device = new.get(identifier[-1])
                    if device is not None and entity.unique_id.startswith(
                        generate_unique_id(device[DEVICE_TYPE_KEY], *identifier[1:])
                    ):
                        found.add(identifier[-1])
            if found:
                _LOGGER.warning(
                    "本地条目 %s 当前没有加载，其中有与本网关同号同型号的设备 %s。如果它们"
                    "是从本网关同步过去的，要保留原来的实体 ID 和名称，请删除刚添加的条目"
                    " %s，等 %s 加载成功后再重新添加。",
                    source.title,
                    ", ".join(sorted(found)),
                    self.config_entry.title,
                    source.title,
                )

    async def _cleanup_local_task(self) -> None:
        """断开本地客户端并等待连接任务结束；任务以非取消异常结束时原样重抛。"""
        if self._local_task is None:
            return
        self.client.disconnect()
        self._local_task.cancel()
        await asyncio.wait([self._local_task])
        if not self._local_task.cancelled():
            self._local_task.result()

    async def _async_register_hubs(self) -> None:
        """在设备注册表中注册中枢设备。"""
        registry = dr.async_get(self.hass)
        hubs = {d[HUB_ID_KEY] for d in self.devices if HUB_ID_KEY in d}
        for hub_id in hubs:
            name = hub_id
            if self.connection_type == CONN_TYPE_LOCAL_WEB:
                name = hub_id.removesuffix(LOCAL_WEB_GATEWAY_SUFFIX)
            device_entry = registry.async_get_or_create(
                config_entry_id=self.config_entry.entry_id,
                identifiers={(DOMAIN, hub_id)},
                manufacturer=MANUFACTURER,
                name=f"LifeSmart Hub ({name[-6:]})",
                model="LifeSmart Gateway",
            )
            self._gateway_device_ids[hub_id] = device_entry.id

    async def _async_setup_background_tasks(
        self, auth_response: Optional[dict]
    ) -> None:
        """设置后台任务。

        Args:
            auth_response: OAPI 认证响应数据
        """
        # 设置定时刷新任务
        self._refresh_task_unsub = async_track_time_interval(
            self.hass, self._async_periodic_refresh, timedelta(minutes=10)
        )
        self.config_entry.async_on_unload(self._cancel_periodic_refresh)

        # OAPI 模式下设置 WebSocket 状态管理器
        if self.connection_type == CONN_CLASS_CLOUD_PUSH:
            self._state_manager = LifeSmartStateManager(
                hass=self.hass,
                config_entry=self.config_entry,
                client=self.client,
                ws_url=self.client.get_wss_url(),
                refresh_callback=self._async_periodic_refresh,
                push_callback=self.data_update_handler,
                concurrency_manager=self._concurrency_manager,  # 传递并发控制管理器
            )

            # 设置令牌过期时间
            if auth_response and "expiredtime" in auth_response:
                self._state_manager.set_token_expiry(auth_response["expiredtime"])

            self._state_manager.start()

    @callback
    def _cancel_periodic_refresh(self) -> None:
        """取消定时刷新；可重复调用。"""
        if self._refresh_task_unsub is not None:
            self._refresh_task_unsub()
            self._refresh_task_unsub = None

    async def _async_periodic_refresh(self, now=None) -> bool:
        """全量刷新设备数据；定时执行，云端重连后也执行一次。

        请求期间收到的推送合并进返回的快照；比已生效的快照更早发起的请求，返回后作废。

        Args:
            now: 当前时间（由定时器传入）

        Returns:
            取数失败、值得尽快再取时为 False；凭据失效要等重新认证，不属于这种情况
        """
        self._refresh_seq += 1
        seq = self._refresh_seq
        pushes = self._pending_refreshes[seq] = {}
        try:
            _LOGGER.debug("开始定时刷新设备数据。")
            new_devices = await self.client.async_get_all_devices()
            if self._state_manager:
                self._state_manager.credentials_confirmed()
            if seq < self._applied_refresh_seq:
                _LOGGER.debug("已有更新的设备快照，丢弃较早发起的刷新结果。")
                return True
            self._applied_refresh_seq = seq
            self.devices = _merge_pushes(new_devices, pushes)
            # 上线推送可能丢失：网关状态以这次取到的表为准，只保留请求期间报告的离线
            self._offline_hubs = {
                agt
                for (agt, me), ios in pushes.items()
                if not me and ios.get(_EVENT_IDX, {}).get("v") == _OFFLINE_VALUE
            }
            async_dispatcher_send(self.hass, refresh_signal(self.config_entry.entry_id))
            self._reload_for_changed_modes()
            if self._watch_additions:
                self._reload_for_added_devices()
            _LOGGER.debug("全局设备数据刷新完成。")
            return True
        except LifeSmartAPIError as e:
            _LOGGER.warning("因 API/认证 错误，定时刷新失败: %s", e)
            if is_credential_error(e):
                self.config_entry.async_start_reauth(self.hass)
                return True
            return False
        except Exception as err:
            _LOGGER.exception("定时刷新时发生意外错误: %s", err)
            return False
        finally:
            del self._pending_refreshes[seq]

    async def data_update_handler(self, raw_data: dict) -> None:
        """处理实时设备状态推送，按实体信号分发。

        推送来自外部（云端 WebSocket 或本地 8888 连接）：msg 不是非空 dict 时忽略；
        agt、me、idx 缺失或为 None 时取空串，devtype 缺失或为 None 时取 "unknown"。

        Args:
            raw_data: 从 WebSocket 或本地连接收到的原始数据
        """
        data = raw_data.get("msg")
        if not isinstance(data, dict) or not data:
            _LOGGER.debug("忽略 msg 不是非空 dict 的推送: %s", raw_data)
            return

        agt = data.get(HUB_ID_KEY)
        hub_id = "" if agt is None else str(agt).strip()
        me = data.get(DEVICE_ID_KEY)
        device_id = "" if me is None else str(me).strip()
        device_type = data.get(DEVICE_TYPE_KEY)
        if device_type is None:
            device_type = "unknown"
        idx = data.get(SUBDEVICE_INDEX_KEY)
        sub_device_key = "" if idx is None else str(idx).strip()

        if self._should_filter_device(device_id, hub_id):
            return

        # 非 IO 事件：AI、上下线、增删等
        if sub_device_key == _EVENT_IDX:
            self._handle_ai_event(data, device_id, hub_id)
            self._handle_device_event(data, device_type, hub_id, device_id)
            return

        for pushes in self._pending_refreshes.values():
            pushes.setdefault((hub_id, device_id), {})[sub_device_key] = data

        unique_id = generate_unique_id(device_type, hub_id, device_id, sub_device_key)
        async_dispatcher_send(
            self.hass, push_signal(self.config_entry.entry_id, unique_id), data
        )
        _LOGGER.debug("状态更新已派发 -> %s: %s", unique_id, data)

        if sub_device_key == "P1":
            self._reload_if_mode_changed(hub_id, device_id, data)

    @callback
    def _handle_device_event(
        self, data: dict, device_type: Any, hub_id: str, device_id: str
    ) -> None:
        """上下线与增删、全量同步事件；AI、安防与改名事件不处理。

        devtype 为 agt 的事件是网关级的，没有设备号（PDF p122-125）。
        """
        if not hub_id or device_type in ("ai", "elog"):
            return
        if (info := data.get("info")) is not None:
            if info in ("add", "del", "full"):
                if info != "del":
                    self._watch_additions = True
                self._request_refresh()
            return

        value = data.get("v")
        if value not in (_ONLINE_VALUE, _OFFLINE_VALUE):
            return
        online = value == _ONLINE_VALUE
        if device_type == "agt":
            device_id = ""
            if online:
                self._offline_hubs.discard(hub_id)
            else:
                self._offline_hubs.add(hub_id)
        elif not device_id:
            return
        elif (device := self.get_device(hub_id, device_id)) is not None:
            device[_STAT_KEY] = int(online)

        for pushes in self._pending_refreshes.values():
            pushes.setdefault((hub_id, device_id), {})[_EVENT_IDX] = data
        # 只让实体按新状态重写，不回读设备表：表里的取值可能比推送给实体的旧
        async_dispatcher_send(
            self.hass, refresh_signal(self.config_entry.entry_id), False
        )
        if online:
            self._request_refresh()

    @callback
    def _request_refresh(self) -> None:
        """安排一次全量刷新；开始取表之前的多次请求只取一次。"""
        self._event_refresh_wanted = True
        if self._event_refresh_task is None or self._event_refresh_task.done():
            self._event_refresh_task = self.config_entry.async_create_background_task(
                self.hass,
                self._async_refresh_for_events(),
                name=f"lifesmart_event_refresh_{self.config_entry.entry_id}",
            )

    async def _async_refresh_for_events(self) -> None:
        """执行事件要求的刷新；取表期间又有事件时再取一次。失败留给定时刷新。"""
        while self._event_refresh_wanted:
            await asyncio.sleep(_EVENT_REFRESH_DELAY)
            self._event_refresh_wanted = False
            await self._async_periodic_refresh()

    def _should_filter_device(self, device_id: str, hub_id: str) -> bool:
        """检查设备是否应被过滤。

        Args:
            device_id: 设备 ID
            hub_id: 中枢 ID

        Returns:
            如果应该过滤返回 True
        """
        return device_id in self._excluded_devices or hub_id in self._excluded_hubs

    def _handle_ai_event(self, data: dict, device_id: str, hub_id: str) -> None:
        """处理 AI 事件。

        Args:
            data: 事件数据
            device_id: 设备 ID
            hub_id: 中枢 ID
        """
        if device_id in self._ai_include_items and hub_id in self._ai_include_hubs:
            _LOGGER.info("触发AI事件: %s", data)

    async def async_unload(self) -> None:
        """卸载 Hub，清理所有资源。"""
        _LOGGER.info("正在卸载 LifeSmart Hub...")

        # 停止定时刷新任务
        self._cancel_periodic_refresh()

        # 停止 WebSocket 状态管理器
        if self._state_manager:
            await self._state_manager.stop()

        # 清理客户端自己维护的连接（云端不会设置 _local_task）
        await self._cleanup_local_task()

        # 关闭并发控制管理器
        await self._concurrency_manager.shutdown()

        _LOGGER.info("LifeSmart Hub 已成功卸载。")

    @property
    def available(self) -> bool:
        """能否取到数据；为 False 时本条目的实体全部不可用。"""
        return self._connected

    def device_available(self, agt: str, me: str) -> bool:
        """子设备实体是否可用；设备表没有 stat 时按在线。"""
        if not self.available or agt in self._offline_hubs:
            return False
        device = self.get_device(agt, me)
        return device is not None and device.get(_STAT_KEY) != 0

    # 便利方法，供平台实体使用
    def get_devices(self) -> list[dict]:
        """获取设备列表。

        Returns:
            设备列表
        """
        return self.devices

    @property
    def resolved_devices(self) -> tuple[tuple[dict[str, Any], DeviceConfig], ...]:
        """setup 时解析成功的（设备, 配置）组，按设备表顺序，已剔除排除项。"""
        return self._resolved_devices

    def resolve_devices(self) -> None:
        """解析当前设备表；无法解析的设备各记一条 warning 后跳过。"""
        resolved, failed = resolve_device_table(
            self.get_devices(), *self.get_exclude_config(), get_device_resolver()
        )
        for device, error_message in failed:
            _LOGGER.warning(
                "Skipping unresolvable LifeSmart device (agt=%s, me=%s, "
                "devtype=%s): %s",
                device.get(HUB_ID_KEY),
                device.get(DEVICE_ID_KEY),
                device.get(DEVICE_TYPE_KEY),
                error_message,
            )
        self._resolved_devices = resolved
        self._work_modes = {
            (device.get(HUB_ID_KEY), device.get(DEVICE_ID_KEY)): _loaded_work_mode(
                device.get(DEVICE_DATA_KEY, {}).get("P1")
            )
            for device, config in resolved
            if config.device_type in _CONTROLLER_TYPES
        }

    def get_device(self, agt: str, me: str) -> dict[str, Any] | None:
        """按网关与设备 ID 在当前设备表中查找设备，不存在时返回 None。"""
        for device in self.get_devices():
            if device.get(HUB_ID_KEY) == agt and device.get(DEVICE_ID_KEY) == me:
                return device
        return None

    def gateway_device_id(self, agt: str) -> str | None:
        """返回 setup 时注册的网关设备的注册表 ID；未注册的网关返回 None。"""
        return self._gateway_device_ids.get(agt)

    def get_client(self) -> LifeSmartClientBase:
        """获取客户端实例。

        Returns:
            客户端实例
        """
        return self.client

    def get_exclude_config(self) -> tuple[set[str], set[str]]:
        """获取排除配置。

        Returns:
            (排除设备集合, 排除中枢集合)
        """
        return self._excluded_devices, self._excluded_hubs

    def get_concurrency_stats(self) -> Dict[str, Any]:
        """获取并发控制统计信息（用于诊断）。"""
        return self._concurrency_manager.get_concurrency_stats()


type LifeSmartConfigEntry = ConfigEntry[LifeSmartHub]


class LifeSmartStateManager:
    """LifeSmart WebSocket 状态管理器。

    负责维护与 LifeSmart 云端的 WebSocket 长连接，处理实时状态更新、
    认证、心跳维持以及连接中断后的自动重连。

    现已集成网络质量检测器，支持根据网络状况自适应调整连接参数。
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        client: LifeSmartOpenAPIClient,
        ws_url: str,
        refresh_callback: Callable[[], Awaitable[bool]],
        push_callback: Callable[[dict], Awaitable[None]],
        concurrency_manager: ConcurrencyManager,
        retry_interval: int = 10,
        max_retries: int = 60,
    ) -> None:
        """初始化 WebSocket 状态管理器。

        Args:
            hass: Home Assistant 核心实例
            config_entry: 集成配置条目
            client: OAPI 客户端实例
            ws_url: WebSocket 连接地址
            refresh_callback: 全量刷新回调函数，返回 False 表示要尽快再取
            push_callback: 实时推送（io 消息）回调函数
            concurrency_manager: 并发控制管理器
            retry_interval: 初始重试间隔（秒）- 现在会根据网络质量动态调整
            max_retries: 最大重试次数 - 现在会根据网络质量动态调整
        """
        self.hass = hass
        self.config_entry = config_entry
        self.client = client
        self.ws_url = ws_url
        self.refresh_callback = refresh_callback
        self.push_callback = push_callback
        self.retry_interval = retry_interval
        self.max_retries = max_retries
        self._concurrency_manager = concurrency_manager

        # 初始化网络质量检测器
        network_mode = config_entry.options.get(CONF_WS_NETWORK_MODE, "auto")
        self._network_detector = NetworkQualityDetector(network_mode)

        # WebSocket连接相关
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._connection_lock = self._concurrency_manager._connection_lock
        self._retry_count = 0
        self._ws_task: Optional[asyncio.Task] = None
        self._token_task: Optional[asyncio.Task] = None
        self._should_stop = False
        self._last_disconnect_time: Optional[datetime] = None
        self._token_expiry_time: int = 0
        # 凭据可能已恢复：刷新到新令牌，或 HTTP 接口用现有令牌请求成功
        self._credentials_event = asyncio.Event()
        self._reconnect_refresh_task: Optional[asyncio.Task] = None

        # 网络质量相关状态
        self._current_network_quality = "normal"
        self._last_quality_check = 0

        # 获取用户自定义配置
        self._custom_heartbeat_interval = config_entry.options.get(
            CONF_WS_HEARTBEAT_INTERVAL
        )
        self._custom_max_reconnect_attempts = config_entry.options.get(
            CONF_WS_MAX_RECONNECT_ATTEMPTS
        )

    def start(self) -> None:
        """启动 WebSocket 连接和令牌刷新管理循环。"""
        if not self._ws_task or self._ws_task.done():
            self._should_stop = False
            self._ws_task = self.config_entry.async_create_background_task(
                self.hass,
                self._connection_handler(),
                name=f"lifesmart_ws_{self.config_entry.entry_id}",
            )
            _LOGGER.info("LifeSmart WebSocket 状态管理器已启动。")
        if not self._token_task or self._token_task.done():
            self._token_task = self.config_entry.async_create_background_task(
                self.hass,
                self._token_refresh_handler(),
                name=f"lifesmart_token_{self.config_entry.entry_id}",
            )
            _LOGGER.info("LifeSmart 令牌刷新管理器已启动。")

    def set_token_expiry(self, expiry_timestamp: int):
        """设置令牌的过期时间戳。

        Args:
            expiry_timestamp: 过期时间戳
        """
        self._token_expiry_time = expiry_timestamp
        _LOGGER.info(
            "令牌过期时间已设置为: %s", datetime.fromtimestamp(expiry_timestamp)
        )

    def credentials_confirmed(self) -> None:
        """凭据可用：推送因凭据失效暂停时恢复连接。"""
        self._credentials_event.set()

    async def _connection_handler(self):
        """主连接处理循环：除停止或取消外不退出，任何失败都按退避重试。"""
        while not self._should_stop:
            try:
                # 使用并发控制管理器保护连接操作
                await self._concurrency_manager.safe_connection_operation(
                    self._run_connection
                )

            except asyncio.CancelledError:
                _LOGGER.info("WebSocket 连接任务被取消")
                raise  # 不应该捕获取消异常

            except LifeSmartAPIError as e:
                if is_credential_error(e):
                    await self._wait_for_credentials(e)
                    continue
                _LOGGER.warning("WebSocket 认证未通过，将重试: %s", e)

            except (aiohttp.ClientError, OSError, json.JSONDecodeError) as e:
                _LOGGER.warning(
                    "WebSocket 连接失败，将进行第 %d 次重试: %s",
                    self._retry_count + 1,
                    e or type(e).__name__,
                )

            except Exception as e:
                _LOGGER.error(
                    "WebSocket连接处理器发生未预期的%s异常: %s",
                    type(e).__name__,
                    e,
                    exc_info=True,
                )

            if not self._should_stop:
                await self._schedule_retry()

    async def _run_connection(self) -> None:
        """建立一条连接，认证后持续接收，直到连接结束；结束时关闭这条连接。"""
        _LOGGER.info("正在尝试建立 WebSocket 连接...")
        ws = self._ws = await self._create_websocket()
        try:
            _LOGGER.info("WebSocket 底层连接已建立，正在进行认证...")
            await self._perform_auth()
            _LOGGER.info("认证成功，开始监听消息...")
            await self._message_consumer()
        finally:
            # 认证未通过或接收出错时连接仍打开，不关闭会与重连后的连接并存
            if not ws.closed:
                await ws.close()

    async def _wait_for_credentials(self, err: Exception) -> None:
        """凭据失效：发起重新认证，暂停重连，直到凭据可用。

        用户重新认证后条目会重载，由新的状态管理器连接；认证期间后台恰好换了令牌时
        事件已置位，立即用新令牌重连。
        """
        if self._last_disconnect_time is None:
            self._last_disconnect_time = datetime.now()
        if not self._credentials_event.is_set():
            _LOGGER.error("凭据已失效，暂停推送连接并提示重新认证: %s", err)
            self.config_entry.async_start_reauth(self.hass)
        await self._credentials_event.wait()

    async def _create_websocket(self) -> aiohttp.ClientWebSocketResponse:
        """创建新的 WebSocket 连接。

        Returns:
            WebSocket 连接实例

        Raises:
            aiohttp.ClientConnectorCertificateError: SSL 证书验证失败
        """
        session = async_get_clientsession(self.hass)

        # 获取当前网络质量的超时配置
        timeout_config = self._network_detector.get_timeout_config(
            self._current_network_quality
        )
        heartbeat_interval = self._get_heartbeat_interval()

        _LOGGER.debug(
            "创建WebSocket连接 - 网络质量: %s, 心跳间隔: %ds, 接收超时: %ds",
            self._current_network_quality,
            heartbeat_interval,
            timeout_config["receive"],
        )

        try:
            return await session.ws_connect(
                self.ws_url,
                heartbeat=heartbeat_interval,
                compress=15,
                receive_timeout=timeout_config["receive"],
            )
        except aiohttp.ClientConnectorCertificateError as e:
            _LOGGER.error("证书验证失败，请检查服务器区域设置: %s", e)
            raise

    async def _perform_auth(self):
        """执行 WebSocket 认证流程。

        收到并校验认证成功的应答之后才算已连接。

        Raises:
            LifeSmartAuthError: 被服务端拒绝；10005、10006 表示凭据失效
            ConnectionError: 认证阶段连接被关闭或收到非文本帧
        """
        timeout_config = self._network_detector.get_timeout_config(
            self._current_network_quality
        )
        auth_timeout = timeout_config["auth"]

        self._credentials_event.clear()
        auth_payload = self.client.generate_wss_auth()
        _LOGGER.debug("发送 WebSocket 认证载荷: %s", auth_payload)
        await self._ws.send_str(auth_payload)

        response = await self._ws.receive(timeout=auth_timeout)
        if response.type != aiohttp.WSMsgType.TEXT:
            raise ConnectionError(f"服务器返回了非预期的响应类型: {response.type}")

        data = json.loads(response.data)
        _LOGGER.debug("收到 WebSocket 认证响应: %s", data)

        code = _error_code(data.get("code"))
        if not (code == 0 and data.get("message") == "success"):
            error_msg = data.get("message", "未知认证错误")
            raise LifeSmartAuthError(f"认证被服务器拒绝: {error_msg}", code)

        _LOGGER.info("✅ WebSocket 认证成功。")

        # 处理断线重连后的全量刷新
        if self._last_disconnect_time is not None:
            disconnect_duration = datetime.now() - self._last_disconnect_time
            _LOGGER.warning(
                "WebSocket 已断开 %d 秒后重连，将触发一次全量设备刷新。",
                int(disconnect_duration.total_seconds()),
            )
            # 上一次重连的补刷新还没返回时作废，只保留最近一次重连发起的
            if self._reconnect_refresh_task:
                self._reconnect_refresh_task.cancel()
            self._reconnect_refresh_task = (
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._refresh_after_reconnect(),
                    name=f"lifesmart_reconnect_refresh_{self.config_entry.entry_id}",
                )
            )

        # 连接成功后重置状态
        self._last_disconnect_time = None
        self._retry_count = 0

    async def _refresh_after_reconnect(self) -> None:
        """重连后补取设备表；失败时按重连的退避间隔再取，不等定时刷新。"""
        attempt = 0
        while await self.refresh_callback() is False:
            attempt += 1
            base_delay = self._network_detector.get_timeout_config(
                self._current_network_quality
            )["reconnect_base"]
            await asyncio.sleep(
                calculate_reconnect_delay(
                    attempt, base_delay, self._current_network_quality
                )
            )

    async def _message_consumer(self):
        """持续消费来自 WebSocket 的消息。

        Raises:
            asyncio.CancelledError: 任务被取消
        """
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    # 使用并发控制管理器处理消息
                    await self._concurrency_manager.safe_message_processing(
                        self._process_text_message, msg.data
                    )
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    _LOGGER.warning("WebSocket 连接已关闭或出错，将重新连接。")
                    break
        except asyncio.CancelledError:
            _LOGGER.info("WebSocket 消息监听任务已被取消。")
            raise
        except Exception:
            _LOGGER.error("在消息消费循环中发生异常，将重新连接。")
            raise

    async def _process_text_message(self, raw_data: str):
        """处理单条文本消息。

        Args:
            raw_data: 原始消息数据
        """
        try:
            _LOGGER.debug("收到 WebSocket 消息: %s", raw_data)
            data = json.loads(raw_data)
            if data.get("type") == "io":
                await self.push_callback(data)
        except json.JSONDecodeError:
            _LOGGER.warning("无法解析收到的 WebSocket 消息: %s", raw_data[:200])
        except Exception as err:
            _LOGGER.exception("处理 WebSocket 消息时发生错误: %s", err)

    async def _schedule_retry(self):
        """调度下一次重连尝试。"""
        if self._last_disconnect_time is None:
            self._last_disconnect_time = datetime.now()

        self._retry_count += 1
        max_attempts = self._get_max_reconnect_attempts()

        # 使用智能重连延迟计算
        timeout_config = self._network_detector.get_timeout_config(
            self._current_network_quality
        )
        base_delay = timeout_config["reconnect_base"]

        delay = calculate_reconnect_delay(
            self._retry_count, base_delay, self._current_network_quality
        )

        if max_attempts < self._retry_count:
            _LOGGER.warning(
                "WebSocket 重试已超过 %s 次，将以封顶退避 %.1f 秒持续重试 "
                "(第 %d 次, 网络质量: %s)。",
                max_attempts,
                delay,
                self._retry_count,
                self._current_network_quality,
            )
        else:
            _LOGGER.info(
                "WebSocket 连接断开，将在 %.1f 秒后进行第 %d 次重试 (网络质量: %s)。",
                delay,
                self._retry_count,
                self._current_network_quality,
            )
        await asyncio.sleep(delay)

    async def _token_refresh_handler(self):
        """后台任务，定期检查和刷新令牌。"""
        await asyncio.sleep(60)  # 启动后等待

        # 配置常量 - 避免硬编码
        TOKEN_CHECK_INTERVAL_SECONDS = 3600  # 1小时检查一次
        TOKEN_REFRESH_THRESHOLD_DAYS = 275  # 275天提前刷新

        check_interval_seconds = TOKEN_CHECK_INTERVAL_SECONDS

        while not self._should_stop:
            try:
                # 等待令牌过期时间设置
                if self._token_expiry_time == 0:
                    await asyncio.sleep(check_interval_seconds)
                    continue

                now = int(time.time())
                time_to_expiry = self._token_expiry_time - now
                refresh_threshold = TOKEN_REFRESH_THRESHOLD_DAYS * 24 * 3600

                if time_to_expiry < refresh_threshold:
                    _LOGGER.info(
                        "令牌即将在 %.1f 小时内过期，开始刷新...", time_to_expiry / 3600
                    )

                    # 使用并发控制管理器进行令牌刷新和配置更新
                    old_token = self.config_entry.data.get(CONF_LIFESMART_USERTOKEN)
                    try:
                        new_token_data = (
                            await self._concurrency_manager.safe_token_refresh(
                                self.client.async_refresh_token
                            )
                        )

                        # 更新配置并设置新的过期时间；刷新期间用户已改过凭据时不覆盖
                        current_data = dict(self.config_entry.data)
                        if current_data.get(CONF_LIFESMART_USERTOKEN) == old_token:
                            current_data[CONF_LIFESMART_USERTOKEN] = new_token_data[
                                "usertoken"
                            ]
                            await self._concurrency_manager.safe_config_update(
                                lambda: self.hass.config_entries.async_update_entry(
                                    self.config_entry, data=current_data
                                )
                            )
                        self.credentials_confirmed()

                        self.set_token_expiry(new_token_data["expiredtime"])
                        _LOGGER.info("令牌刷新成功。")

                    except LifeSmartAuthError as e:
                        _LOGGER.error("自动刷新令牌失败: %s。将在1小时后重试。", e)
                        if is_credential_error(e):
                            self.config_entry.async_start_reauth(self.hass)
                else:
                    _LOGGER.debug(
                        "令牌有效期充足 (剩余 %.1f 小时)。",
                        time_to_expiry / 3600,
                    )

                await asyncio.sleep(check_interval_seconds)

            except asyncio.CancelledError:
                _LOGGER.info("令牌刷新任务已被取消。")
                break
            except Exception as e:
                _LOGGER.error("令牌刷新处理器发生异常: %s。", e)
                await asyncio.sleep(check_interval_seconds)

    async def stop(self):
        """停止 WebSocket 连接和管理任务。"""
        _LOGGER.info("正在停止 LifeSmart WebSocket 状态管理器...")
        self._should_stop = True

        # 获取当前网络质量的超时配置（关闭连接与等待任务都要用）
        timeout_config = self._network_detector.get_timeout_config(
            self._current_network_quality
        )
        close_timeout = timeout_config["close"]
        heartbeat_timeout = timeout_config["heartbeat"]

        # 1. 安全关闭 WebSocket 连接，改进资源清理
        if self._ws and not self._ws.closed:
            try:
                # 发送关闭帧并等待对端关闭
                await asyncio.wait_for(self._ws.close(code=1000), timeout=close_timeout)
                _LOGGER.debug("WebSocket连接已正常关闭")
            except asyncio.TimeoutError:
                _LOGGER.warning("WebSocket关闭超时，进行强制清理")
            except Exception as e:
                _LOGGER.error("WebSocket关闭异常: %s", e)
            finally:
                # 清理引用但不直接设置为None（避免内存泄漏）
                self._ws = None

        # 2. 取消所有任务并等待结束；超时未结束的任务放在 pending 中返回
        tasks = [
            t
            for t in (self._ws_task, self._token_task)
            if t is not None and not t.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=heartbeat_timeout)
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    _LOGGER.warning("任务异常结束: %s", task.exception())
            if pending:
                _LOGGER.warning("任务取消超时，仍有 %d 个任务未完成", len(pending))

        _LOGGER.info("LifeSmart 状态管理器已完全停止。")

    async def _update_network_quality(self):
        """更新网络质量检测。"""
        try:
            new_quality = await self._network_detector.detect_network_quality(
                self.ws_url
            )
            if new_quality != self._current_network_quality:
                _LOGGER.info(
                    "网络质量变化: %s -> %s, 调整连接参数",
                    self._current_network_quality,
                    new_quality,
                )
                self._current_network_quality = new_quality
                # 重置重试计数器，给新的网络环境更多机会
                self._retry_count = max(0, self._retry_count - 5)
        except Exception as e:
            _LOGGER.warning("网络质量检测失败: %s", e)

    def _get_max_reconnect_attempts(self) -> int:
        """获取最大重连次数（考虑用户自定义配置）。"""
        if self._custom_max_reconnect_attempts:
            return self._custom_max_reconnect_attempts
        return self._network_detector.get_max_reconnect_attempts(
            self._current_network_quality
        )

    def _get_heartbeat_interval(self) -> int:
        """获取心跳间隔（考虑用户自定义配置）。"""
        if self._custom_heartbeat_interval:
            return self._custom_heartbeat_interval
        return self._network_detector.get_heartbeat_interval(
            self._current_network_quality
        )
