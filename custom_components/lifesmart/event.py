"""LifeSmart 事件平台。

- 每个映射为 event 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 只在收到该 IO 的推送时触发事件：推送值经 event_value_map 映射为事件类型，
  映射不到的值不触发。
- 初次加载与全局刷新只更新可用性，不合成事件。
- 设备数据里没有该 IO 时实体照常创建，保持可用。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from homeassistant.components.event import (
    EventDeviceClass,
    EventEntity,
    EventEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartEventEntityDescription(
    EventEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart event 实体描述。"""

    event_value_map: Mapping[int, str]


def build_event_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartEventEntityDescription:
    """由 event IO 配置构造实体描述。

    缺 processor_type、device_class 不合法、event_types 缺失或为空、
    event_value_map 缺失或含非 int 键、取值不在 event_types 中时抛 ValueError。
    """
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in event IO config for {io_key}")
    declared_class = io_config.get("device_class")
    device_class = EventDeviceClass(declared_class) if declared_class else None

    raw_types = io_config.get("event_types")
    # 配置数据校验边界：event_types 必须是非空字符串列表
    if (
        not isinstance(raw_types, (list, tuple))
        or not raw_types
        or not all(isinstance(item, str) and item for item in raw_types)
    ):
        raise ValueError(f"Invalid event_types in event IO config for {io_key}")
    event_types = list(raw_types)

    raw_map = io_config.get("event_value_map")
    # 配置数据校验边界：event_value_map 必须是 int（非 bool）到 event_types 的映射
    if not isinstance(raw_map, Mapping):
        raise ValueError(f"Missing event_value_map in event IO config for {io_key}")
    for map_key, event_type in raw_map.items():
        if (
            not isinstance(map_key, int)
            or isinstance(map_key, bool)
            or event_type not in event_types
        ):
            raise ValueError(
                f"Invalid event_value_map entry {map_key!r}: {event_type!r} "
                f"in event IO config for {io_key}"
            )
    event_value_map = MappingProxyType(dict(raw_map))

    return LifeSmartEventEntityDescription(
        key=io_key,
        device_class=device_class,
        event_types=event_types,
        event_value_map=event_value_map,
        ios={
            io_key: LifeSmartIO(
                key=io_key,
                processor_type=processor_type,
                conversion=io_config.get("conversion"),
            )
        },
    )


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台已解析设备映射为 event 的 IO 创建实体。"""
    events: list[LifeSmartEvent] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        event_configs = config.platforms.get("event")
        if not event_configs:
            continue
        for io_key in get_device_platform_mapping(device).get("event", []):
            events.append(
                LifeSmartEvent(
                    config_entry,
                    device,
                    config.model,
                    build_event_description(io_key, event_configs[io_key]),
                )
            )
    async_add_entities(events)


class LifeSmartEvent(LifeSmartDeviceEntity, EventEntity):
    """LifeSmart 事件实体：一个实体对应一个 event IO。"""

    entity_description: LifeSmartEventEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartEventEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        io = device.get(DEVICE_DATA_KEY, {}).get(description.key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        self._attr_name = (
            sub_name
            if sub_name and sub_name != description.key
            else description.key.upper()
        )

    @staticmethod
    def _to_map_key(processed_value: Any) -> int | None:
        """把处理后的 IO 值转成 event_value_map 的整数键，转不了返回 None。"""
        # 设备推送值校验边界：值类型不固定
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

    def _update_from_device(self, device: dict[str, Any]) -> None:
        """初次加载与全局刷新不合成事件。"""
        return

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        processed = self._io_value(io_key, io)
        map_key = self._to_map_key(processed)
        event_type = (
            None
            if map_key is None
            else self.entity_description.event_value_map.get(map_key)
        )
        if event_type is not None:
            self._trigger_event(
                event_type,
                {
                    "value": processed,
                    "device_type": self._devtype,
                    "sub_key": io_key,
                },
            )
