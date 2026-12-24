"""LifeSmart 温控平台（空调、风机盘管、地暖、新风、温控面板）。

- 每台有 climate 平台的设备对应一个设备级实体，配置取自 hub 已解析的设备配置，
  模式、风速、温度的 IO 与取值映射来自设备的 climate_config，不按设备类型分支。
- 开关机看电源 IO 的 type 最低位；开机时按模式 IO 的 val（可带位偏移与掩码）解析
  模式，数据里没有对应 IO 时状态为未知，实体保持可用。没有模式 IO 的设备声明
  power_mode，开机即为该模式。
- 设备自己的工作模式（手动、节能、定时等）放进 preset_mode。
- 规格书里没有定义的能力不暴露：没有 climate_config 的设备只有开关机，没有下发
  命令的风速、温度也不会出现在界面上。
- 声明了 cfg_mode_gating 的设备，可选模式与风速随配置 IO（如 P6）的位段变化；可选表
  只限制能选什么、能下发什么，设备上报的模式码与风速只要规格书有定义就照常显示。
- 风速只在特定预设下生效的设备（新风的手动模式），其他预设下设风速照常下发、记一次
  警告且不更新状态，自动化与场景恢复不中断。
- 命令成功之后才更新状态，开机与模式两条命令各自生效；模式与风速写入时保留同一 IO
  上其余位，规格书要求「type 保持当前值」的命令用设备当前上报的 type，未知时不下发。

作者: @MapleEve
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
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
from homeassistant.components.climate.const import ATTR_HVAC_MODE, FAN_OFF
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_TENTHS, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.config.device_specs import (
    LIFESMART_CP_AIR_HVAC_MODE_MAP as RAW_LIFESMART_CP_AIR_HVAC_MODE_MAP,
)
from .core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    DEVICE_DATA_KEY,
    DOMAIN,
    IO_TYPE_FLOAT_MASK,
    IO_TYPE_FLOAT_VALUE,
    IO_TYPE_PRECISION_BASE,
    IO_TYPE_PRECISION_MASK,
)
from .core.data.conversion import (
    get_io_friendly_val_spec,
    is_invalid_io_type,
    normalize_io_type,
)
from .core.hub import LifeSmartConfigEntry
from .core.log_redaction import get_logger
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
    build_command,
    io_int,
    read_bits,
)

PARALLEL_UPDATES = 0

_LOGGER = get_logger(__name__)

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
# 自定义预设名（手动、定时、地暖等）的翻译键：entity.climate.thermostat
_TRANSLATION_KEY = "thermostat"
# 规格书 v2.32 第 73/75 页：风速 val 的区间（0 为停止，101 为自动，100 未定义）
_FAN_RANGE_MEDIUM_MIN = 30
_FAN_RANGE_HIGH_MIN = 65
_FAN_RANGE_HIGH_END = 100
_FAN_VAL_AUTO = 101
# 规格书 v2.32 附录 3.5.1：16 位定点值的符号换算
_INT16_MAX = 0x7FFF
_INT16_RANGE = 0x10000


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
    translation_key: str | None = _TRANSLATION_KEY
    power_io: str | None = None
    power_mode: HVACMode | None = None
    hvac_io: str | None = None
    hvac_command: str | None = None
    hvac_bit_shift: int = 0
    hvac_bit_mask: int = 0
    hvac_mode_map: Mapping[int, HVACMode] = field(default_factory=dict)
    reverse_hvac_mode_map: Mapping[HVACMode, int] = field(default_factory=dict)
    hvac_modes: tuple[HVACMode, ...] = (HVACMode.OFF,)
    fan_io: str | None = None
    fan_command: str | None = None
    fan_bit_shift: int = 0
    fan_bit_mask: int = 0
    fan_mode_map: Mapping[int, str] = field(default_factory=dict)
    reverse_fan_mode_map: Mapping[str, int] = field(default_factory=dict)
    fan_modes: tuple[str, ...] = ()
    fan_uses_ranges: bool = False
    fan_requires_preset: str | None = None
    preset_io: str | None = None
    preset_command: str | None = None
    preset_bit_shift: int = 0
    preset_bit_mask: int = 0
    preset_mode_map: Mapping[int, str] = field(default_factory=dict)
    cfg_io: str | None = None
    cfg_bit_shift: int = 0
    cfg_bit_mask: int = 0
    cfg_hvac_modes: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    cfg_fan_modes: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    cfg_power_modes: Mapping[int, HVACMode] = field(default_factory=dict)
    target_temp_io: str | None = None
    current_temp_io: str | None = None
    min_temp: float | None = None
    max_temp: float | None = None
    temp_step: float = PRECISION_TENTHS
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
            cmd_name: build_command(io_key, cmd_name, cmd_meta)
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


def _temperature_step(temp_cfg: Mapping[str, Any]) -> float:
    """目标温度的步长（规格书的「精度」），未声明时为 0.1；须是 0.1 的整数倍。"""
    step = temp_cfg.get("precision", PRECISION_TENTHS)
    if (
        isinstance(step, bool)
        or not isinstance(step, (int, float))
        or round(step * 10) < 1
        or abs(step * 10 - round(step * 10)) > 1e-9
    ):
        raise ValueError("climate_config.temperature.precision must be n * 0.1")
    return float(step)


def _mode_command(io: LifeSmartIO | None) -> str | None:
    """模式 IO 的写入命令名；没有时为 None。"""
    if io is None:
        return None
    return next(
        (name for name in ("set_mode", "set_config") if name in io.commands), None
    )


def _preset_fields(
    preset_cfg: Mapping[str, Any], ios: Mapping[str, LifeSmartIO]
) -> dict[str, Any]:
    """校验 climate_config.preset_modes，返回对应的描述字段。"""
    preset_io = preset_cfg.get("io_field")
    preset_map: dict[int, str] = {}
    for raw_key, name in preset_cfg["modes"].items():
        # 配置来自设备规格数据，这里是外部数据边界
        if not isinstance(name, str) or not name:
            raise ValueError(f"Invalid LifeSmart preset mode {name!r}")
        preset_map[_raw_code(raw_key)] = name
    return {
        "preset_io": preset_io,
        "preset_command": _mode_command(ios.get(preset_io)),
        "preset_bit_shift": int(preset_cfg.get("bit_shift", 0)),
        "preset_bit_mask": int(preset_cfg.get("bit_mask", 0)),
        "preset_mode_map": preset_map,
    }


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
    power_by_cfg: dict[int, HVACMode] = {}
    for cfg_code, entry in modes.items():
        if not _is_int(cfg_code) or not isinstance(entry, Mapping):
            raise ValueError(f"Invalid cfg_mode_gating mode {cfg_code!r}")
        hvac_by_cfg[cfg_code] = _code_tuple(
            entry.get("hvac_modes"), hvac_map, "hvac_modes"
        )
        fan_by_cfg[cfg_code] = _code_tuple(entry.get("fan_modes"), fan_map, "fan_modes")
        if "power_mode" in entry:
            if hvac_by_cfg[cfg_code]:
                raise ValueError(
                    f"cfg_mode_gating mode {cfg_code} has both power_mode and "
                    "hvac_modes"
                )
            power_by_cfg[cfg_code] = _ha_hvac_mode(entry["power_mode"])
    return {
        "cfg_io": cfg_io,
        "cfg_bit_shift": bit_shift,
        "cfg_bit_mask": bit_mask,
        "cfg_hvac_modes": hvac_by_cfg,
        "cfg_fan_modes": fan_by_cfg,
        "cfg_power_modes": power_by_cfg,
    }


def build_climate_description(
    platform_ios: Mapping[str, Mapping[str, Any]],
    sensor_ios: Mapping[str, Mapping[str, Any]] | None = None,
    climate_config: Mapping[str, Any] | None = None,
) -> LifeSmartClimateEntityDescription:
    """由设备的 climate IO 与 climate_config 构造实体描述；配置不合法时抛 ValueError。

    温度、风速 IO 若不在 climate 平台，则从 sensor 平台 IO 里补入描述。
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
        fields.update(
            hvac_io=hvac_io,
            hvac_command=_mode_command(ios.get(hvac_io)),
            hvac_bit_shift=int(hvac_cfg.get("bit_shift", 0)),
            hvac_bit_mask=int(hvac_cfg.get("bit_mask", 0)),
            hvac_mode_map=mode_map,
            reverse_hvac_mode_map=reverse_modes,
            hvac_modes=tuple(hvac_modes),
        )

    power_mode = climate_config.get("power_mode") if climate_config else None
    if power_mode is not None:
        if hvac_cfg is not None:
            raise ValueError("climate_config has both power_mode and hvac_modes")
        mode = _ha_hvac_mode(power_mode)
        fields.update(power_mode=mode, hvac_modes=(HVACMode.OFF, mode))

    preset_cfg = _section(climate_config, "preset_modes") if climate_config else None
    if preset_cfg is not None:
        fields.update(_preset_fields(preset_cfg, ios))
        if fields["preset_command"] is not None and len(fields["preset_mode_map"]) > 1:
            features |= ClimateEntityFeature.PRESET_MODE

    fan_cfg = _section(climate_config, "fan_modes") if climate_config else None
    if fan_cfg is not None:
        fan_io = fan_cfg.get("io_field")
        include(fan_io)
        requires_preset = fan_cfg.get("requires_preset")
        if (
            requires_preset is not None
            and requires_preset not in fields.get("preset_mode_map", {}).values()
        ):
            raise ValueError(f"Unknown LifeSmart preset mode {requires_preset!r}")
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
            fan_requires_preset=requires_preset,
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
        target_io = temp_cfg.get("target_io")
        current_io = temp_cfg.get("current_io")
        # 只有当前温度的设备（如新风）没有目标温度，不需要范围
        min_temp, max_temp = (
            (None, None)
            if target_io is None and "range" not in temp_cfg
            else _temperature_range(temp_cfg)
        )
        include(target_io)
        include(current_io)
        fields.update(
            target_temp_io=target_io,
            current_temp_io=current_io,
            min_temp=min_temp,
            max_temp=max_temp,
            temp_step=_temperature_step(temp_cfg),
        )
        if target_io in ios and "set_temperature" in ios[target_io].commands:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE

    return LifeSmartClimateEntityDescription(
        ios=MappingProxyType(ios), supported_features=features, **fields
    )


def _to_float(value: Any) -> float | None:
    """数值转 float；bool 与无法转换的值为 None。"""
    # 值来自设备推送，这里是外部数据边界
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalized_io(io: Mapping[str, Any]) -> dict[str, Any]:
    """复制 IO 数据；可解析的字符串 type 归一为整数。"""
    normalized = dict(io)
    io_type = normalize_io_type(normalized.get("type"))
    if io_type is not None:
        normalized["type"] = io_type
    return normalized


def _is_invalid_io(raw: Mapping[str, Any] | None) -> bool:
    """IO 的 type 是否为无效数据（规格书第 86 页）。"""
    io_type = io_int(raw, "type")
    return io_type is not None and is_invalid_io_type(io_type)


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
        # type 由本地推定（设备没有上报过）的 IO：只用于显示，不能拿去下发配置
        self._assumed_types: set[str] = set()
        # 当前生效的模式、预设与风速表；父类构造时会经 _recompute_state 按 CFG 重算
        self._active_power_mode = description.power_mode
        self._active_hvac_codes: tuple[int, ...] = ()
        self._active_reverse_hvac_mode_map: Mapping[HVACMode, int] = {}
        self._active_presets: Mapping[int, str] = {}
        self._active_reverse_fan_mode_map: Mapping[str, int] = {}
        # 「风速设置不被设备采用」的警告每个实体只记一次
        self._fan_ignored_warned = False
        # 风速依赖预设的型号：预设与风速命令按调用顺序串行
        self._preset_fan_lock = asyncio.Lock()
        super().__init__(entry, device, model, description)
        self._attr_target_temperature_step = description.temp_step
        if description.min_temp is not None:
            self._attr_min_temp = description.min_temp
        if description.max_temp is not None:
            self._attr_max_temp = description.max_temp

    def _update_from_device(self, device: dict[str, Any]) -> None:
        data = device.get(DEVICE_DATA_KEY, {})
        self._assumed_types.clear()
        self._io_data = {
            io_key: _normalized_io(data[io_key])
            for io_key in self.entity_description.ios
            if io_key in data
        }
        self._recompute_state()

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._assumed_types.discard(io_key)
        self._io_data[io_key] = _normalized_io(io)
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
        raw_type = normalize_io_type(raw.get("type"))
        if raw_type is not None and is_invalid_io_type(raw_type):
            return None
        if (
            raw_type is not None
            and _is_int(raw_val)
            and (
                raw_type & IO_TYPE_FLOAT_MASK == IO_TYPE_FLOAT_VALUE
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
        # 没有停止档的型号，val<30 都是低档（规格书第 54、58 页）
        if raw_val == 0 and FAN_OFF in desc.fan_modes:
            return FAN_OFF
        if raw_val < _FAN_RANGE_MEDIUM_MIN:
            return FAN_LOW
        if raw_val < _FAN_RANGE_HIGH_MIN:
            return FAN_MEDIUM
        if raw_val < _FAN_RANGE_HIGH_END:
            return FAN_HIGH
        if FAN_AUTO in desc.fan_modes:
            return FAN_AUTO if raw_val == _FAN_VAL_AUTO else None
        return FAN_HIGH

    def _usable_io(self, io_key: str | None) -> dict[str, Any] | None:
        """该 IO 的当前数据；无效数据的 val 与开关位都没有意义，按没有数据处理。"""
        raw = self._io_data.get(io_key)
        return None if _is_invalid_io(raw) else raw

    def _apply_cfg_gating(self) -> None:
        """按 CFG IO 的位段限定可选模式、预设与风速；无法判定时放开描述里的全部表。"""
        desc = self.entity_description
        raw_cfg = io_int(self._usable_io(desc.cfg_io), "val") if desc.cfg_io else None
        cfg = (
            None
            if raw_cfg is None
            else read_bits(raw_cfg, desc.cfg_bit_shift, desc.cfg_bit_mask)
        )
        if cfg is None or cfg not in desc.cfg_hvac_modes:
            hvac_codes = tuple(desc.hvac_mode_map)
            fan_codes = tuple(desc.fan_mode_map)
            power_mode = desc.power_mode
        else:
            hvac_codes = desc.cfg_hvac_modes[cfg]
            fan_codes = desc.cfg_fan_modes[cfg]
            power_mode = desc.cfg_power_modes.get(cfg)

        reverse_modes: dict[HVACMode, int] = {}
        for code in hvac_codes:
            reverse_modes.setdefault(desc.hvac_mode_map[code], code)
        self._active_hvac_codes = hvac_codes
        self._active_reverse_hvac_mode_map = reverse_modes
        self._active_power_mode = power_mode
        self._attr_hvac_modes = [HVACMode.OFF, *reverse_modes]
        if power_mode is not None:
            self._attr_hvac_modes.append(power_mode)

        # 预设与模式写在同一 IO 时，只保留当前可选的模式码
        self._active_presets = {
            code: name
            for code, name in desc.preset_mode_map.items()
            if desc.preset_io != desc.hvac_io or code in hvac_codes
        }

        reverse_fans: dict[str, int] = {}
        for code in fan_codes:
            reverse_fans.setdefault(desc.fan_mode_map[code], code)
        self._active_reverse_fan_mode_map = reverse_fans
        self._attr_fan_modes = list(reverse_fans) if desc.fan_modes else None

        features = desc.supported_features
        if not reverse_fans:
            features &= ~ClimateEntityFeature.FAN_MODE
        if len(self._active_presets) < 2:
            features &= ~ClimateEntityFeature.PRESET_MODE
        self._attr_preset_modes = (
            list(self._active_presets.values())
            if features & ClimateEntityFeature.PRESET_MODE
            else None
        )
        self._attr_supported_features = features

    def _current_code(self, io_key: str | None, shift: int, mask: int) -> int | None:
        """IO 当前 val 的位段；IO 或 val 未知时为 None。"""
        raw_val = io_int(self._usable_io(io_key), "val")
        return None if raw_val is None else read_bits(raw_val, shift, mask)

    def _read_hvac_mode(self) -> HVACMode | None:
        desc = self.entity_description
        raw_type = io_int(self._usable_io(desc.power_io), "type")
        if raw_type is None:
            return None
        if not raw_type & 1:
            return HVACMode.OFF
        if self._active_power_mode is not None:
            return self._active_power_mode
        code = self._current_code(desc.hvac_io, desc.hvac_bit_shift, desc.hvac_bit_mask)
        # 改了 P6 之后设备可能仍报原来的模式码，不能因为它当前不可选就显示未知
        return None if code is None else desc.hvac_mode_map.get(code)

    def _read_preset_mode(self) -> str | None:
        desc = self.entity_description
        if self._attr_preset_modes is None:
            return None
        return self._active_presets.get(
            self._current_code(
                desc.preset_io, desc.preset_bit_shift, desc.preset_bit_mask
            )
        )

    def _read_fan_mode(self) -> str | None:
        desc = self.entity_description
        code = self._current_code(desc.fan_io, desc.fan_bit_shift, desc.fan_bit_mask)
        if code is None:
            return None
        # 按完整风速表解析：改了 P6 之后设备可能仍在用当前不可选的档位
        return self._decode_fan_mode(code)

    def _recompute_state(self) -> None:
        desc = self.entity_description
        self._apply_cfg_gating()
        self._attr_hvac_mode = self._read_hvac_mode()
        self._attr_preset_mode = self._read_preset_mode()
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

    def _reported_io(self, io_key: str) -> dict[str, Any]:
        """该 IO 的当前数据；本地推定的 type 不算设备上报值，去掉后返回。"""
        raw = dict(self._usable_io(io_key) or {})
        if io_key in self._assumed_types:
            raw.pop("type", None)
        return raw

    def _set_power(self, is_on: bool) -> None:
        """开关机命令成功后更新电源 IO：只改 type 最低位，val 不动。"""
        power_io = self.entity_description.power_io
        power = self._io_data.setdefault(power_io, {})
        if _is_invalid_io(power):
            # 无效数据带来的 val 一并丢弃，避免被当成当前模式
            del power["type"]
            power.pop("val", None)
        reported = io_int(power, "type")
        if reported is None:
            self._assumed_types.add(power_io)
            power["type"] = CMD_TYPE_ON if is_on else CMD_TYPE_OFF
        else:
            power["type"] = (reported & ~1) | int(is_on)

    def _commit(self, *io_keys: str) -> None:
        """按更新后的 IO 数据刷新状态，并通知同一 IO 的其他实体。"""
        self._recompute_state()
        self.async_write_ha_state()
        for io_key in io_keys:
            if io_key not in self._assumed_types:
                self._publish_io(io_key, self._io_data[io_key])

    async def _async_send_power(self, name: str, is_on: bool) -> None:
        power_io = self.entity_description.power_io
        if power_io is None:
            raise self._not_supported(name)
        async with self._io_lock(power_io):
            await self._async_send(power_io, name)
            self._set_power(is_on)
            self._commit(power_io)

    async def async_turn_on(self) -> None:
        await self._async_send_power("on", True)

    async def async_turn_off(self) -> None:
        await self._async_send_power("off", False)

    def _preset_fan_guard(self) -> AbstractAsyncContextManager[Any]:
        """风速只在特定预设下生效时返回串行锁，其他型号不加锁。

        只在最外层获取（之后才取 IO 锁），不会形成锁环。
        """
        if self.entity_description.fan_requires_preset is None:
            return nullcontext()
        return self._preset_fan_lock

    def _record_write(self, io_key: str, val: int, cmd_type: int | None) -> None:
        """命令成功后记录下发的 val。

        原 type 是无效数据且本次用备用类型下发时，记下实际下发的 type。
        """
        target = self._io_data.setdefault(io_key, {})
        if cmd_type is not None and _is_invalid_io(target):
            target["type"] = cmd_type
        target["val"] = val
        target.pop("v", None)

    async def _async_write_code(
        self,
        io_key: str,
        command: str,
        bits: tuple[int, int],
        code: int,
        *,
        power_on: bool = False,
        applies: Callable[[], bool] | None = None,
    ) -> bool:
        """把 code 写入 IO 的位段（掩码为 0 时写整个 val），power_on 时先开机。

        type 与 val 的检查都在第一条命令之前，未知时一条都不发。电源与配置在同一
        IO 且已经开机时只发配置；关机时开机命令使 type 最低位变为 1，配置随之用
        新的 type。每条命令成功后只更新它自己改变的内容，调用结束时（含后一条失败）
        一次写出状态，中途不把原来的模式当成新状态发布。applies 在命令发出后才判定，
        返回 False 时只下发，不把 code 记入本地状态（设备不会采用该值）。返回值为该
        判定结果。
        """
        desc = self.entity_description
        power_io = desc.power_io
        if power_io is None or not self._supports(power_io, "on"):
            power_on = False
        async with self._io_lock(io_key, *([power_io] if power_on else [])):
            raw = self._reported_io(io_key)
            cmd_type = self._runtime_type(io_key, command, raw)
            val = self._merged_val(io_key, raw, *bits, code)
            if power_on and io_key == power_io and (io_int(raw, "type") or 0) & 1:
                power_on = False
            changed: list[str] = []
            try:
                if power_on:
                    await self._async_send(power_io, "on")
                    # 设备此时已经开机，后面的配置命令失败也要显示为开机
                    self._set_power(True)
                    changed.append(power_io)
                    if io_key == power_io and cmd_type is not None:
                        # 开机改变了同一 IO 的 type，配置须带上新的最低位
                        cmd_type |= 1
                await self._async_send(io_key, command, val, cmd_type=cmd_type)
                if applies is not None and not applies():
                    return False
                self._record_write(io_key, val, cmd_type)
                if io_key not in changed:
                    changed.append(io_key)
                return True
            finally:
                if changed:
                    self._commit(*changed)

    def _hvac_code(self, hvac_mode: HVACMode) -> int:
        """hvac_mode 对应的模式码；当前码已属于该模式时保持当前码。"""
        desc = self.entity_description
        current = self._current_code(
            desc.hvac_io, desc.hvac_bit_shift, desc.hvac_bit_mask
        )
        if (
            current in self._active_hvac_codes
            and desc.hvac_mode_map[current] == hvac_mode
        ):
            return current
        return self._active_reverse_hvac_mode_map[hvac_mode]

    def _check_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """hvac_mode 当前不可选，或下发所需的 type、val 未知时抛 ServiceValidationError。"""
        desc = self.entity_description
        if hvac_mode in (HVACMode.OFF, self._active_power_mode):
            name = "off" if hvac_mode == HVACMode.OFF else "on"
            if desc.power_io is None or not self._supports(desc.power_io, name):
                raise self._not_supported(name)
            return
        if (
            hvac_mode not in self._active_reverse_hvac_mode_map
            or desc.hvac_io is None
            or desc.hvac_command is None
        ):
            raise self._not_supported("set_hvac_mode")
        raw = self._reported_io(desc.hvac_io)
        self._runtime_type(desc.hvac_io, desc.hvac_command, raw)
        self._merged_val(desc.hvac_io, raw, desc.hvac_bit_shift, desc.hvac_bit_mask, 0)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        desc = self.entity_description
        self._check_hvac_mode(hvac_mode)
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        elif hvac_mode == self._active_power_mode:
            await self.async_turn_on()
        else:
            await self._async_write_code(
                desc.hvac_io,
                desc.hvac_command,
                (desc.hvac_bit_shift, desc.hvac_bit_mask),
                self._hvac_code(hvac_mode),
                power_on=True,
            )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """只改工作模式，不改变开关机。"""
        desc = self.entity_description
        code = next(
            (key for key, name in self._active_presets.items() if name == preset_mode),
            None,
        )
        if code is None or desc.preset_io is None or desc.preset_command is None:
            raise self._not_supported("set_preset_mode")
        async with self._preset_fan_guard():
            await self._async_write_code(
                desc.preset_io,
                desc.preset_command,
                (desc.preset_bit_shift, desc.preset_bit_mask),
                code,
            )

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        desc = self.entity_description
        if (
            fan_mode not in self._active_reverse_fan_mode_map
            or desc.fan_io is None
            or desc.fan_command is None
        ):
            raise self._not_supported("set_fan_mode")
        # 规格书第 55 页：非手动模式下设备不采用风速，命令照发但不更新状态。命令
        # 发出后再判定，同时下发的切到手动模式的命令此时已经生效
        code = self._active_reverse_fan_mode_map[fan_mode]
        async with self._preset_fan_guard():
            applied = await self._async_write_code(
                desc.fan_io,
                desc.fan_command,
                (desc.fan_bit_shift, desc.fan_bit_mask),
                code,
                applies=lambda: (
                    desc.fan_requires_preset is None
                    or self._attr_preset_mode == desc.fan_requires_preset
                ),
            )
        if not applied and not self._fan_ignored_warned:
            self._fan_ignored_warned = True
            _LOGGER.warning(
                "%s 的风速只在 %s 模式下生效，当前模式为 %s：命令已下发，设备不会采用",
                self.entity_id,
                desc.fan_requires_preset,
                self._attr_preset_mode,
            )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """设目标温度；同时带 hvac_mode 时先确认两者都能下发，再设模式、设温度。"""
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        desc = self.entity_description
        io_key = desc.target_temp_io
        if (
            io_key not in desc.ios
            or not self._supports(io_key, "set_temperature")
            or desc.min_temp is None
            or desc.max_temp is None
        ):
            raise self._not_supported("set_temperature")
        self._runtime_type(io_key, "set_temperature", self._reported_io(io_key))
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None:
            self._check_hvac_mode(hvac_mode)
            await self.async_set_hvac_mode(hvac_mode)

        clamped = max(desc.min_temp, min(desc.max_temp, float(temp)))
        step = round(desc.temp_step * 10)
        send_val = round(clamped * 10 / step) * step
        async with self._io_lock(io_key):
            cmd_type = self._runtime_type(
                io_key, "set_temperature", self._reported_io(io_key)
            )
            await self._async_send(
                io_key, "set_temperature", send_val, cmd_type=cmd_type
            )
            self._record_write(io_key, send_val, cmd_type)
            self._io_data[io_key]["v"] = send_val / 10
            self._commit(io_key)
