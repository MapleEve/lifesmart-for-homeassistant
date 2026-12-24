"""LifeSmart 二元传感器平台。

- 每个映射为 binary_sensor 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 配置声明 attribute_generator 的 IO（如门锁 ALM、水浸 WA）附带原始值等状态属性。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.data.processors.io_processors import process_io_attributes
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import LifeSmartDeviceEntity, LifeSmartEntityDescription, LifeSmartIO

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartBinarySensorEntityDescription(
    BinarySensorEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart binary_sensor 实体描述。"""

    attribute_generator: str | None = None
    attribute_config: Mapping[str, Any] | None = None


def build_binary_sensor_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartBinarySensorEntityDescription:
    """由 binary_sensor IO 配置构造实体描述。

    缺 processor_type 时抛 ValueError；device_class 声明值不合法时抛 ValueError。
    """
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(
            f"Missing processor_type in binary_sensor IO config for {io_key}"
        )
    declared_dc = io_config.get("device_class")
    device_class = BinarySensorDeviceClass(declared_dc) if declared_dc else None
    return LifeSmartBinarySensorEntityDescription(
        key=io_key,
        device_class=device_class,
        entity_category=(
            EntityCategory(declared_ec)
            if (declared_ec := io_config.get("entity_category"))
            else None
        ),
        translation_key=io_config.get("translation_key"),
        attribute_generator=io_config.get("attribute_generator"),
        attribute_config=io_config.get("attribute_config"),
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
    """为每台已解析设备映射为 binary_sensor 的 IO 创建实体。"""
    binary_sensors: list[LifeSmartBinarySensor] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        bs_configs = config.platforms.get("binary_sensor")
        if not bs_configs:
            continue
        for io_key in get_device_platform_mapping(device).get("binary_sensor", []):
            if bs_configs[io_key].get("only_if_reported") and io_key not in device.get(
                DEVICE_DATA_KEY, {}
            ):
                continue
            binary_sensors.append(
                LifeSmartBinarySensor(
                    config_entry,
                    device,
                    config.model,
                    build_binary_sensor_description(io_key, bs_configs[io_key]),
                )
            )
    async_add_entities(binary_sensors)


class LifeSmartBinarySensor(LifeSmartDeviceEntity, BinarySensorEntity):
    """LifeSmart 二元传感器实体：一个实体对应一个 binary_sensor IO。"""

    entity_description: LifeSmartBinarySensorEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartBinarySensorEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        if description.translation_key is not None:
            return
        io = device.get(DEVICE_DATA_KEY, {}).get(description.key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        self._attr_name = (
            sub_name
            if sub_name and sub_name != description.key
            else description.key.upper()
        )

    def _apply_io(self, io_key: str, raw: dict[str, Any] | None) -> None:
        self._attr_is_on = self._io_value(io_key, raw)
        if self.entity_description.attribute_generator and raw is not None:
            self._attr_extra_state_attributes = process_io_attributes(
                {
                    "attribute_generator": self.entity_description.attribute_generator,
                    "attribute_config": self.entity_description.attribute_config,
                    "device_type": self._devtype,
                },
                raw,
                self._attr_is_on,
            )
        else:
            self._attr_extra_state_attributes = None

    def _update_from_device(self, device: dict[str, Any]) -> None:
        io_key = self.entity_description.key
        self._apply_io(io_key, device.get(DEVICE_DATA_KEY, {}).get(io_key))

    def _update_from_push(self, io_key: str, io: dict[str, Any] | None) -> None:
        self._apply_io(io_key, io)
