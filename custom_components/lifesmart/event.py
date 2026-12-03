"""
LifeSmart 事件平台实现。

本模块实现LifeSmart智能家居系统的事件实体：
- 事件类型只由 IO 配置的 event_value_map 决定，不按设备类型猜测
- 逐实体实时推送每条判定一次并触发事件，不按值去重
- 全局刷新只按 hub 当前设备表更新可用性，不触发事件

创建者：@MapleEve
技术架构：基于 Gen2 设备规格的统一配置管理
"""

import logging
from typing import Any

from homeassistant.components.event import EventEntity, EventDeviceClass
from homeassistant.core import HomeAssistant, callback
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
    # 事件平台相关
    EVENT_TYPES,
)
from .core.data.processors import process_io_data
from .core.entity import LifeSmartEntity
from .core.helpers import generate_unique_id
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .core.resolver import get_device_resolver

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """
    设置LifeSmart事件平台。

    从配置条目初始化事件实体，根据设备类型自动检测支持的事件类型。
    """
    hub = config_entry.runtime_data
    exclude_devices, exclude_hubs = hub.get_exclude_config()

    events = []
    for device in hub.get_devices():
        if (
            device[DEVICE_ID_KEY] in exclude_devices
            or device[HUB_ID_KEY] in exclude_hubs
        ):
            continue

        device_type = device.get(DEVICE_TYPE_KEY)
        if not device_type:
            continue

        # 检查是否支持事件平台
        platform_mapping = get_device_platform_mapping(device)
        if "event" not in platform_mapping:
            continue

        event_keys = platform_mapping.get("event", [])
        if isinstance(event_keys, dict):
            event_keys = list(event_keys)

        event_config = get_device_resolver().get_platform_config(device, "event")
        if not isinstance(event_config, dict):
            _LOGGER.warning(
                "Skipping event setup for %s: no resolved Gen2 event platform config",
                device.get(DEVICE_NAME_KEY),
            )
            continue

        # 为每个支持的事件源创建实体
        for event_key in event_keys:
            event_cfg = event_config.get(event_key)
            if isinstance(event_cfg, dict) and event_cfg.get("enabled", True):
                event = LifeSmartEvent(
                    device,
                    event_key,
                    event_cfg,
                    hub.get_client(),
                    config_entry.entry_id,
                )
                events.append(event)
                _LOGGER.debug(
                    "Added event %s for device %s",
                    event_key,
                    device.get(DEVICE_NAME_KEY),
                )

    if events:
        async_add_entities(events)
        _LOGGER.info("Added %d LifeSmart events", len(events))


class LifeSmartEvent(LifeSmartEntity, EventEntity):
    """
    LifeSmart事件实现。

    事件类型由该 IO 配置的 event_value_map 决定：处理后的值转成整数后在
    map 中查到的事件类型才触发。
    """

    def __init__(
        self,
        device: dict,
        sub_key: str,
        event_config: dict,
        client,
        entry_id: str,
    ) -> None:
        """
        初始化事件实体。

        Args:
            device: 设备信息字典
            sub_key: 子设备键名
            event_config: 事件配置信息
            client: LifeSmart API客户端实例
            entry_id: 配置条目ID，用于在全局刷新时读取 hub 当前设备表
        """
        super().__init__(device, client)
        self._device = device
        self._sub_key = sub_key
        self._event_config = event_config
        self._entry_id = entry_id
        self._attr_available = bool(device.get(DEVICE_DATA_KEY, {}))

        if not isinstance(event_config.get("event_value_map"), dict):
            _LOGGER.error(
                "Event config for %s %s has no event_value_map; "
                "this event entity will not trigger",
                device.get(DEVICE_TYPE_KEY),
                sub_key,
            )

        # 从配置获取支持的事件类型
        self._attr_event_types = event_config.get(
            "event_types", list(EVENT_TYPES.keys())
        )

        # 设置设备类别
        device_class = event_config.get("device_class", "generic")
        try:
            self._attr_device_class = EventDeviceClass(device_class)
        except ValueError:
            self._attr_device_class = EventDeviceClass.GENERIC
            _LOGGER.warning("Invalid event device class: %s", device_class)

    @property
    def unique_id(self) -> str:
        """
        返回事件的唯一ID。
        """
        return generate_unique_id(
            self._device.get(DEVICE_TYPE_KEY, ""),
            self._device.get(HUB_ID_KEY, ""),
            self._device.get(DEVICE_ID_KEY, ""),
            self._sub_key,
        )

    @property
    def name(self) -> str:
        """
        返回事件实体的名称。
        """
        device_name = self._device.get(DEVICE_NAME_KEY, "Unknown Device")
        event_name = self._event_config.get("name", self._sub_key)
        return f"{device_name} {event_name}"

    @property
    def available(self) -> bool:
        """
        返回True如果实体可用。

        构造时按传入的设备数据取初值，之后由全局刷新按 hub 当前设备表更新。
        """
        return self._attr_available

    def _trigger_event(self, event_type: str, event_data: dict | None = None) -> None:
        """
        触发事件。

        Args:
            event_type: 事件类型
            event_data: 事件数据（可选）
        """
        if event_type not in self.event_types:
            _LOGGER.warning("Unsupported event type: %s", event_type)
            return

        # 交给 Home Assistant EventEntity 记录本次事件
        super()._trigger_event(event_type, event_data or {})

        _LOGGER.debug(
            "Triggered event %s for device %s with data: %s",
            event_type,
            self._device.get(DEVICE_NAME_KEY),
            event_data,
        )

    @staticmethod
    def _to_map_key(processed_value: Any) -> int | None:
        """
        把处理后的值转成 event_value_map 的整数键。

        Args:
            processed_value: process_io_data 的返回值

        Returns:
            int | None: 整数键；None、布尔、非整数或不能转成整数时返回 None
        """
        if processed_value is None or isinstance(processed_value, bool):
            return None
        if isinstance(processed_value, int):
            return processed_value
        if isinstance(processed_value, float):
            return int(processed_value) if processed_value.is_integer() else None
        if isinstance(processed_value, str):
            try:
                return int(processed_value.strip())
            except ValueError:
                return None
        return None

    def _handle_io_data(self, io_data: dict) -> None:
        """
        按 event_value_map 判定一条 IO 数据，命中则触发事件。

        Args:
            io_data: 本 sub_key 的 IO 数据（含 type、val 等字段）
        """
        event_value_map = self._event_config.get("event_value_map")
        if not isinstance(event_value_map, dict):
            _LOGGER.debug(
                "No event_value_map for %s %s; event not triggered",
                self._device.get(DEVICE_TYPE_KEY),
                self._sub_key,
            )
            return

        processed_value = process_io_data(self._event_config, io_data)
        map_key = self._to_map_key(processed_value)
        event_type = event_value_map.get(map_key) if map_key is not None else None
        if event_type is None:
            _LOGGER.debug(
                "Value %r of %s %s is not in event_value_map; event not triggered",
                processed_value,
                self._device.get(DEVICE_TYPE_KEY),
                self._sub_key,
            )
            return

        self._trigger_event(
            event_type,
            {
                "value": processed_value,
                "device_type": self._device.get(DEVICE_TYPE_KEY),
                "sub_key": self._sub_key,
            },
        )
        self.async_write_ha_state()

    @callback
    def _handle_update(self, new_data: dict) -> None:
        """
        处理逐实体实时推送。

        载荷解析与 sensor 平台一致：有 msg 取 msg[sub_key]；有 sub_key 键取该键；
        否则按平铺 IO 处理。每条推送判定一次，不按值去重。
        """
        if not new_data:
            return

        if "msg" in new_data and isinstance(new_data["msg"], dict):
            io_data = new_data["msg"].get(self._sub_key, {})
        elif self._sub_key in new_data:
            io_data = new_data[self._sub_key]
        else:
            io_data = new_data

        if not io_data:
            return

        self._handle_io_data(io_data)

    @callback
    def _handle_global_refresh(self) -> None:
        """
        处理全局刷新：只按 hub 当前设备表更新可用性，不触发事件。
        """
        hub = self.hass.config_entries.async_get_known_entry(
            self._entry_id
        ).runtime_data
        current_device = next(
            (
                device
                for device in hub.get_devices()
                if device.get(HUB_ID_KEY) == self.agt
                and device.get(DEVICE_ID_KEY) == self.me
            ),
            None,
        )
        self._attr_available = current_device is not None and self._sub_key in (
            current_device.get(DEVICE_DATA_KEY) or {}
        )
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """
        订阅逐实体实时推送与全局刷新。

        初始数据不触发事件。
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{self.unique_id}",
                self._handle_update,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                LIFESMART_SIGNAL_UPDATE_ENTITY,
                self._handle_global_refresh,
            )
        )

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
