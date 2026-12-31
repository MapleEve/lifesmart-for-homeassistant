"""LifeSmart Home Assistant 集成入口。

- async_setup：注册服务，与 config entry 是否加载无关。
- async_setup_entry：建立 hub，按设备表转发平台，监听选项变更。
- async_unload_entry：卸载已转发的平台，成功后释放 hub。
"""

from collections.abc import Mapping, Sequence
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_REGION, CONF_TYPE, CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .core.client_base import ClientCapability
from .core.config_state import region_from_legacy_url
from .core.const import (
    CONF_LIFESMART_USERID,
    CONN_TYPE_CLOUD_PUSH,
    CONN_TYPE_LOCAL_WEB,
    DOMAIN,
    HUB_ID_KEY,
    SUPPORTED_PLATFORMS,
)
from .core.helpers import get_supported_platforms
from .core.hub import LifeSmartConfigEntry, LifeSmartHub
from .core.log_redaction import get_logger
from .services import async_setup_services

_LOGGER = get_logger(__name__)

# 只支持经 UI 创建的 config entry，不接受 YAML 配置。
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """集成加载时注册服务，服务与 config entry 是否加载无关。"""
    async_setup_services(hass)
    return True


def _get_active_platforms(
    devices: list[dict],
    *,
    scenes_supported: bool = False,
    options: Mapping[str, Any] | None = None,
    discovered_ir_remotes: Sequence[Mapping[str, Any]] = (),
) -> list:
    """返回当前设备集合及配置选项实际需要加载的 HA 平台。"""
    active_platforms = set()

    for device in devices:
        active_platforms.update(get_supported_platforms(device))

    if scenes_supported and any(
        HUB_ID_KEY in device for device in devices
    ):
        active_platforms.add(Platform.SCENE)

    if (options and options.get("remotes")) or any(
        item.get("entity_platform") == "remote" for item in discovered_ir_remotes
    ):
        active_platforms.add(Platform.REMOTE)

    if any(
        item.get("entity_platform") == "climate" for item in discovered_ir_remotes
    ):
        active_platforms.add(Platform.CLIMATE)

    return sorted(
        active_platforms & SUPPORTED_PLATFORMS,
        key=lambda platform: platform.value,
    )


@callback
def _migrate_legacy_cloud_entry(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry
) -> None:
    """在注册更新监听器前幂等迁移历史云端条目的地区与唯一标识。

    兼容三种历史云端条目：
    - v25.05.01：unique_id 为 appkey，仅有 url 无 region；
    - v25.07.15：unique_id 为空；
    - v2026.05.4+：unique_id 为 userid，本函数为无操作。

    在 add_update_listener 之前执行，写入 data / unique_id 不会触发额外重载。
    若同域其他条目已占用目标 userid，跳过唯一标识迁移并记一条警告，避免撞号覆盖
    或阻断加载（HA 2026.8.0 config_entries.py:2601-2622）。
    """
    data = config_entry.data
    if data.get(CONF_TYPE, CONN_TYPE_CLOUD_PUSH) != CONN_TYPE_CLOUD_PUSH:
        return

    updates: dict[str, Any] = {}

    raw_region = data.get(CONF_REGION)
    has_region = isinstance(raw_region, str) and bool(raw_region.strip())
    if not has_region and CONF_URL in data:
        region = region_from_legacy_url(data.get(CONF_URL))
        if region is None:
            _LOGGER.warning(
                "条目 %s 的历史云端地址无法识别为已知区域，已兜底使用 auto。",
                config_entry.entry_id,
            )
            region = "auto"
        updates["data"] = {**data, CONF_REGION: region}

    raw_userid = data.get(CONF_LIFESMART_USERID)
    userid = raw_userid.strip() if isinstance(raw_userid, str) else ""
    if userid and config_entry.unique_id != userid:
        conflict = any(
            other.entry_id != config_entry.entry_id and other.unique_id == userid
            for other in hass.config_entries.async_entries(DOMAIN)
        )
        if conflict:
            _LOGGER.warning(
                "跳过条目 %s 的唯一标识迁移：同一云端账号已存在其他配置条目。",
                config_entry.entry_id,
            )
        else:
            updates["unique_id"] = userid

    if updates:
        hass.config_entries.async_update_entry(config_entry, **updates)


async def async_setup_entry(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry
) -> bool:
    """建立 hub，按设备表转发平台。"""
    _migrate_legacy_cloud_entry(hass, config_entry)
    hub = LifeSmartHub(hass, config_entry)
    await hub.async_setup()
    hub.resolve_devices()
    await hub.async_discover_ir_remotes()
    hub.platforms = _get_active_platforms(
        hub.get_devices(),
        scenes_supported=hub.get_client().supports(ClientCapability.SCENE_LIST),
        options=config_entry.options,
        discovered_ir_remotes=hub.discovered_ir_remotes,
    )
    # 防区不是设备表里的设备，只按通道决定是否装载
    if hub.connection_type == CONN_TYPE_LOCAL_WEB:
        hub.platforms.append(Platform.ALARM_CONTROL_PANEL)
    config_entry.runtime_data = hub
    config_entry.async_on_unload(
        config_entry.add_update_listener(_async_update_listener)
    )
    if hub.platforms:
        await hass.config_entries.async_forward_entry_setups(
            config_entry, hub.platforms
        )
    if not hub.ir_discovery_complete:
        hub.schedule_ir_discovery_retry()
    return True


async def async_unload_entry(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry
) -> bool:
    """卸载已转发的平台，成功后释放 hub。"""
    hub = config_entry.runtime_data
    unload_ok = await hass.config_entries.async_unload_platforms(
        config_entry, hub.platforms
    )
    if unload_ok:
        await hub.async_unload()
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """设备页的"删除"：返回 True 时由 HA 移除设备和它的实体。

    遥控器连同它的选项配置一起删除。其他设备在设备表为空时不能删；被选项排除的
    可以删。普通设备只有不在当前设备表里才能删，否则重载后又会出现。网关下还有
    设备、或仍连着时不能删。
    """
    identifier = next(
        (item for item in device_entry.identifiers if item[0] == DOMAIN), None
    )
    if identifier is None:
        return False
    remote_prefix = f"{config_entry.entry_id}_remote_"
    if identifier[1].startswith(remote_prefix):
        remote_id = identifier[1].removeprefix(remote_prefix)
        if remote_id in config_entry.options.get("remotes", {}):
            _remove_remote(hass, config_entry, remote_id)
            return True
        if config_entry.state is not ConfigEntryState.LOADED:
            return False
        hub = config_entry.runtime_data
        if not hub.get_devices() or not hub.ir_discovery_complete:
            return False
        return not any(
            item.get("entity_platform") == "remote"
            and item.get("remote_id") == remote_id
            for item in hub.discovered_ir_remotes
        )

    ir_climate_prefix = f"{config_entry.entry_id}_ir_climate_"
    if identifier[1].startswith(ir_climate_prefix):
        remote_id = identifier[1].removeprefix(ir_climate_prefix)
        if config_entry.state is not ConfigEntryState.LOADED:
            return False
        hub = config_entry.runtime_data
        if not hub.get_devices() or not hub.ir_discovery_complete:
            return False
        return not any(
            item.get("entity_platform") == "climate"
            and item.get("remote_id") == remote_id
            for item in hub.discovered_ir_remotes
        )

    # 条目没有加载就没有设备表
    if config_entry.state is not ConfigEntryState.LOADED:
        return False
    hub = config_entry.runtime_data
    # 云端偶发空表或网关临时离线时，不能据此认定设备已经不在
    if not hub.get_devices():
        return False
    if len(identifier) > 2:
        agt, me = identifier[1], identifier[2]
        return hub.should_filter_device(me, agt) or hub.get_device(agt, me) is None

    hub_id = identifier[1]
    # 网关本身没有设备 ID，只按排除网关判断
    if hub.should_filter_device("", hub_id):
        return True
    registry = dr.async_get(hass)
    if any(d.get(HUB_ID_KEY) == hub_id for d in hub.get_devices()) or any(
        device.via_device_id == device_entry.id
        for device in dr.async_entries_for_config_entry(
            registry, config_entry.entry_id
        )
    ):
        return False
    # 本地条目登录的网关，设备表里一时没有它的设备也仍连着
    return not (
        hub.connection_type != CONN_TYPE_CLOUD_PUSH
        and hub.available
        and hub.gateway_device_id(hub_id) == device_entry.id
    )


@callback
def _remove_remote(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry, remote_id: str
) -> None:
    """从选项里去掉一个遥控器；已加载的条目由更新监听器重载。"""
    remotes = dict(config_entry.options.get("remotes", {}))
    if remotes.pop(remote_id, None) is not None:
        hass.config_entries.async_update_entry(
            config_entry, options={**config_entry.options, "remotes": remotes}
        )


async def _async_update_listener(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry
) -> None:
    """用户改了选项或凭据后重载 entry（先卸载，再按新配置 setup）。

    后台换令牌也会写 entry 数据并触发本监听器，此时客户端已在用新令牌，不重载。
    """
    if not config_entry.runtime_data.needs_reload():
        _LOGGER.debug("Entry %s already uses this configuration", config_entry.entry_id)
        return

    # 记录配置更新检测和重载启动
    _LOGGER.info(
        "Configuration update detected for entry %s, initiating integration reload...",
        config_entry.entry_id,
    )

    # 记录配置变更的关键信息，便于调试
    _LOGGER.debug(
        "Config options update - Entry: %s, Title: %s, Options: %s",
        config_entry.entry_id,
        config_entry.title,
        config_entry.options,
    )

    # 执行完整的集成重载
    # async_reload会依次调用：
    # 1. async_unload_entry - 清理现有资源
    # 2. async_setup_entry - 使用新配置重新初始化
    await hass.config_entries.async_reload(config_entry.entry_id)

    _LOGGER.info(
        "LifeSmart integration reload completed successfully for entry %s",
        config_entry.entry_id,
    )
