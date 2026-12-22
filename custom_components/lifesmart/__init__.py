"""LifeSmart Home Assistant 集成入口。

- async_setup：注册服务，与 config entry 是否加载无关。
- async_setup_entry：建立 hub，按设备表转发平台，监听选项变更。
- async_unload_entry：卸载已转发的平台，成功后释放 hub。
"""

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import CONN_CLASS_CLOUD_PUSH
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .core.const import DOMAIN, HUB_ID_KEY, SUPPORTED_PLATFORMS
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
    connection_type: str | None = None,
    options: Mapping[str, Any] | None = None,
) -> list:
    """返回当前设备集合及配置选项实际需要加载的 HA 平台。"""
    active_platforms = set()

    for device in devices:
        active_platforms.update(get_supported_platforms(device))

    if connection_type == CONN_CLASS_CLOUD_PUSH and any(
        HUB_ID_KEY in device for device in devices
    ):
        active_platforms.add(Platform.SCENE)

    if options and options.get("remotes"):
        active_platforms.add(Platform.REMOTE)

    return sorted(
        active_platforms & SUPPORTED_PLATFORMS,
        key=lambda platform: platform.value,
    )


async def async_setup_entry(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry
) -> bool:
    """建立 hub，按设备表转发平台。"""
    hub = LifeSmartHub(hass, config_entry)
    await hub.async_setup()
    hub.resolve_devices()
    hub.platforms = _get_active_platforms(
        hub.get_devices(),
        connection_type=hub.connection_type,
        options=config_entry.options,
    )
    config_entry.runtime_data = hub
    config_entry.async_on_unload(
        config_entry.add_update_listener(_async_update_listener)
    )
    if hub.platforms:
        await hass.config_entries.async_forward_entry_setups(
            config_entry, hub.platforms
        )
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
