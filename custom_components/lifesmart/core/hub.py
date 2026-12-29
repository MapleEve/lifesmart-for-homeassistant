"""LifeSmart 集成的 hub：每个 config entry 一个实例。

- 客户端生命周期：按 entry 的连接类型在一处建立客户端（云端 OpenAPI、本地 8888
  TCP 或本地 Web），完成认证并在卸载时释放；不认识的类型直接报加载失败。
- 设备表：setup 时取全量设备并注册网关设备，之后每 10 分钟全量刷新一次。
- 推送分发：把云端 WebSocket 与本地连接收到的设备状态推送按实体信号分发，
  按 entry 选项过滤设备与网关；刷新与推送信号都带 entry_id，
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
import itertools
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Optional, Dict, Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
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
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from .client import (
    LifeSmartLocalWebClient,
    LifeSmartOpenAPIClient,
    LifeSmartTCPClient,
)
from .client.cloud_ws import LifeSmartStateManager
from .client.local_tcp_client import gateway_id
from .client.openapi_client import authorized_server
from .client_base import LifeSmartClientBase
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
    CONN_TYPE_CLOUD_PUSH,
    CONN_TYPE_LOCAL_PUSH,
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
from .error_mapping import is_credential_error
from .exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from .helpers import (
    area_event_signal,
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from .ir_remotes import async_discover_hub_ir_remotes
from .log_redaction import get_logger
from .reconnect import calculate_reconnect_delay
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
# 红外遥控器自动发现不完整时的退避重试基准延迟（秒）
_IR_RETRY_BASE_DELAY = 30.0
# 并发活跃操作诊断编号
_OP_SEQ = itertools.count(1)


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
        self._discovered_ir_remotes: tuple[dict[str, Any], ...] = ()
        self._ir_discovery_complete: bool = True
        self._ir_retry_task: Optional[asyncio.Task] = None
        self._state_manager: Optional[LifeSmartStateManager] = None
        self._local_task: Optional[asyncio.Task] = None
        self._refresh_task_unsub: Optional[Callable[[], None]] = None
        self.platforms: list[Platform] = []
        self.connection_type: str = config_entry.data.get(
            CONF_TYPE, CONN_TYPE_CLOUD_PUSH
        )

        # 选项变化时 update listener 会重载 entry，所以只在构造时解析一次
        options = config_entry.options
        self._excluded_devices = _parse_id_list(options.get(CONF_EXCLUDE_ITEMS, ""))
        self._excluded_hubs = _parse_id_list(options.get(CONF_EXCLUDE_AGTS, ""))
        if self.connection_type == CONN_TYPE_LOCAL_WEB:
            # 用户填的是 App 里的网关标识，本通道的设备表带后缀
            self._excluded_hubs = _with_web_suffix(self._excluded_hubs)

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

        # 并发互斥与消息处理限流原语
        self._token_refresh_lock = asyncio.Lock()
        self._config_update_lock = asyncio.Lock()
        self._connection_lock = asyncio.Lock()
        self._message_processing_semaphore = asyncio.Semaphore(5)
        self._active_operations: set[str] = set()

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
        if self.connection_type == CONN_TYPE_LOCAL_PUSH:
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

        if self.connection_type == CONN_TYPE_CLOUD_PUSH:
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
        if self.connection_type == CONN_TYPE_CLOUD_PUSH:
            return LifeSmartOpenAPIClient(
                self.hass,
                resolve_cloud_region(data),
                data.get(CONF_LIFESMART_APPKEY),
                data.get(CONF_LIFESMART_APPTOKEN),
                data.get(CONF_LIFESMART_USERTOKEN),
                data.get(CONF_LIFESMART_USERID),
                data.get(CONF_LIFESMART_USERPASSWORD),
                svrurl=data.get(CONF_LIFESMART_SVRURL),
                svrrgnid=data.get(CONF_LIFESMART_SVRRGNID),
            )
        if self.connection_type == CONN_TYPE_LOCAL_PUSH:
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
            op_id = f"token_refresh_{next(_OP_SEQ)}"
            self._active_operations.add(op_id)
            try:
                async with self._token_refresh_lock:
                    auth_response = await self.client.async_refresh_token()
            finally:
                self._active_operations.discard(op_id)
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
                op_id = f"config_update_{next(_OP_SEQ)}"
                self._active_operations.add(op_id)
                try:
                    async with self._config_update_lock:
                        update_res = self.hass.config_entries.async_update_entry(
                            entry, data=new_data
                        )
                        if asyncio.iscoroutine(update_res):
                            await update_res
                finally:
                    self._active_operations.discard(op_id)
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
        if self.connection_type == CONN_TYPE_CLOUD_PUSH:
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
            if not self.should_filter_device(d.get(DEVICE_ID_KEY), d.get(HUB_ID_KEY))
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
            and entry.runtime_data.connection_type == CONN_TYPE_LOCAL_PUSH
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
            and entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_PUSH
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
        if self.connection_type == CONN_TYPE_CLOUD_PUSH:
            self._state_manager = LifeSmartStateManager(
                hass=self.hass,
                config_entry=self.config_entry,
                client=self.client,
                ws_url=self.client.get_wss_url(),
                refresh_callback=self._async_periodic_refresh,
                push_callback=self.data_update_handler,
                token_refresh_lock=self._token_refresh_lock,
                config_update_lock=self._config_update_lock,
                connection_lock=self._connection_lock,
                message_processing_semaphore=self._message_processing_semaphore,
                active_operations=self._active_operations,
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
            if not self._ir_discovery_complete:
                self.schedule_ir_discovery_retry()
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

        if self.should_filter_device(device_id, hub_id):
            return

        # 非 IO 事件：上下线、增删等
        if sub_device_key == _EVENT_IDX:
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
        """上下线与增删、全量同步事件；安防事件转给防区平台，AI 与改名事件不处理。

        devtype 为 agt 的事件是网关级的，没有设备号（PDF p122-125）。
        """
        if not hub_id or device_type == "ai":
            return
        if device_type == "elog":
            async_dispatcher_send(
                self.hass, area_event_signal(self.config_entry.entry_id), data
            )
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

    def should_filter_device(self, device_id: str, hub_id: str) -> bool:
        """检查设备是否应被过滤。

        Args:
            device_id: 设备 ID
            hub_id: 中枢 ID

        Returns:
            如果应该过滤返回 True
        """
        return device_id in self._excluded_devices or hub_id in self._excluded_hubs

    async def async_unload(self) -> None:
        """卸载 Hub，清理所有资源。"""
        _LOGGER.info("正在卸载 LifeSmart Hub...")

        # 停止定时刷新任务与红外发现重试任务
        self._cancel_periodic_refresh()
        self._cancel_ir_retry_task()
        if self._ir_retry_task is not None:
            await asyncio.wait([self._ir_retry_task])
            self._ir_retry_task = None

        # 停止 WebSocket 状态管理器
        if self._state_manager:
            await self._state_manager.stop()

        # 清理客户端自己维护的连接（云端不会设置 _local_task）
        await self._cleanup_local_task()

        _LOGGER.info("LifeSmart Hub 已成功卸载。")

    @property
    def available(self) -> bool:
        """能否取到数据；为 False 时本条目的实体全部不可用。"""
        return self._connected

    def gateway_available(self, agt: str) -> bool:
        """挂在网关上的实体是否可用。"""
        return self.available and agt not in self._offline_hubs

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

    @property
    def discovered_ir_remotes(self) -> tuple[dict[str, Any], ...]:
        """setup 时在中枢上自动发现的红外遥控器列表。"""
        return self._discovered_ir_remotes

    @property
    def ir_discovery_complete(self) -> bool:
        """最近一次自动发现是否完整覆盖所有未排除红外中枢。"""
        return self._ir_discovery_complete

    async def async_discover_ir_remotes(self) -> None:
        """发现当前设备表下所有红外中枢已在 App 创建的遥控器。"""
        (
            self._discovered_ir_remotes,
            self._ir_discovery_complete,
        ) = await async_discover_hub_ir_remotes(self)

    @staticmethod
    def _ir_remote_keys(
        remotes: tuple[dict[str, Any], ...],
    ) -> set[tuple[str | None, str | None]]:
        """提取自动发现遥控器的稳定标识集合，用于判断是否需要重载。"""
        return {
            (item.get("entity_platform"), item.get("remote_id")) for item in remotes
        }

    @callback
    def _cancel_ir_retry_task(self) -> None:
        """取消红外遥控器发现后台重试任务；可重复调用。"""
        if self._ir_retry_task is not None and not self._ir_retry_task.done():
            self._ir_retry_task.cancel()

    @callback
    def schedule_ir_discovery_retry(self) -> None:
        """发现不完整时安排带退避的后台重试任务；已有任务在跑时忽略。"""
        if (
            self._ir_discovery_complete
            or self._reload_scheduled
            or (self._ir_retry_task is not None and not self._ir_retry_task.done())
        ):
            return
        self._ir_retry_task = self.config_entry.async_create_background_task(
            self.hass,
            self._async_retry_ir_discovery(),
            name=f"lifesmart_ir_retry_{self.config_entry.entry_id}",
        )
        self.config_entry.async_on_unload(self._cancel_ir_retry_task)

    async def _async_retry_ir_discovery(self) -> None:
        """按指数退避重试红外遥控器自动发现；仅在完整或新增项时重载。

        发现仍不完整且本次结果未出现新增项（如健康中枢发生瞬态失败导致数量变少）
        时，保留既有 ``_discovered_ir_remotes`` 且不重载，避免误伤正常实体。
        """
        attempt = 1
        while not self._ir_discovery_complete and not self._reload_scheduled:
            delay = calculate_reconnect_delay(
                attempt, _IR_RETRY_BASE_DELAY, add_jitter=True
            )
            attempt += 1
            await asyncio.sleep(delay)
            if self._reload_scheduled:
                return
            before_items = self._discovered_ir_remotes
            before_keys = self._ir_remote_keys(before_items)
            new_items, complete = await async_discover_hub_ir_remotes(
                self, log_failures=False
            )
            after_keys = self._ir_remote_keys(new_items)
            if complete:
                self._discovered_ir_remotes = new_items
                self._ir_discovery_complete = True
                if after_keys != before_keys:
                    _LOGGER.info(
                        "红外遥控器自动发现恢复完整（%d -> %d），重载条目以同步实体。",
                        len(before_keys),
                        len(after_keys),
                    )
                    self._schedule_reload()
                return

            added = after_keys - before_keys
            if added:
                merged = list(before_items)
                for item in new_items:
                    if (
                        item.get("entity_platform"),
                        item.get("remote_id"),
                    ) in added:
                        merged.append(item)
                self._discovered_ir_remotes = tuple(merged)
                _LOGGER.info(
                    "红外遥控器自动发现新增 %d 项（仍未完整），重载条目以补建实体。",
                    len(added),
                )
                self._schedule_reload()
                return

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
        return {
            "active_operations": len(self._active_operations),
            "operations": list(self._active_operations),
        }


type LifeSmartConfigEntry = ConfigEntry[LifeSmartHub]
