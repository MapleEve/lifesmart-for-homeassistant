"""LifeSmart 温控平台（空调、风机盘管、地暖、新风、温控面板）。

- 每台有 climate 平台的设备对应一个设备级实体，配置取自 hub 已解析的设备配置，
  模式、风速、温度的 IO 与取值映射来自设备的 climate_config，不按设备类型分支。
- 开关机看电源 IO 的 type 最低位；开机时按模式 IO 的 val（可带位偏移与掩码）解析
  模式，数据里没有对应 IO 时状态为未知，实体保持可用。
- 规格书里没有定义的能力不暴露：没有 climate_config 的设备只有开关机，没有下发
  命令的风速、温度也不会出现在界面上。
- 声明了 cfg_mode_gating 的设备，可选模式与风速随配置 IO（如 P6）的位段变化。
- 命令成功之后才更新状态；模式与风速写入时保留同一 IO 上其余位。

作者: @MapleEve
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from homeassistant.components.climate import (
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    ClimateEntity,
    ClimateEntityDescription,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.climate.const import FAN_OFF
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_TENTHS, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.config.device_specs import (
    LIFESMART_CP_AIR_HVAC_MODE_MAP as RAW_LIFESMART_CP_AIR_HVAC_MODE_MAP,
)
from .core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    DEVICE_DATA_KEY,
    DOMAIN,
    IO_TYPE_EXCEPTION,
    IO_TYPE_FLOAT_MASK,
    IO_TYPE_FLOAT_VALUE,
    IO_TYPE_PRECISION_BASE,
    IO_TYPE_PRECISION_MASK,
)
from .core.data.conversion import get_io_friendly_val_spec
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0

_HVAC_MODES = {
    "auto": HVACMode.AUTO,
    "cool": HVACMode.COOL,
    "heat": HVACMode.HEAT,
    "dry": HVACMode.DRY,
    "fan_only": HVACMode.FAN_ONLY,
    "heat_cool": HVACMode.HEAT_COOL,
}
_FAN_SPEEDS = {
    "off": FAN_OFF,
    "low": FAN_LOW,
    "medium": FAN_MEDIUM,
    "high": FAN_HIGH,
    "auto": FAN_AUTO,
}
# 规格书 v2.32 第 73/75 页：风速 val 的区间（0 为停止，101 为自动，100 未定义）
_FAN_RANGE_MEDIUM_MIN = 30
_FAN_RANGE_HIGH_MIN = 65
_FAN_RANGE_HIGH_END = 100
_FAN_VAL_AUTO = 101
# 规格书 v2.32 附录 3.5.1：16 位定点值的符号换算
_INT16_MAX = 0x7FFF
_INT16_RANGE = 0x10000
_WORD_MASK = 0xFFFFFFFF


def _ha_hvac_mode(mode_name: str) -> HVACMode:
    """把设备规格里的模式字符串映射为 HVACMode；未知名称抛 ValueError。"""
    if mode_name not in _HVAC_MODES:
        raise ValueError(f"Unknown LifeSmart HVAC mode {mode_name!r}")
    return _HVAC_MODES[mode_name]


LIFESMART_CP_AIR_HVAC_MODE_MAP = {
    raw_value: _ha_hvac_mode(mode_name)
    for raw_value, mode_name in RAW_LIFESMART_CP_AIR_HVAC_MODE_MAP.items()
}


@dataclass(frozen=True, kw_only=True)
class LifeSmartClimateEntityDescription(
    ClimateEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart climate 实体描述；各 *_io 为 None 表示设备没有该能力。"""

    key: str = ""
    power_io: str | None = None
    hvac_io: str | None = None
    hvac_command: str | None = None
    hvac_bit_shift: int = 0
    hvac_bit_mask: int = 0
    hvac_mode_map: Mapping[int, HVACMode] = field(default_factory=dict)
    reverse_hvac_mode_map: Mapping[HVACMode, int] = field(default_factory=dict)
    hvac_modes: tuple[HVACMode, ...] = (HVACMode.OFF,)
    fan_io: str | None = None
    fan_status_io: str | None = None
    fan_command: str | None = None
    fan_bit_shift: int = 0
    fan_bit_mask: int = 0
    fan_mode_map: Mapping[int, str] = field(default_factory=dict)
    reverse_fan_mode_map: Mapping[str, int] = field(default_factory=dict)
    fan_modes: tuple[str, ...] = ()
    fan_uses_ranges: bool = False
    cfg_io: str | None = None
    cfg_bit_shift: int = 0
    cfg_bit_mask: int = 0
    cfg_hvac_modes: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    cfg_fan_modes: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    target_temp_io: str | None = None
    current_temp_io: str | None = None
    min_temp: float | None = None
    max_temp: float | None = None
    supported_features: ClimateEntityFeature = ClimateEntityFeature(0)


def _build_io(io_key: str, io_config: Mapping[str, Any]) -> LifeSmartIO:
    """由 IO 配置构造 LifeSmartIO；缺 processor_type 时抛 ValueError。"""
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in climate IO config for {io_key}")
    return LifeSmartIO(
        key=io_key,
        processor_type=processor_type,
        conversion=io_config.get("conversion"),
        commands={
            cmd_name: LifeSmartCommand(
                idx=cmd_meta.get("idx", io_key),
                cmd_type=resolve_command_type(cmd_meta["type"]),
                val=cmd_meta.get("val"),
            )
            for cmd_name, cmd_meta in io_config.get("commands", {}).items()
        },
    )


def _is_int(value: Any) -> bool:
    """严格整数（不接受 bool）。"""
    # 值来自设备规格数据或设备推送，这里是外部数据边界
    return isinstance(value, int) and not isinstance(value, bool)


def _raw_code(key: Any) -> int:
    """映射表的键须是整数（不接受 bool）。"""
    # 键来自设备规格数据，这里是外部数据边界
    if isinstance(key, bool):
        raise ValueError(f"Invalid raw mode value {key!r}")
    return int(key)


def _section(climate_config: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
    """取 climate_config 的一节；存在时须是带 modes 映射的字典（或 temperature）。"""
    section = climate_config.get(name)
    if section is None:
        return None
    # 配置来自设备规格数据，这里是外部数据边界
    if not isinstance(section, Mapping):
        raise ValueError(f"climate_config.{name} must be a mapping")
    if name != "temperature" and not isinstance(section.get("modes"), Mapping):
        raise ValueError(f"climate_config.{name}.modes must be a mapping")
    return section


def _temperature_range(temp_cfg: Mapping[str, Any]) -> tuple[float, float]:
    """校验并返回温度范围 (min, max)。"""
    raw_range = temp_cfg.get("range")
    # 配置来自设备规格数据，这里是外部数据边界
    if not isinstance(raw_range, Sequence) or len(raw_range) != 2:
        raise ValueError("climate_config.temperature.range must have 2 numbers")
    low, high = raw_range
    for bound in (low, high):
        if isinstance(bound, bool) or not isinstance(bound, (int, float)):
            raise ValueError("climate_config.temperature.range must be numeric")
    if not low < high:
        raise ValueError("climate_config.temperature.range must have min < max")
    return float(low), float(high)


def _code_tuple(codes: Any, known: Mapping[int, Any], label: str) -> tuple[int, ...]:
    """cfg_mode_gating 的一组模式码：整数序列，且都在对应映射表里。"""
    # 配置来自设备规格数据，这里是外部数据边界
    if isinstance(codes, str) or not isinstance(codes, Sequence):
        raise ValueError(f"climate_config.cfg_mode_gating {label} must be a list")
    for code in codes:
        if not _is_int(code) or code not in known:
            raise ValueError(
                f"climate_config.cfg_mode_gating {label} has unknown code {code!r}"
            )
    return tuple(codes)


def _cfg_gating_fields(
    gating: Any,
    hvac_map: Mapping[int, HVACMode],
    fan_map: Mapping[int, str],
) -> dict[str, Any]:
    """校验 climate_config.cfg_mode_gating，返回对应的描述字段。"""
    # 配置来自设备规格数据，这里是外部数据边界
    if not isinstance(gating, Mapping):
        raise ValueError("climate_config.cfg_mode_gating must be a mapping")
    cfg_io = gating.get("io_field")
    if not isinstance(cfg_io, str) or not cfg_io:
        raise ValueError("climate_config.cfg_mode_gating.io_field must be a string")
    bit_shift, bit_mask = gating.get("bit_shift"), gating.get("bit_mask")
    if not _is_int(bit_shift) or bit_shift < 0:
        raise ValueError("climate_config.cfg_mode_gating.bit_shift must be int >= 0")
    if not _is_int(bit_mask) or bit_mask <= 0:
        raise ValueError("climate_config.cfg_mode_gating.bit_mask must be int > 0")
    modes = gating.get("modes")
    if not isinstance(modes, Mapping) or not modes:
        raise ValueError("climate_config.cfg_mode_gating.modes must be a mapping")
    hvac_by_cfg: dict[int, tuple[int, ...]] = {}
    fan_by_cfg: dict[int, tuple[int, ...]] = {}
    for cfg_code, entry in modes.items():
        if not _is_int(cfg_code) or not isinstance(entry, Mapping):
            raise ValueError(f"Invalid cfg_mode_gating mode {cfg_code!r}")
        hvac_by_cfg[cfg_code] = _code_tuple(
            entry.get("hvac_modes"), hvac_map, "hvac_modes"
        )
        fan_by_cfg[cfg_code] = _code_tuple(entry.get("fan_modes"), fan_map, "fan_modes")
    return {
        "cfg_io": cfg_io,
        "cfg_bit_shift": bit_shift,
        "cfg_bit_mask": bit_mask,
        "cfg_hvac_modes": hvac_by_cfg,
        "cfg_fan_modes": fan_by_cfg,
    }


def build_climate_description(
    platform_ios: Mapping[str, Mapping[str, Any]],
    sensor_ios: Mapping[str, Mapping[str, Any]] | None = None,
    climate_config: Mapping[str, Any] | None = None,
) -> LifeSmartClimateEntityDescription:
    """由设备的 climate IO 与 climate_config 构造实体描述；配置不合法时抛 ValueError。

    温度、风速状态 IO 若不在 climate 平台，则从 sensor 平台 IO 里补入描述。
    没有 climate_config 时只保留开关机。
    """
    if not platform_ios:
        raise ValueError("Missing climate IO configs")
    sensors = sensor_ios or {}
    ios = {io_key: _build_io(io_key, cfg) for io_key, cfg in platform_ios.items()}

    def include(io_key: str | None) -> None:
        if io_key and io_key not in ios and io_key in sensors:
            ios[io_key] = _build_io(io_key, sensors[io_key])

    power_io = next(
        (key for key, io in ios.items() if "on" in io.commands or "off" in io.commands),
        None,
    )
    features = ClimateEntityFeature(0)
    if power_io is not None:
        if "on" in ios[power_io].commands:
            features |= ClimateEntityFeature.TURN_ON
        if "off" in ios[power_io].commands:
            features |= ClimateEntityFeature.TURN_OFF
    fields: dict[str, Any] = {"power_io": power_io}

    hvac_cfg = _section(climate_config, "hvac_modes") if climate_config else None
    if hvac_cfg is not None:
        hvac_io = hvac_cfg.get("io_field")
        mode_map: dict[int, HVACMode] = {}
        reverse_modes: dict[HVACMode, int] = {}
        hvac_modes = [HVACMode.OFF]
        for raw_key, mode_name in hvac_cfg["modes"].items():
            code, mode = _raw_code(raw_key), _ha_hvac_mode(mode_name)
            mode_map[code] = mode
            reverse_modes.setdefault(mode, code)
            if mode not in hvac_modes:
                hvac_modes.append(mode)
        hvac_commands = ios[hvac_io].commands if hvac_io in ios else {}
        fields.update(
            hvac_io=hvac_io,
            hvac_command=next(
                (name for name in ("set_mode", "set_config") if name in hvac_commands),
                None,
            ),
            hvac_bit_shift=int(hvac_cfg.get("bit_shift", 0)),
            hvac_bit_mask=int(hvac_cfg.get("bit_mask", 0)),
            hvac_mode_map=mode_map,
            reverse_hvac_mode_map=reverse_modes,
            hvac_modes=tuple(hvac_modes),
        )

    fan_cfg = _section(climate_config, "fan_modes") if climate_config else None
    if fan_cfg is not None:
        fan_io = fan_cfg.get("io_field")
        fan_status_io = fan_cfg.get("status_io") or fan_io
        include(fan_io)
        include(fan_status_io)
        fan_map: dict[int, str] = {}
        reverse_fans: dict[str, int] = {}
        fan_modes: list[str] = []
        for raw_key, speed_name in fan_cfg["modes"].items():
            if speed_name not in _FAN_SPEEDS:
                raise ValueError(f"Unknown LifeSmart fan mode {speed_name!r}")
            code, speed = _raw_code(raw_key), _FAN_SPEEDS[speed_name]
            fan_map[code] = speed
            reverse_fans.setdefault(speed, code)
            if speed not in fan_modes:
                fan_modes.append(speed)
        fan_commands = ios[fan_io].commands if fan_io in ios else {}
        fan_command = next(
            (name for name in ("set_fan_speed", "set_config") if name in fan_commands),
            None,
        )
        fan_bit_mask = int(fan_cfg.get("bit_mask", 0))
        fields.update(
            fan_io=fan_io,
            fan_status_io=fan_status_io,
            fan_command=fan_command,
            fan_bit_shift=int(fan_cfg.get("bit_shift", 0)),
            fan_bit_mask=fan_bit_mask,
            fan_mode_map=fan_map,
            reverse_fan_mode_map=reverse_fans,
            fan_modes=tuple(fan_modes),
            fan_uses_ranges=(
                fan_bit_mask == 0 and bool(fan_map) and max(fan_map) >= 15
            ),
        )
        if fan_io in ios and fan_command is not None and fan_modes:
            features |= ClimateEntityFeature.FAN_MODE

    gating = climate_config.get("cfg_mode_gating") if climate_config else None
    if gating is not None:
        gating_fields = _cfg_gating_fields(
            gating, fields.get("hvac_mode_map", {}), fields.get("fan_mode_map", {})
        )
        include(gating_fields["cfg_io"])
        fields.update(gating_fields)

    temp_cfg = _section(climate_config, "temperature") if climate_config else None
    if temp_cfg is not None:
        min_temp, max_temp = _temperature_range(temp_cfg)
        target_io = temp_cfg.get("target_io")
        current_io = temp_cfg.get("current_io")
        include(target_io)
        include(current_io)
        fields.update(
            target_temp_io=target_io,
            current_temp_io=current_io,
            min_temp=min_temp,
            max_temp=max_temp,
        )
        if target_io in ios and "set_temperature" in ios[target_io].commands:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE

    return LifeSmartClimateEntityDescription(
        ios=MappingProxyType(ios), supported_features=features, **fields
    )


def _int_val(raw: Mapping[str, Any] | None) -> int | None:
    """IO 数据的 val 字段；缺失或不是整数时为 None。"""
    if raw is None:
        return None
    val = raw.get("val")
    # val 来自设备推送，这里是外部数据边界
    if isinstance(val, bool) or not isinstance(val, int):
        return None
    return val


def _to_float(value: Any) -> float | None:
    """数值转 float；bool 与无法转换的值为 None。"""
    # 值来自设备推送，这里是外部数据边界
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bits(val: int, shift: int, mask: int) -> int:
    """取 val 的 [shift, shift+mask 位宽) 位段；mask 为 0 表示整个 val。"""
    return val if mask == 0 else (val >> shift) & mask


def _with_bits(current: int, shift: int, mask: int, code: int) -> int:
    """把 code 写入 current 的位段，保留其余位；mask 为 0 表示整个 val 就是 code。"""
    if mask == 0:
        return code
    current &= _WORD_MASK
    return (current & ~(mask << shift)) | ((code & mask) << shift)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台有 climate 平台的已解析设备创建一个设备级温控实体。"""
    climates: list[LifeSmartClimate] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        if "climate" not in get_device_platform_mapping(device):
            continue
        description = build_climate_description(
            config.platforms.get("climate", {}),
            config.platforms.get("sensor", {}),
            (config.source_mapping or {}).get("climate_config"),
        )
        climates.append(
            LifeSmartClimate(config_entry, device, config.model, description)
        )
    async_add_entities(climates)


class LifeSmartClimate(LifeSmartDeviceEntity, ClimateEntity):
    """LifeSmart 温控实体：设备级主实体，名称取设备名。"""

    entity_description: LifeSmartClimateEntityDescription
    _attr_name = None
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = PRECISION_TENTHS
    _attr_precision = PRECISION_TENTHS

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartClimateEntityDescription,
    ) -> None:
        self._io_data: dict[str, dict[str, Any]] = {}
        # 当前生效的模式/风速表；父类构造时会经 _recompute_state 按 CFG 重算
        self._active_hvac_codes: frozenset[int] | None = None
        self._active_reverse_hvac_mode_map = description.reverse_hvac_mode_map
        self._active_fan_codes: frozenset[int] | None = None
        self._active_reverse_fan_mode_map = description.reverse_fan_mode_map
        super().__init__(entry, device, model, description)
        if description.min_temp is not None:
            self._attr_min_temp = description.min_temp
        if description.max_temp is not None:
            self._attr_max_temp = description.max_temp

    def _update_from_device(self, device: dict[str, Any]) -> None:
        data = device.get(DEVICE_DATA_KEY, {})
        self._io_data = {
            io_key: dict(data[io_key])
            for io_key in self.entity_description.ios
            if io_key in data
        }
        self._recompute_state()

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._io_data[io_key] = dict(io)
        self._recompute_state()

    @staticmethod
    def _read_temperature(raw: Mapping[str, Any] | None) -> float | None:
        """优先取实际值 v；没有 v 时按规格书附录 3.5.1 由 type 与 val 换算。"""
        if raw is None:
            return None
        if raw.get("v") is not None:
            return _to_float(raw["v"])
        raw_val = raw.get("val")
        if raw_val is None:
            return None
        raw_type = raw.get("type")
        if (
            _is_int(raw_type)
            and _is_int(raw_val)
            and (
                raw_type == IO_TYPE_EXCEPTION
                or raw_type & IO_TYPE_FLOAT_MASK == IO_TYPE_FLOAT_VALUE
                or raw_type & IO_TYPE_PRECISION_MASK == IO_TYPE_PRECISION_BASE
            )
        ):
            return get_io_friendly_val_spec(raw_type, raw_val)
        value = _to_float(raw_val)
        if _is_int(raw_val) and raw_val > _INT16_MAX:
            value = float(raw_val - _INT16_RANGE)
        return None if value is None else value / 10.0

    def _decode_fan_mode(self, raw_val: int) -> str | None:
        """区间型风速按规格书第 73/75 页的区间解析，其余按映射表精确查找。"""
        desc = self.entity_description
        if not desc.fan_uses_ranges:
            return desc.fan_mode_map.get(raw_val)
        if raw_val < 0:
            return None
        if raw_val == 0:
            return FAN_OFF if FAN_OFF in desc.fan_modes else None
        if raw_val < _FAN_RANGE_MEDIUM_MIN:
            return FAN_LOW
        if raw_val < _FAN_RANGE_HIGH_MIN:
            return FAN_MEDIUM
        if raw_val < _FAN_RANGE_HIGH_END:
            return FAN_HIGH
        if FAN_AUTO in desc.fan_modes:
            return FAN_AUTO if raw_val == _FAN_VAL_AUTO else None
        return FAN_HIGH

    def _apply_cfg_gating(self) -> None:
        """按 CFG IO 的位段限定可选模式与风速；无法判定时放开描述里的全部表。"""
        desc = self.entity_description
        raw_cfg = _int_val(self._io_data.get(desc.cfg_io)) if desc.cfg_io else None
        cfg = (
            None
            if raw_cfg is None
            else _bits(raw_cfg, desc.cfg_bit_shift, desc.cfg_bit_mask)
        )
        if cfg is None or cfg not in desc.cfg_hvac_modes:
            self._active_hvac_codes = None
            self._active_reverse_hvac_mode_map = desc.reverse_hvac_mode_map
            self._attr_hvac_modes = list(desc.hvac_modes)
            self._active_fan_codes = None
            self._active_reverse_fan_mode_map = desc.reverse_fan_mode_map
            self._attr_fan_modes = list(desc.fan_modes) if desc.fan_modes else None
            self._attr_supported_features = desc.supported_features
            return
        hvac_codes = desc.cfg_hvac_modes[cfg]
        reverse_modes: dict[HVACMode, int] = {}
        for code in hvac_codes:
            reverse_modes.setdefault(desc.hvac_mode_map[code], code)
        self._active_hvac_codes = frozenset(hvac_codes)
        self._active_reverse_hvac_mode_map = reverse_modes
        self._attr_hvac_modes = [HVACMode.OFF, *reverse_modes]
        fan_codes = desc.cfg_fan_modes[cfg]
        reverse_fans: dict[str, int] = {}
        for code in fan_codes:
            reverse_fans.setdefault(desc.fan_mode_map[code], code)
        self._active_fan_codes = frozenset(fan_codes)
        self._active_reverse_fan_mode_map = reverse_fans
        self._attr_fan_modes = list(reverse_fans)
        features = desc.supported_features & ~ClimateEntityFeature.FAN_MODE
        if desc.fan_io in desc.ios and desc.fan_command is not None and reverse_fans:
            features |= ClimateEntityFeature.FAN_MODE
        self._attr_supported_features = features

    def _read_hvac_mode(self) -> HVACMode | None:
        desc = self.entity_description
        power = self._io_data.get(desc.power_io)
        if power is None:
            return None
        raw_type = power.get("type")
        # type 来自设备推送，这里是外部数据边界
        if isinstance(raw_type, bool) or not isinstance(raw_type, int):
            return None
        if not raw_type & 1:
            return HVACMode.OFF
        raw_val = _int_val(self._io_data.get(desc.hvac_io))
        if raw_val is None:
            return None
        code = _bits(raw_val, desc.hvac_bit_shift, desc.hvac_bit_mask)
        if self._active_hvac_codes is not None and code not in self._active_hvac_codes:
            return None
        return desc.hvac_mode_map.get(code)

    def _read_fan_mode(self) -> str | None:
        desc = self.entity_description
        if self._active_fan_codes is not None and not self._active_fan_codes:
            return None
        if desc.fan_status_io in self._io_data:
            io_key = desc.fan_status_io
        elif desc.fan_io in self._io_data:
            io_key = desc.fan_io
        else:
            return None
        raw_val = _int_val(self._io_data[io_key])
        if raw_val is None:
            return None
        if io_key == desc.fan_io:
            raw_val = _bits(raw_val, desc.fan_bit_shift, desc.fan_bit_mask)
        speed = self._decode_fan_mode(raw_val)
        if self._active_fan_codes is not None and speed not in self._attr_fan_modes:
            return None
        return speed

    def _recompute_state(self) -> None:
        desc = self.entity_description
        self._apply_cfg_gating()
        self._attr_hvac_mode = self._read_hvac_mode()
        self._attr_fan_mode = self._read_fan_mode()
        self._attr_current_temperature = self._read_temperature(
            self._io_data.get(desc.current_temp_io)
        )
        self._attr_target_temperature = self._read_temperature(
            self._io_data.get(desc.target_temp_io)
        )

    def _not_supported(self, command: str) -> ServiceValidationError:
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="command_not_supported",
            translation_placeholders={
                "entity_id": self.entity_id or self._attr_unique_id or "",
                "command": command,
            },
        )

    def _set_power_type(self, cmd_type: int) -> None:
        power = self._io_data.setdefault(self.entity_description.power_io, {})
        power["type"] = cmd_type

    async def async_turn_on(self) -> None:
        power_io = self.entity_description.power_io
        if power_io is None:
            raise self._not_supported("on")
        await self._async_send(power_io, "on")
        self._set_power_type(CMD_TYPE_ON)
        self._recompute_state()
        self.async_write_ha_state()

    async def async_turn_off(self) -> None:
        power_io = self.entity_description.power_io
        if power_io is None:
            raise self._not_supported("off")
        await self._async_send(power_io, "off")
        self._set_power_type(CMD_TYPE_OFF)
        self._recompute_state()
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        desc = self.entity_description
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
            return
        if (
            hvac_mode not in self._active_reverse_hvac_mode_map
            or desc.hvac_io is None
            or desc.hvac_command is None
        ):
            raise self._not_supported("set_hvac_mode")
        send_val = _with_bits(
            _int_val(self._io_data.get(desc.hvac_io)) or 0,
            desc.hvac_bit_shift,
            desc.hvac_bit_mask,
            self._active_reverse_hvac_mode_map[hvac_mode],
        )
        power_on = desc.power_io is not None and self._supports(desc.power_io, "on")
        if power_on:
            await self._async_send(desc.power_io, "on")
        await self._async_send(desc.hvac_io, desc.hvac_command, send_val)
        if power_on:
            self._set_power_type(CMD_TYPE_ON)
        self._io_data.setdefault(desc.hvac_io, {})["val"] = send_val
        self._recompute_state()
        self.async_write_ha_state()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        desc = self.entity_description
        if (
            fan_mode not in self._active_reverse_fan_mode_map
            or desc.fan_io is None
            or desc.fan_command is None
        ):
            raise self._not_supported("set_fan_mode")
        send_val = _with_bits(
            _int_val(self._io_data.get(desc.fan_io)) or 0,
            desc.fan_bit_shift,
            desc.fan_bit_mask,
            self._active_reverse_fan_mode_map[fan_mode],
        )
        await self._async_send(desc.fan_io, desc.fan_command, send_val)
        self._io_data.setdefault(desc.fan_io, {})["val"] = send_val
        self._recompute_state()
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        desc = self.entity_description
        if (
            desc.target_temp_io is None
            or desc.min_temp is None
            or desc.max_temp is None
        ):
            raise self._not_supported("set_temperature")
        clamped = max(desc.min_temp, min(desc.max_temp, float(temp)))
        send_val = round(clamped * 10)
        await self._async_send(desc.target_temp_io, "set_temperature", send_val)
        target = self._io_data.setdefault(desc.target_temp_io, {})
        target["val"] = send_val
        target["v"] = clamped
        self._recompute_state()
        self.async_write_ha_state()
