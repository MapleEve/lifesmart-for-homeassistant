"""LifeSmart 传感器平台。

- 每个映射为 sensor 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 通配符 IO（如 `EE*`）只按设备数据中实际存在的 IO 展开。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 声明了 value_map 或 value_ranges 的 IO 是枚举传感器，数值映射为选项，未定义的值为
  未知。
- only_if_reported 的 IO 只在加载时设备数据里有它时才建实体；加载后才第一次上报的
  IO 要重新加载集成才会出现实体。
- 配置声明 attribute_generator 的 IO 附带状态属性。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.components.sensor.const import NON_NUMERIC_DEVICE_CLASSES
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.data.processors.io_processors import process_io_attributes
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import (
    expand_wildcard_ios,
    get_sensor_subdevices,
)
from .entity import (
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
    bit_field,
    match_value_range,
    parse_value_ranges,
    read_bits,
    valid_io_val,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartSensorEntityDescription(
    SensorEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart sensor 实体描述。

    io 是状态来源；key 一般与 io 相同，同一 IO 派生的第二个传感器另有 key。
    """

    io: str
    bit_shift: int = 0
    bit_mask: int = 0
    scale: float | None = None
    # 该供电电压 IO 的 val 大于 0 时，本传感器为未知
    unknown_when_powered: str | None = None
    # 接口没有给 IO 名称时用的翻译键
    default_name_key: str | None = None
    attribute_generator: str | None = None
    attribute_config: Mapping[str, Any] | None = None
    value_map: Mapping[int, str] | None = None
    value_ranges: tuple[tuple[int, int | None, str], ...] = ()


def _expects_numeric(description: SensorEntityDescription) -> bool:
    """按 HA SensorEntity 规则判断该 sensor 是否要求数值状态。"""
    if description.device_class in NON_NUMERIC_DEVICE_CLASSES:
        return False
    return (
        description.state_class is not None
        or description.native_unit_of_measurement is not None
        or description.suggested_display_precision is not None
        or description.device_class is not None
    )


def _coerce_numeric_value(raw: Any) -> int | float | Decimal | str | None:
    """数值型 sensor 外部数据边界过滤：非数值、bool 与非有限值返回 None。"""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float, Decimal)):
        try:
            return raw if math.isfinite(raw) else None
        except (TypeError, ValueError, OverflowError):
            return None
    if isinstance(raw, str):
        try:
            parsed = float(raw)
        except ValueError:
            return None
        return raw if math.isfinite(parsed) else None
    return None


def _enum_fields(io_key: str, io_config: Mapping[str, Any]) -> dict[str, Any]:
    """枚举传感器的描述字段；没有声明 value_map 与 value_ranges 时为空。"""
    value_map = io_config.get("value_map")
    raw_ranges = io_config.get("value_ranges")
    if value_map is None and raw_ranges is None:
        return {}
    if io_config.get("device_class") != SensorDeviceClass.ENUM:
        raise ValueError(f"value_map or value_ranges for {io_key} needs enum class")
    if value_map is not None and raw_ranges is not None:
        raise ValueError(f"{io_key} declares both value_map and value_ranges")
    if value_map is None:
        ranges = parse_value_ranges(io_key, raw_ranges)
        options = [name for _, _, name in ranges]
        return {"value_ranges": ranges, "options": list(dict.fromkeys(options))}
    # 配置来自设备规格数据，这里是外部数据边界
    if not isinstance(value_map, Mapping) or any(
        type(code) is not int or not isinstance(name, str)
        for code, name in value_map.items()
    ):
        raise ValueError(f"value_map for {io_key} must map int to str")
    return {
        "value_map": dict(value_map),
        "options": list(dict.fromkeys(value_map.values())),
    }


def build_sensor_description(
    io_key: str, io_config: Mapping[str, Any], *, key: str | None = None
) -> LifeSmartSensorEntityDescription:
    """由 sensor IO 配置构造实体描述。

    缺 processor_type 时抛 ValueError；device_class、state_class 声明值或枚举映射
    不合法时抛 ValueError。
    """
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in sensor IO config for {io_key}")
    declared_dc = io_config.get("device_class")
    device_class = SensorDeviceClass(declared_dc) if declared_dc else None
    declared_sc = io_config.get("state_class")
    state_class = SensorStateClass(declared_sc) if declared_sc else None
    declared_ec = io_config.get("entity_category")
    entity_category = EntityCategory(declared_ec) if declared_ec else None
    shift, mask = bit_field(io_key, io_config)
    ios = {
        io_key: LifeSmartIO(
            key=io_key,
            processor_type=processor_type,
            conversion=io_config.get("conversion"),
        )
    }
    powered_io = io_config.get("unknown_when_powered")
    if powered_io is not None:
        ios[powered_io] = LifeSmartIO(key=powered_io, processor_type="direct_value")
    return LifeSmartSensorEntityDescription(
        key=key or io_key,
        io=io_key,
        bit_shift=shift,
        bit_mask=mask,
        scale=io_config.get("scale"),
        unknown_when_powered=powered_io,
        default_name_key=io_config.get("default_name_key"),
        attribute_generator=io_config.get("attribute_generator"),
        attribute_config=io_config.get("attribute_config"),
        device_class=device_class,
        state_class=state_class,
        native_unit_of_measurement=io_config.get("unit_of_measurement"),
        icon=io_config.get("icon"),
        entity_category=entity_category,
        entity_registry_enabled_default=io_config.get(
            "entity_registry_enabled_default", True
        ),
        translation_key=io_config.get("translation_key"),
        **_enum_fields(io_key, io_config),
        ios=ios,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台已解析设备映射为 sensor 的 IO 创建实体。"""
    sensors: list[LifeSmartSensor] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        sensor_configs = config.platforms.get("sensor")
        if not sensor_configs:
            continue
        device_data = device.get(DEVICE_DATA_KEY, {})
        mapped_keys = get_sensor_subdevices(device)
        # 精确声明的 IO 先于通配符/占位 IO，已创建的 IO 不被展开重复创建
        ordered_keys = [k for k in mapped_keys if "*" not in k and "x" not in k] + [
            k for k in mapped_keys if "*" in k or "x" in k
        ]
        seen_ios: set[str] = set()
        for io_key in ordered_keys:
            io_config = sensor_configs[io_key]
            if "*" in io_key or "x" in io_key:
                io_keys = expand_wildcard_ios(io_key, device_data)
            else:
                io_keys = [io_key]
            for expanded_io in io_keys:
                if expanded_io in seen_ios:
                    continue
                seen_ios.add(expanded_io)
                if io_config.get("only_if_reported") and expanded_io not in device_data:
                    continue
                descriptions = [build_sensor_description(expanded_io, io_config)]
                descriptions += [
                    build_sensor_description(
                        expanded_io, extra, key=f"{expanded_io}_{name}"
                    )
                    for name, extra in io_config.get("extra_sensors", {}).items()
                ]
                sensors.extend(
                    LifeSmartSensor(config_entry, device, config.model, description)
                    for description in descriptions
                )
    async_add_entities(sensors)


class LifeSmartSensor(LifeSmartDeviceEntity, SensorEntity):
    """LifeSmart 传感器实体：一个实体对应一个 sensor IO。"""

    entity_description: LifeSmartSensorEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartSensorEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        if description.translation_key is not None:
            return
        io = device.get(DEVICE_DATA_KEY, {}).get(description.io)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        if sub_name and sub_name != description.io:
            self._attr_name = sub_name
        elif description.default_name_key is not None:
            self._attr_translation_key = description.default_name_key
            prefix = description.io.rstrip("0123456789")
            if description.default_name_key.endswith("_indexed"):
                self._attr_translation_placeholders = {
                    "index": description.io[len(prefix) :]
                }
        else:
            self._attr_name = description.key.upper()

    def _update_state(self) -> None:
        """由已保存的各 IO 数据计算状态与属性。"""
        desc = self.entity_description
        io = self._io_data.get(desc.io)
        raw = self._io_value(desc.io, io)
        if desc.unknown_when_powered is not None:
            supply = valid_io_val(self._io_data.get(desc.unknown_when_powered))
            if supply is not None and supply > 0:
                raw = None
        self._attr_extra_state_attributes = (
            process_io_attributes(
                {
                    "attribute_generator": desc.attribute_generator,
                    "attribute_config": desc.attribute_config,
                },
                io,
                raw,
            )
            if desc.attribute_generator and io is not None
            else None
        )
        # 值来自设备推送，位段与倍数只对整数有意义
        if desc.bit_mask:
            raw = (
                read_bits(raw, desc.bit_shift, desc.bit_mask)
                if type(raw) is int
                else None
            )
        if desc.scale is not None:
            raw = round(raw * desc.scale, 2) if type(raw) is int else None
        if desc.options is not None:
            self._attr_native_value = self._enum_value(raw)
            return
        self._attr_native_value = (
            _coerce_numeric_value(raw) if _expects_numeric(desc) else raw
        )

    def _enum_value(self, raw: Any) -> str | None:
        """把原始数值映射为选项；不是整数或没有定义时为 None。"""
        desc = self.entity_description
        # 值来自设备推送，这里是外部数据边界
        if type(raw) is not int:
            return None
        if desc.value_map is not None:
            return desc.value_map.get(raw)
        return match_value_range(desc.value_ranges, raw)

    def _update_from_device(self, device: dict[str, Any]) -> None:
        data = device.get(DEVICE_DATA_KEY, {})
        self._io_data = {key: data.get(key) for key in self.entity_description.ios}
        self._update_state()

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._io_data[io_key] = io
        self._update_state()
