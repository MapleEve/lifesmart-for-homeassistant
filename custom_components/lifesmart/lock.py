"""
LifeSmart 门锁平台支持模块

由 @MapleEve 创建和维护

本模块为LifeSmart平台提供智能门锁设备支持，实现了对各种
智能门锁的完整控制和状态监控。

支持的门锁功能：
- 上锁/解锁控制
- 开门功能 (门閻控制)
- 门锁状态监测
- 解锁方式记录
- 电池电量监测

技术特性：
- 安全的门锁控制协议
- 多种解锁方式支持
- 实时状态同步
- 完整的错误处理和日志记录
"""

import logging
from dataclasses import asdict, is_dataclass
from typing import Any

from homeassistant.components.lock import LockEntity, LockEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import (
    # 核心常量
    DOMAIN,
    MANUFACTURER,
    HUB_ID_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_NAME_KEY,
    DEVICE_DATA_KEY,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
    # 门锁平台相关
    LOCK_STATE_LOCKED,
    LOCK_STATE_UNLOCKED,
    UNLOCK_METHOD,
)
from .core.command_dispatch import async_send_io_command_with_value, get_io_command
from .core.data.processors import process_io_data
from .core.data.processors.feature_extraction import (
    FeatureExtractionError,
    get_generation2_features,
)
from .core.entity import LifeSmartEntity
from .core.helpers import generate_unique_id
from .core.platform.platform_detection import get_device_platform_mapping
from .core.resolver import get_device_resolver

_LOGGER = logging.getLogger(__name__)


def _io_config_to_dict(io_config: Any) -> dict[str, Any]:
    """将 resolver IO 配置转换为 process_io_data 可消费的字典。"""
    if isinstance(io_config, dict):
        return io_config.copy()
    if is_dataclass(io_config):
        return asdict(io_config)
    return {}


def _get_lock_items(
    device: dict[str, Any], platform_mapping: dict[str, list[str]]
) -> list[tuple[str, dict[str, Any]]]:
    """解析真实门锁 IO 配置；不得从列表形态合成空配置。"""
    if "lock" not in platform_mapping:
        return []

    platform_config = get_device_resolver().get_platform_config(device, "lock")

    if not platform_config:
        return []

    lock_keys = platform_mapping.get("lock", [])
    if isinstance(lock_keys, dict):
        lock_keys = list(lock_keys)

    items: list[tuple[str, dict[str, Any]]] = []
    for lock_key in lock_keys:
        io_config = platform_config.get(lock_key)
        lock_cfg = _io_config_to_dict(io_config)
        if lock_cfg:
            items.append((lock_key, lock_cfg))
    return items


def _get_lock_features(device: dict[str, Any]) -> dict[str, Any] | None:
    """通过统一 Gen2 特性提取接口获取 lock_features（失败时返回 None）。"""
    try:
        return get_generation2_features(device, "lock")
    except FeatureExtractionError:
        return None


def _get_battery_io(device: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """解析规格电量 IO：resolver sensor 平台中 device_class 为 battery 的唯一 IO。

    没有或多于 1 个时返回 None；多于 1 个时记错误日志，不让平台 setup 失败。
    """
    sensor_config = get_device_resolver().get_platform_config(device, "sensor")
    if not sensor_config:
        return None

    battery_items: list[tuple[str, dict[str, Any]]] = []
    for io_key, io_config in sensor_config.items():
        io_cfg = _io_config_to_dict(io_config)
        if io_cfg.get("device_class") == "battery":
            battery_items.append((io_key, io_cfg))

    if len(battery_items) > 1:
        _LOGGER.error(
            "Lock device %s declares multiple battery IOs %s; battery_level disabled",
            device.get(DEVICE_ID_KEY),
            [io_key for io_key, _ in battery_items],
        )
        return None

    return battery_items[0] if battery_items else None


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """
    从配置条目设置 LifeSmart 门锁设备。
    """
    hub = hass.data[DOMAIN][config_entry.entry_id]["hub"]
    exclude_devices, exclude_hubs = hub.get_exclude_config()

    locks = []
    for device in hub.get_devices():
        if (
            device[DEVICE_ID_KEY] in exclude_devices
            or device[HUB_ID_KEY] in exclude_hubs
        ):
            continue

        device_type = device.get(DEVICE_TYPE_KEY)
        if not device_type:
            continue

        # 检查是否支持门锁平台
        platform_mapping = get_device_platform_mapping(device)
        if "lock" not in platform_mapping:
            continue

        lock_items = _get_lock_items(device, platform_mapping)
        lock_features = _get_lock_features(device)

        # 为每个支持的门锁子设备创建实体
        for lock_key, lock_cfg in lock_items:
            if lock_cfg.get("enabled", True):
                lock = LifeSmartLock(
                    device,
                    lock_key,
                    lock_cfg,
                    hub,
                    lock_features=lock_features,
                )
                locks.append(lock)
                _LOGGER.debug(
                    "Added lock %s for device %s",
                    lock_key,
                    device.get(DEVICE_NAME_KEY),
                )

    if locks:
        async_add_entities(locks)
        _LOGGER.info("Added %d LifeSmart locks", len(locks))


class LifeSmartLock(LifeSmartEntity, LockEntity):
    """
    LifeSmart 门锁设备实现类。
    """

    def __init__(
        self,
        device: dict,
        sub_key: str,
        lock_config: dict,
        hub,
        lock_features: dict[str, Any] | None = None,
    ) -> None:
        """
        初始化门锁设备。
        """
        super().__init__(device, hub.get_client())
        self._device = device
        self._sub_key = sub_key
        self._hub = hub
        self._lock_config = lock_config
        self._lock_features = lock_features or {}

        # Gen2 lock_features 元数据缓存（由 _configure_features 填充）
        self._evtlo_definitions: dict[str, Any] = {}
        self._alm_bit_definitions: dict[int, dict[str, Any]] = {}
        self._alarm_states: dict[str, bool] = {}

        # 根据 Gen2 lock_features 配置 LockEntityFeature 标志位
        self._configure_features()

        self._attr_is_locked = None
        self._attr_is_locking = False
        self._attr_is_unlocking = False
        self._attr_is_jammed = False

        # 规格电量 IO（resolver 中 device_class 为 battery 的 sensor IO）
        self._battery_io = _get_battery_io(device)

        # 额外属性
        self._unlock_method = None
        self._battery_level = None

    def _configure_features(self) -> None:
        """
        根据 Gen2 lock_features 配置支持的 LockEntityFeature 标志位。

        遵循与 cover._configure_features() 相同的 Gen2 静态特性消费模式。
        lock_features 由 device_specs.py 定义，通过 get_generation2_features()
        接口提取，包含 virtual_entities（alm_bitmask/evtlo_data）元数据。

        Gen2 lock_features 结构:
          {
            "virtual_entities": {
              "alm_bitmask": { "bit_definitions": {0: {...}, 1: {...}, ...} },
              "evtlo_data":   { "data_definitions": { "lock_status": {...}, ...} },
            },
          }

        消费策略:
        - LockEntityFeature 标志位由 Gen2 命令元数据驱动（如 open 命令）
        - evtlo_data.data_definitions 仅缓存到 _evtlo_definitions 并写入 debug 日志，
          不参与 _handle_coordinator_update 中的属性提取
        - alm_bitmask.bit_definitions 由 binary_sensor 平台独立消费
          （通过 BitmaskPlatformMappingRegistry），锁平台仅暴露汇总报警状态
        """
        features = LockEntityFeature(0)

        if self._has_lock_command("open"):
            features |= LockEntityFeature.OPEN

        self._attr_supported_features = features

        # 缓存 lock_features 元数据：_alm_bit_definitions 供 _extract_alarm_state
        # 映射报警位；_evtlo_definitions 只用于下方 debug 日志
        virtual_entities = self._lock_features.get("virtual_entities", {})
        evtlo_data = virtual_entities.get("evtlo_data", {})
        self._evtlo_definitions = evtlo_data.get("data_definitions", {})
        alm_bitmask = virtual_entities.get("alm_bitmask", {})
        self._alm_bit_definitions = alm_bitmask.get("bit_definitions", {})

        _LOGGER.debug(
            "Configured Gen2 lock features for %s: features=%s, "
            "evtlo_data_keys=%s, alm_bit_count=%d",
            self._attr_name if hasattr(self, "_attr_name") else self._sub_key,
            self._attr_supported_features,
            list(self._evtlo_definitions.keys()),
            len(self._alm_bit_definitions),
        )

    @property
    def unique_id(self) -> str:
        """返回门锁实体的唯一 ID。"""
        return generate_unique_id(
            self._device.get(DEVICE_TYPE_KEY, ""),
            self._device.get(HUB_ID_KEY, ""),
            self._device.get(DEVICE_ID_KEY, ""),
            self._sub_key,
        )

    @property
    def name(self) -> str:
        """返回门锁实体名称。"""
        device_name = self._device.get(DEVICE_NAME_KEY, "Unknown Device")
        lock_name = self._lock_config.get("name", self._sub_key)
        return f"{device_name} {lock_name}"

    @property
    def available(self) -> bool:
        """返回实体是否可用。"""
        return bool(self._device.get(DEVICE_DATA_KEY, {}))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """返回门锁额外状态属性。

        包含 Gen2 lock_features 驱动的报警状态和事件数据属性。
        """
        attributes: dict[str, Any] = {}

        if self._unlock_method is not None:
            method_name = UNLOCK_METHOD.get(self._unlock_method, "Unknown")
            attributes["unlock_method"] = method_name

        if self._battery_level is not None:
            attributes["battery_level"] = self._battery_level

        # Gen2 lock_features 报警状态（基于 alm_bitmask.bit_definitions）
        if self._alarm_states:
            attributes["alarm_states"] = self._alarm_states
            # 提供汇总：是否有任何活跃报警
            attributes["alarm_active"] = any(self._alarm_states.values())

        return attributes

    async def async_lock(self, **kwargs: Any) -> None:
        """
        上锁。
        """
        try:
            self._attr_is_locking = True
            self.async_write_ha_state()

            await self._send_lock_command("lock", LOCK_STATE_LOCKED)

            _LOGGER.debug(
                "Locked lock %s on device %s",
                self._sub_key,
                self._device.get(DEVICE_NAME_KEY),
            )

        except Exception as err:
            _LOGGER.error(
                "Failed to lock %s on device %s: %s",
                self._sub_key,
                self._device.get(DEVICE_NAME_KEY),
                err,
            )
            raise
        finally:
            self._attr_is_locking = False
            self.async_write_ha_state()

    async def async_unlock(self, **kwargs: Any) -> None:
        """
        解锁。
        """
        try:
            self._attr_is_unlocking = True
            self.async_write_ha_state()

            await self._send_lock_command("unlock", LOCK_STATE_UNLOCKED)

            _LOGGER.debug(
                "Unlocked lock %s on device %s",
                self._sub_key,
                self._device.get(DEVICE_NAME_KEY),
            )

        except Exception as err:
            _LOGGER.error(
                "Failed to unlock %s on device %s: %s",
                self._sub_key,
                self._device.get(DEVICE_NAME_KEY),
                err,
            )
            raise
        finally:
            self._attr_is_unlocking = False
            self.async_write_ha_state()

    async def async_open(self, **kwargs: Any) -> None:
        """
        开门（门闻解锁）。
        """
        if not (self.supported_features & LockEntityFeature.OPEN):
            return

        try:
            # 发送官方 Gen2 元数据声明的开门命令；不得回退到硬编码 CMD_TYPE。
            await self._send_lock_command("open", 2)

            _LOGGER.debug(
                "Opened lock %s on device %s",
                self._sub_key,
                self._device.get(DEVICE_NAME_KEY),
            )

        except Exception as err:
            _LOGGER.error(
                "Failed to open %s on device %s: %s",
                self._sub_key,
                self._device.get(DEVICE_NAME_KEY),
                err,
            )
            raise

    def _has_lock_command(self, command_name: str) -> bool:
        """返回官方 Gen2 元数据是否声明了指定门锁命令。"""
        try:
            get_io_command(
                self._device,
                "lock",
                self._sub_key,
                command_name,
            )
        except HomeAssistantError as err:
            if str(err).startswith(
                f"No lock.{self._sub_key}.{command_name} command metadata found "
            ):
                return False
            raise
        return True

    async def _send_lock_command(self, command_name: str, value: Any) -> None:
        """
        向门锁发送控制命令。

        门锁写入必须由官方 Gen2 命令元数据驱动。文档中的
        SL_LK_LS/SL_LK_* EVTLO IO 是只读通道；如果没有命令元数据，
        async_send_io_command 会抛出 HomeAssistantError，而不是回退到猜测的
        CMD_TYPE_ON/OFF 值。
        """
        await async_send_io_command_with_value(
            self._client,
            self._device,
            "lock",
            self._sub_key,
            command_name,
            value,
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """
        处理来自协调器的更新数据。

        三步数据提取：
        1. 主 IO 端口（self._sub_key，通常为 EVTLO）→ process_io_data 获取锁状态
        2. 规格电量 IO（resolver 中 device_class 为 battery 的 sensor IO）
           → process_io_data 获取 battery_level
        3. alm_bitmask.bit_definitions 定义 ALM 端口报警位（暴露为 extra attributes）
        """
        device_data = self._device.get(DEVICE_DATA_KEY, {})

        # 一级：主 IO 端口状态提取
        lock_data = device_data.get(self._sub_key)
        if lock_data is None:
            return

        # 处理IO数据
        processed_value = process_io_data(self._lock_config, lock_data)

        if isinstance(processed_value, dict):
            # 复杂状态数据
            self._attr_is_locked = processed_value.get("is_locked")
            self._attr_is_jammed = processed_value.get("is_jammed", False)
            self._unlock_method = processed_value.get("unlock_method")
            self._battery_level = processed_value.get("battery_level")
        else:
            # 简单布尔值 - 上锁状态
            self._attr_is_locked = bool(processed_value)

        # 二级：规格电量 IO
        if self._battery_io is not None:
            battery_key, battery_cfg = self._battery_io
            if battery_key in device_data:
                battery_value = process_io_data(battery_cfg, device_data[battery_key])
                if isinstance(battery_value, (int, float)):
                    self._battery_level = int(battery_value)

        # 三级：ALM 报警 bitmask 状态
        self._extract_alarm_state(device_data)

        self.async_write_ha_state()

    @callback
    def _extract_alarm_state(self, device_data: dict[str, Any]) -> None:
        """从 ALM bitmask 提取报警状态，基于 lock_features 的 bit_definitions。

        结果以 bit_name → bool 字典形式缓存，供 extra_state_attributes 消费。
        binary_sensor 平台通过 BitmaskPlatformMappingRegistry 独立创建各报警位实体，
        锁平台仅暴露汇总报警状态。
        """
        if not self._alm_bit_definitions:
            self._alarm_states = {}
            return

        alm_data = device_data.get("ALM")
        if not isinstance(alm_data, dict) or "val" not in alm_data:
            self._alarm_states = {}
            return

        try:
            alm_value = int(alm_data["val"])
        except (TypeError, ValueError):
            self._alarm_states = {}
            return

        alarm_states: dict[str, bool] = {}
        for bit_pos, bit_def in self._alm_bit_definitions.items():
            bit_name = bit_def.get("name", f"bit_{bit_pos}")
            alarm_states[bit_name] = bool(alm_value & (1 << bit_pos))

        self._alarm_states = alarm_states

    async def async_added_to_hass(self) -> None:
        """
        订阅状态更新。
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                LIFESMART_SIGNAL_UPDATE_ENTITY,
                self._handle_coordinator_update,
            )
        )
        # 初始状态更新
        self._handle_coordinator_update()

    @property
    def device_info(self) -> DeviceInfo:
        """
        返回设备信息。
        """
        return DeviceInfo(
            identifiers={(DOMAIN, self._device.get(DEVICE_ID_KEY))},
            name=self._device.get(DEVICE_NAME_KEY),
            manufacturer=MANUFACTURER,
            model=self._device.get(DEVICE_TYPE_KEY),
            via_device=(DOMAIN, self._device.get(HUB_ID_KEY)),
        )
