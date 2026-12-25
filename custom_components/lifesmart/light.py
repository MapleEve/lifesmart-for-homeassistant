"""LifeSmart 灯光平台。

- 描述（LifeSmartLightEntityDescription）由 hub 已解析的设备 light IO 配置构造；
  一盏灯可由多个 IO 组成（色温灯 P1+P2、量子灯 P1+P2、RGBW 灯 RGBW+DYN），
  这四类与 SL_SW_DM1 是整机灯，描述的 key 为空串，实体名取设备名，unique_id
  不含 IO 后缀。
- 开关状态一律取主 IO 的 type 奇偶（规格书 2.2.1、2.4、2.5）；主 IO 没有数据时
  状态为 unknown 而实体保持可用，推送到任一组成 IO 都会刷新状态。
- 命令成功之后才更新本地状态；命令失败时抛出，状态不变。
- 颜色值 4 字节（规格书 p28~p34）：bit0~7 Blue、bit8~15 Green、bit16~23 Red、
  bit24~31 White；RGB 灯 White 大于等于阈值为动态模式，动态值见附录 3.2、3.3。
- 动态效果没有颜色：此时不给颜色，色彩模式报 BRIGHTNESS。HA 只在效果有名称时允许
  这样报；若仍报 RGB、RGBW 却没有颜色，HA 恢复场景时会直接放弃这盏灯。

作者: @MapleEve
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ColorMode,
    LightEntity,
    LightEntityDescription,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.config.effect_mappings import (
    ALL_EFFECT_LIST,
    ALL_EFFECT_MAP,
    DYN_EFFECT_LIST,
    DYN_EFFECT_MAP,
)
from .core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_ON,
    DEVICE_DATA_KEY,
    DEVICE_NAME_KEY,
    DOMAIN,
)
from .core.data.conversion import is_invalid_io_type, normalize_io_type
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_light_subdevices
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0

# 色温范围：2700K 最暖，6500K 最冷
DEFAULT_MIN_KELVIN = 2700
DEFAULT_MAX_KELVIN = 6500

_DEVICE_LEVEL_TYPES = frozenset(
    {"dimmer_light", "quantum_light", "dual_rgbw_light", "spot_rgbw_light"}
)
# main 的 SL_SW_DM1 灯是整机灯，unique_id 不带 IO 后缀；沿用以保住老实体
_DEVICE_LEVEL_MODELS = frozenset({"SL_SW_DM1"})
_BRIGHTNESS_SET = ("set_brightness_on", "set_brightness", "set_value")
_COLOR_SET = ("set_color_on", "set_scene", "set_effect_on")
_EFFECT_SET = ("set_effect_on", "set_color_on")
_EFFECT_OFF = ("set_effect_off", "set_color_off")
# 量子灯附录 3.2、3.3 没列出的动态值用这种名称表示，名称里带原值，可原样发回
_CUSTOM_EFFECT_PATTERN = re.compile(r"自定义动态 0x([0-9A-Fa-f]{8})")


@dataclass(frozen=True, kw_only=True)
class LifeSmartLightEntityDescription(
    LightEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart light 描述；ios 含构成这盏灯的全部 IO。

    key 为空串表示整机灯（色温灯、量子灯、RGBW 灯、SL_SW_DM1），否则为 IO 键。
    """

    data_type: str
    is_device_level: bool
    primary_io: str
    secondary_io: str | None = None
    has_color: bool = False
    has_brightness: bool = False
    has_color_temp: bool = False
    value_range: tuple[int, int] | None = None
    white_scale: int = 255
    dyn_white_threshold: int = 1
    brightness_max: int = 255


def _build_io(io_key: str, io_config: Mapping[str, Any]) -> LifeSmartIO:
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in light IO config for {io_key}")
    return LifeSmartIO(
        key=io_key,
        processor_type=processor_type,
        conversion=io_config.get("conversion"),
        commands={
            name: LifeSmartCommand(
                idx=meta.get("idx", io_key),
                cmd_type=resolve_command_type(meta["type"]),
                val=meta.get("val"),
            )
            for name, meta in io_config.get("commands", {}).items()
        },
    )


def _indicator_range(sub_key: str, io_config: Mapping[str, Any]) -> tuple[int, int]:
    """指示灯亮度模式必须显式声明整数区间 [low, high]。"""
    value_range = io_config.get("range")
    # 规格配置边界：range 在配置里是 [low, high] 列表
    if (
        isinstance(value_range, (list, tuple))
        and len(value_range) == 2
        and all(type(bound) is int for bound in value_range)
        and value_range[0] < value_range[1]
    ):
        return value_range[0], value_range[1]
    raise ValueError(
        f"Missing explicit indicator brightness range for light IO {sub_key}: "
        f"{value_range!r}"
    )


def build_light_description(
    sub_key: str,
    platform_ios: Mapping[str, Mapping[str, Any]],
    *,
    devtype: str = "",
) -> LifeSmartLightEntityDescription:
    """由设备全部 light IO 配置构造实体描述；配置不合法时抛 ValueError。

    devtype 是规格码（DeviceConfig.device_type），不是实体标识用的设备型号。
    """
    if not platform_ios:
        raise ValueError("Missing light IO configs")
    if sub_key not in platform_ios:
        raise ValueError(f"Light IO {sub_key} is not in the light IO configs")

    data_type = str(platform_ios[sub_key].get("data_type") or "")
    primary_io = sub_key
    secondary_io: str | None = None
    if data_type in ("dimmer_light", "quantum_light"):
        primary_io = "P1"
        secondary_io = "P2" if "P2" in platform_ios else None
    elif data_type in ("dual_rgbw_light", "spot_rgbw_light"):
        secondary_io = "DYN" if "DYN" in platform_ios else None
    elif declared_secondary := platform_ios[sub_key].get("secondary_io"):
        secondary_io = (
            declared_secondary if declared_secondary in platform_ios else None
        )
    if primary_io not in platform_ios:
        raise ValueError(f"Light IO {primary_io} is not in the light IO configs")

    io_keys = [primary_io] if secondary_io is None else [primary_io, secondary_io]
    ios = {io_key: _build_io(io_key, platform_ios[io_key]) for io_key in io_keys}
    primary_config = platform_ios[primary_io]
    has_color = bool(primary_config.get("has_color"))
    is_device_level = (
        data_type in _DEVICE_LEVEL_TYPES or devtype in _DEVICE_LEVEL_MODELS
    )
    value_range = None
    if data_type == "indicator_light" and not has_color:
        value_range = _indicator_range(sub_key, primary_config)

    return LifeSmartLightEntityDescription(
        key="" if is_device_level else sub_key,
        ios=MappingProxyType(ios),
        data_type=data_type,
        is_device_level=is_device_level,
        primary_io=primary_io,
        secondary_io=secondary_io,
        has_color=has_color,
        has_brightness=bool(primary_config.get("has_brightness")),
        has_color_temp=bool(primary_config.get("has_color_temp")),
        value_range=value_range,
        white_scale=100 if devtype == "SL_LI_UG1" else 255,
        dyn_white_threshold=128 if devtype in ("SL_SC_RGB", "SL_LI_UG1") else 1,
        brightness_max=100 if devtype == "OD_WE_QUAN" else 255,
    )


def _decode_color(value: Any) -> tuple[int, int, int, int] | None:
    """4 字节颜色值 → (red, green, blue, white)；不是 32 位整数时为 None。"""
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        return None
    return (value >> 16) & 255, (value >> 8) & 255, value & 255, value >> 24


def _encode_color(*channels: int) -> int:
    """(red, green, blue) 或 (red, green, blue, white) → 4 字节颜色值。"""
    red, green, blue, *rest = channels
    white = rest[0] if rest else 0
    return (white << 24) | (red << 16) | (green << 8) | blue


def _normalize(channels: tuple[int, ...]) -> tuple[int, ...] | None:
    """各通道归一到最大通道为 255；全黑时为 None。"""
    peak = max(channels)
    if peak <= 0:
        return None
    return tuple(round(channel * 255 / peak) for channel in channels)


def _scale(channels: tuple[int, ...], brightness: int) -> tuple[int, ...]:
    return tuple(round(channel * brightness / 255) for channel in channels)


def _to_device_range(value: int, high: int) -> int:
    """HA 的 0~255 换算到设备的 0~high；非零值至少为 1，不会被舍成熄灭。"""
    if value <= 0:
        return 0
    return max(1, min(round(value * high / 255), high))


def _effect_name(effect_map: Mapping[str, int], value: Any) -> str | None:
    return next((name for name, val in effect_map.items() if val == value), None)


def _byte(value: Any) -> int | None:
    """0~255 的整数，其余为未知。"""
    return value if type(value) is int and 0 <= value <= 255 else None


def _kelvin_to_u16(kelvin: int) -> int:
    """将 HA 色温 [2700, 6500]K 换算为 ZigBee WW 16 位色温值 [0, 65535]。"""
    clamped = max(DEFAULT_MIN_KELVIN, min(kelvin, DEFAULT_MAX_KELVIN))
    span = DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN
    return round((clamped - DEFAULT_MIN_KELVIN) * 0xFFFF / span)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台已解析设备的每个 light 子设备创建实体。"""
    lights: list[LifeSmartBaseLight] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        platform_ios = config.platforms.get("light", {})
        for sub_key in get_light_subdevices(device):
            description = build_light_description(
                sub_key, platform_ios, devtype=config.device_type
            )
            light_class = _LIGHT_CLASS_MAP.get(description.data_type, LifeSmartLight)
            lights.append(light_class(config_entry, device, config.model, description))
    async_add_entities(lights)


class LifeSmartBaseLight(LifeSmartDeviceEntity, LightEntity):
    """LifeSmart 灯基类：IO 数据、开关状态与命令下发。"""

    entity_description: LifeSmartLightEntityDescription
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartLightEntityDescription,
    ) -> None:
        self._io_data: dict[str, dict[str, Any]] = {}
        super().__init__(entry, device, model, description)
        if description.is_device_level:
            self._attr_name = None
        else:
            self._attr_name = self._entity_name(device)

    def _entity_name(self, device: dict[str, Any]) -> str:
        """IO 有自己的名称就用它，否则用 IO 键的大写。"""
        key = self.entity_description.key
        io = device.get(DEVICE_DATA_KEY, {}).get(key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        return sub_name if sub_name and sub_name != key else key.upper()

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

    def _recompute_state(self) -> None:
        self._attr_is_on = self._read_power()

    def _val(self, io_key: str | None) -> Any:
        io = self._io_data.get(io_key) if io_key else None
        return None if io is None else io.get("val")

    def _read_power(self) -> bool | None:
        """主 IO 的 type 奇偶；没有主 IO 数据、type 无法解析或是无效数据时为未知。"""
        io_type = self._valid_type(self.entity_description.primary_io)
        return None if io_type is None else bool(io_type & 1)

    def _valid_type(self, io_key: str | None) -> int | None:
        """IO 归一后的 type；缺失、无法解析或无效数据（规格书第 86 页）时为 None。"""
        io = self._io_data.get(io_key) if io_key else None
        io_type = None if io is None else normalize_io_type(io.get("type"))
        if io_type is None or is_invalid_io_type(io_type):
            return None
        return io_type

    def _power_bit(self) -> bool:
        """下发命令时判断灯是否已开：只看主 IO 的 type 最低位，无效数据也照此判断。"""
        io = self._io_data.get(self.entity_description.primary_io)
        io_type = None if io is None else normalize_io_type(io.get("type"))
        return io_type is not None and bool(io_type & 1)

    def _not_supported(self, command: str) -> ServiceValidationError:
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="command_not_supported",
            translation_placeholders={
                "entity_id": self.entity_id or self._attr_unique_id or "",
                "command": command,
            },
        )

    def _first_command(self, io_key: str, names: tuple[str, ...]) -> str | None:
        commands = self.entity_description.ios[io_key].commands
        return next((name for name in names if name in commands), None)

    def _pick(self, io_key: str, names: tuple[str, ...]) -> str:
        """第一个该 IO 声明过的命令名；都没有时取首个名字（发送时报不支持）。"""
        return self._first_command(io_key, names) or names[0]

    async def _async_send_first(
        self, io_key: str, names: tuple[str, ...], value: int | None = None
    ) -> str:
        """下发第一个受支持的命令，返回所用命令名。"""
        name = self._pick(io_key, names)
        await self._async_send(io_key, name, value)
        return name

    async def _async_send_multi(
        self, items: list[tuple[str, str, int | None]]
    ) -> None:
        """一次下发多个 IO 命令；任一命令缺失或缺运行时值则全部不发。"""
        io_list: list[dict[str, Any]] = []
        for io_key, name, value in items:
            command = self.entity_description.ios[io_key].commands.get(name)
            val = None if command is None else (command.val if value is None else value)
            if command is None or val is None:
                raise self._not_supported(name)
            io_list.append({"idx": command.idx, "type": command.cmd_type, "val": val})
        await self._async_run(
            self._client.async_send_multi_command(self._agt, self._me, io_list)
        )

    def _cmd_type(self, io_key: str, name: str) -> int:
        return self.entity_description.ios[io_key].commands[name].cmd_type

    def _apply_io(self, io_key: str, cmd_type: int, val: int | None = None) -> None:
        """命令成功后更新本地 IO：type 取命令类型，给了 val 才改 val。"""
        io = {**self._io_data.get(io_key, {}), "type": cmd_type}
        if val is not None:
            io["val"] = val
        self._io_data[io_key] = io

    def _commit(self) -> None:
        self._recompute_state()
        self.async_write_ha_state()

    async def _async_power(self, name: str) -> None:
        """主 IO 下发 on/off；只改 type，不改 val。"""
        io_key = self.entity_description.primary_io
        await self._async_send(io_key, name)
        self._apply_io(io_key, self._cmd_type(io_key, name))
        self._commit()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_power("on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_power("off")

    def _effect_value(self, effect_map: Mapping[str, int], effect: Any) -> int:
        """效果名对应的 val；未知效果在下发前抛 ServiceValidationError。"""
        value = effect_map.get(effect)
        if value is None:
            raise self._not_supported(str(effect))
        return value

    def _update_color_mode(self, static_mode: ColorMode) -> None:
        """有动态效果时报 BRIGHTNESS，否则为静态色模式。"""
        self._attr_color_mode = (
            ColorMode.BRIGHTNESS if self._attr_effect else static_mode
        )

    def _scaled_color(
        self,
        kwargs: dict[str, Any],
        color_key: str,
        current: tuple[int, ...] | None,
        current_brightness: int | None,
        default: tuple[int, ...],
    ) -> tuple[int, ...]:
        """按 HA 参数与当前状态算出下发的颜色通道（已按亮度缩放）。

        颜色和亮度都给出时按给出的通道直接缩放：main 保存的场景亮度恒为 255，
        明暗只在颜色通道里，先归一会丢掉。只给颜色时保留当前亮度（没有当前颜色
        则 255）；只给亮度时保留当前颜色（没有则取 default）。缩放结果全部舍成 0
        而颜色与亮度都非零时，最大通道取 1，灯不会显示打开却全黑。
        """
        given = kwargs.get(color_key)
        if given is not None:
            color = tuple(given) if any(given) else default
            brightness = kwargs.get(ATTR_BRIGHTNESS)
            if brightness is None:
                color = _normalize(color)
                brightness = 255 if current is None else current_brightness
        else:
            color = current or default
            brightness = kwargs[ATTR_BRIGHTNESS]
        scaled = _scale(color, brightness)
        peak = max(color)
        if brightness > 0 and peak > 0 and not any(scaled):
            return tuple(int(channel == peak) for channel in color)
        return scaled

    def _decode_rgb_mode(
        self,
    ) -> tuple[tuple[int, ...] | None, int | None, str | None]:
        """RGB 模式 val → (rgb_color, brightness, effect)。

        White 达到阈值为动态（未知动态值时 effect 为 None）；否则 RGB 归一到最大
        通道 255，亮度为最大通道值；全黑时没有颜色、亮度 0。
        """
        io_key = self.entity_description.primary_io
        color = _decode_color(self._val(io_key))
        if color is None:
            return None, None, None
        red, green, blue, white = color
        if white >= self.entity_description.dyn_white_threshold:
            return None, 255, _effect_name(DYN_EFFECT_MAP, self._val(io_key))
        return _normalize((red, green, blue)), max(red, green, blue), None

    def _rgb_set_value(self, kwargs: dict[str, Any]) -> int | None:
        """RGB 模式 turn_on 要下发的颜色或动态值；裸开灯为 None。"""
        if ATTR_EFFECT in kwargs:
            return self._effect_value(DYN_EFFECT_MAP, kwargs[ATTR_EFFECT])
        if ATTR_RGB_COLOR not in kwargs and ATTR_BRIGHTNESS not in kwargs:
            return None
        rgb, brightness, _ = self._decode_rgb_mode()
        return _encode_color(
            *self._scaled_color(
                kwargs, ATTR_RGB_COLOR, rgb, brightness, (255, 255, 255)
            )
        )

    async def _async_color_turn_on(self, value: int | None) -> None:
        """value 为 None 时裸开灯，否则开灯并设置颜色或动态值。"""
        if value is None:
            await self._async_power("on")
            return
        io_key = self.entity_description.primary_io
        name = await self._async_send_first(io_key, ("set_color_on",), value)
        self._apply_io(io_key, self._cmd_type(io_key, name), value)
        self._commit()

    async def _async_color_turn_off(self) -> None:
        """当前颜色或动态值已知时带值关灯（保留设置），否则普通关灯。"""
        io_key = self.entity_description.primary_io
        value = self._val(io_key)
        if _decode_color(value) is None:
            await self._async_power("off")
            return
        name = await self._async_send_first(io_key, ("set_color_off",), value)
        self._apply_io(io_key, self._cmd_type(io_key, name), value)
        self._commit()


class LifeSmartLight(LifeSmartBaseLight):
    """通用开关灯：binary_switch、infrared_light、generic。"""


class LifeSmartCoverLight(LifeSmartLight):
    """车库门、窗帘附属灯。"""


class LifeSmartBrightnessLight(LifeSmartBaseLight):
    """亮度灯（SL_LI_GD1 p31、SL_SPWM p13、SL_SW_DM1 p14）：val 为亮度 [0,255]。"""

    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    def _recompute_state(self) -> None:
        super()._recompute_state()
        self._attr_brightness = _byte(self._val(self.entity_description.primary_io))

    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_BRIGHTNESS not in kwargs:
            await self._async_power("on")
            return
        io_key = self.entity_description.primary_io
        brightness = kwargs[ATTR_BRIGHTNESS]
        name = await self._async_send_first(io_key, _BRIGHTNESS_SET, brightness)
        self._apply_io(io_key, self._cmd_type(io_key, name), brightness)
        self._commit()

    async def async_turn_off(self, **kwargs: Any) -> None:
        io_key = self.entity_description.primary_io
        raw = _byte(self._val(io_key))
        off_cmd = self._first_command(io_key, ("set_brightness_off",))
        if raw is None or off_cmd is None:
            await self._async_power("off")
            return
        await self._async_send(io_key, off_cmd, raw)
        self._apply_io(io_key, self._cmd_type(io_key, off_cmd), raw)
        self._commit()


class LifeSmartDimmerLight(LifeSmartBaseLight):
    """色温灯（规格书 p22、p30、p34）：P1 亮度 [0,255]，P2 色温 [0,255]（0 暖 255 冷）。"""

    _attr_color_mode = ColorMode.COLOR_TEMP
    _attr_supported_color_modes = {ColorMode.COLOR_TEMP}
    _attr_min_color_temp_kelvin = DEFAULT_MIN_KELVIN
    _attr_max_color_temp_kelvin = DEFAULT_MAX_KELVIN

    def _recompute_state(self) -> None:
        super()._recompute_state()
        desc = self.entity_description
        self._attr_brightness = _byte(self._val(desc.primary_io))
        temp = _byte(self._val(desc.secondary_io))
        span = DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN
        self._attr_color_temp_kelvin = (
            None if temp is None else round(DEFAULT_MIN_KELVIN + temp / 255 * span)
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """只下发用户给出的那一项：P1 与 P2 的命令互相独立，不补另一项的值。

        P2 的命令不会开灯，灯不在打开状态时只调色温要先给 P1 发打开命令。
        灯不在打开状态时调亮度，亮度命令之后照 main 的做法补发打开命令。
        """
        desc = self.entity_description
        io_key, temp_io = desc.primary_io, desc.secondary_io
        items: list[tuple[str, str, int | None]] = []
        if ATTR_BRIGHTNESS in kwargs:
            bright_name = self._pick(io_key, _BRIGHTNESS_SET)
            items.append((io_key, bright_name, kwargs[ATTR_BRIGHTNESS]))
        elif ATTR_COLOR_TEMP_KELVIN not in kwargs:
            await self._async_power("on")
            return
        elif not self._power_bit():
            items.append((io_key, "on", None))
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            if temp_io is None:
                raise self._not_supported("set_color_temp")
            kelvin = max(
                DEFAULT_MIN_KELVIN,
                min(kwargs[ATTR_COLOR_TEMP_KELVIN], DEFAULT_MAX_KELVIN),
            )
            # 规格 P2：0 为暖光（最小色温），255 为冷光（最大色温）
            span = DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN
            temp = round((kelvin - DEFAULT_MIN_KELVIN) * 255 / span)
            items.append((temp_io, self._pick(temp_io, ("set_color_temp",)), temp))
        await self._async_send_multi(items)
        if ATTR_BRIGHTNESS in kwargs and not self._power_bit():
            await self._async_send(io_key, "on")
            items.append((io_key, "on", None))
        for target, name, value in items:
            self._apply_io(target, self._cmd_type(target, name), value)
        if items[0][1] == "on" and self._val(io_key) == 0:
            # 关灯时上报的 0 不是打开后的亮度，等设备推送
            self._io_data[io_key].pop("val")
        self._commit()


class LifeSmartSPOTRGBLight(LifeSmartBaseLight):
    """超级碗 RGB 灯（SL_SC_RGB p29，OD_WE_IRCTL、SL_SPOT p34）。"""

    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = DYN_EFFECT_LIST

    def _recompute_state(self) -> None:
        super()._recompute_state()
        self._attr_rgb_color, self._attr_brightness, self._attr_effect = (
            self._decode_rgb_mode()
        )
        self._update_color_mode(ColorMode.RGB)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_color_turn_on(self._rgb_set_value(kwargs))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_color_turn_off()


class LifeSmartQuantumLight(LifeSmartBaseLight):
    """量子灯（OD_WE_QUAN，规格书 p29、p30、p83、p84）：P1 亮度，P2 颜色或动态值。

    P2 的 White 大于 0 即动态模式，没有独立白光，所以是 RGB 灯，静态颜色的 White
    恒为 0。老自动化里的 rgbw_color 由 HA 在调用实体之前换算成 rgb_color。
    附录没列出的动态值显示为带原值的效果名（如“自定义动态 0x03810690”），下发时同样
    接受，HA 场景才能存下并恢复它；这类名称不进入效果列表。
    """

    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = ALL_EFFECT_LIST

    def _recompute_state(self) -> None:
        super()._recompute_state()
        desc = self.entity_description
        raw = self._val(desc.primary_io)
        in_range = type(raw) is int and 0 <= raw <= desc.brightness_max
        self._attr_brightness = (
            round(raw * 255 / desc.brightness_max) if in_range else None
        )
        color_value = self._val(desc.secondary_io)
        color = _decode_color(color_value)
        self._attr_rgb_color = None
        self._attr_effect = None
        if color is not None:
            red, green, blue, white = color
            if white >= desc.dyn_white_threshold:
                self._attr_effect = (
                    _effect_name(ALL_EFFECT_MAP, color_value)
                    or f"自定义动态 0x{color_value:08X}"
                )
            else:
                self._attr_rgb_color = (red, green, blue)
        self._update_color_mode(ColorMode.RGB)

    def _quantum_effect_value(self, effect: Any) -> int:
        """效果名或带原值的名称 → 动态值；White 为 0 的不是动态值。"""
        if match := _CUSTOM_EFFECT_PATTERN.fullmatch(str(effect)):
            value = int(match[1], 16)
            if value >> 24 >= self.entity_description.dyn_white_threshold:
                return value
        return self._effect_value(ALL_EFFECT_MAP, effect)

    async def async_turn_on(self, **kwargs: Any) -> None:
        desc = self.entity_description
        io_key, color_io = desc.primary_io, desc.secondary_io
        items: list[tuple[str, str, int | None]] = []
        color_value: int | None = None
        if ATTR_BRIGHTNESS in kwargs:
            scaled = _to_device_range(kwargs[ATTR_BRIGHTNESS], desc.brightness_max)
            items.append((io_key, self._pick(io_key, _BRIGHTNESS_SET), scaled))
        if ATTR_EFFECT in kwargs:
            color_value = self._quantum_effect_value(kwargs[ATTR_EFFECT])
        elif ATTR_RGB_COLOR in kwargs:
            color_value = _encode_color(*kwargs[ATTR_RGB_COLOR])
        if color_value is not None:
            if color_io is None:
                raise self._not_supported("set_color_on")
            items.append((color_io, self._pick(color_io, _COLOR_SET), color_value))
        if items:
            await self._async_send_multi(items)
        # 灯已打开时只调亮度，P1 的亮度命令已经够用，不再补发打开命令
        send_on = not items or color_value is not None or not self._power_bit()
        if send_on:
            await self._async_send(io_key, "on")
        for target, name, value in items:
            self._apply_io(target, self._cmd_type(target, name), value)
        if send_on:
            self._apply_io(io_key, self._cmd_type(io_key, "on"))
        self._commit()

    async def async_turn_off(self, **kwargs: Any) -> None:
        # 量子灯只需关 P1，P2 没有关灯命令
        await self._async_power("off")


class LifeSmartSingleIORGBWLight(LifeSmartBaseLight):
    """单 IO RGBW 灯（SL_LI_UG1，规格书 p32）：一个 IO 同时表示开关、颜色与明暗。

    White 0~100 为白光，大于等于 128 为动态模式。没有单独的亮度口，亮度取红、绿、
    蓝与白光（换算到 0~255）中最大的一个，颜色按它归一。
    """

    _attr_color_mode = ColorMode.RGBW
    _attr_supported_color_modes = {ColorMode.RGBW}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = DYN_EFFECT_LIST

    def _recompute_state(self) -> None:
        super()._recompute_state()
        desc = self.entity_description
        value = self._val(desc.primary_io)
        color = _decode_color(value)
        self._attr_effect = None
        self._attr_brightness = None
        self._attr_rgbw_color = None
        if color is not None:
            red, green, blue, white = color
            if white >= desc.dyn_white_threshold:
                self._attr_effect = _effect_name(DYN_EFFECT_MAP, value)
                self._attr_brightness = 255
            elif white <= desc.white_scale:
                channels = (red, green, blue, round(white * 255 / desc.white_scale))
                self._attr_brightness = max(channels)
                self._attr_rgbw_color = _normalize(channels)
        self._update_color_mode(ColorMode.RGBW)

    def _encode_rgbw(self, red: int, green: int, blue: int, white: int) -> int:
        """HA 的白光 0~255 换算到设备白光范围，静态颜色不会进入动态区间。"""
        scale = self.entity_description.white_scale
        return _encode_color(red, green, blue, _to_device_range(white, scale))

    def _color_value(self, kwargs: dict[str, Any]) -> int | None:
        """turn_on 要下发的颜色或动态值；裸开灯为 None。"""
        if ATTR_EFFECT in kwargs:
            return self._effect_value(DYN_EFFECT_MAP, kwargs[ATTR_EFFECT])
        if ATTR_RGBW_COLOR in kwargs or ATTR_BRIGHTNESS in kwargs:
            # 只给颜色时保持当前亮度，没有当前亮度则 255；
            # 没有当前颜色（未知、全黑或动态）时只调亮度，按白光处理
            return self._encode_rgbw(
                *self._scaled_color(
                    kwargs,
                    ATTR_RGBW_COLOR,
                    self._attr_rgbw_color,
                    self._attr_brightness,
                    (0, 0, 0, 255),
                )
            )
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_color_turn_on(self._color_value(kwargs))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_color_turn_off()


class LifeSmartIndicatorLight(LifeSmartBaseLight):
    """面板指示灯（规格书 2.2.1 的 dark、bright 口，p25；SL_CN_IF 的 P4~P6，p26）。

    - 亮度模式：val 为指示灯亮度，取配置里的 range，与 HA 亮度 0~255 线性换算；
      区间外或非整数时亮度未知，不夹取。
    - RGB 模式（has_color）：val 为颜色值，White 大于 0 为动态模式。
    """

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartLightEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        if description.has_color:
            # 色彩模式随当前颜色或动态值而定，上面装载数据时已由 _recompute_state 算好
            self._attr_supported_color_modes = {ColorMode.RGB}
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = DYN_EFFECT_LIST
        else:
            self._attr_color_mode = ColorMode.BRIGHTNESS
            self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    @property
    def _range(self) -> tuple[int, int]:
        return self.entity_description.value_range or (0, 255)

    def _brightness_raw(self) -> int | None:
        """亮度模式下区间内的当前 val；未知或越界时为 None。"""
        low, high = self._range
        raw = self._val(self.entity_description.primary_io)
        return raw if type(raw) is int and low <= raw <= high else None

    def _recompute_state(self) -> None:
        super()._recompute_state()
        if self.entity_description.has_color:
            self._attr_rgb_color, self._attr_brightness, self._attr_effect = (
                self._decode_rgb_mode()
            )
            self._update_color_mode(ColorMode.RGB)
            return
        low, high = self._range
        raw = self._brightness_raw()
        self._attr_brightness = (
            None if raw is None else round((raw - low) * 255 / (high - low))
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self.entity_description.has_color:
            await self._async_color_turn_on(self._rgb_set_value(kwargs))
            return
        if ATTR_BRIGHTNESS not in kwargs:
            await self._async_power("on")
            return
        low, high = self._range
        io_key = self.entity_description.primary_io
        value = low + round(kwargs[ATTR_BRIGHTNESS] * (high - low) / 255)
        name = await self._async_send_first(io_key, ("set_brightness_on",), value)
        self._apply_io(io_key, self._cmd_type(io_key, name), value)
        self._commit()

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.entity_description.has_color:
            await self._async_color_turn_off()
            return
        raw = self._brightness_raw()
        if raw is None:
            await self._async_power("off")
            return
        io_key = self.entity_description.primary_io
        name = await self._async_send_first(io_key, ("set_brightness_off",), raw)
        self._apply_io(io_key, self._cmd_type(io_key, name), raw)
        self._commit()


class LifeSmartDualIORGBWLight(LifeSmartBaseLight):
    """双 IO RGBW 灯（RGBW + DYN，规格书 p28、p29、p33）。

    DYN 的优先级高于 RGBW：设置效果前先让 RGBW 处于打开状态，设置颜色时必须
    同时关闭 DYN；DYN 不能单独下发，一律与 RGBW 一起多命令下发。
    """

    _attr_color_mode = ColorMode.RGBW
    _attr_supported_color_modes = {ColorMode.RGBW}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = DYN_EFFECT_LIST

    def _recompute_state(self) -> None:
        super()._recompute_state()
        desc = self.entity_description
        color = _decode_color(self._val(desc.primary_io))
        self._attr_rgbw_color = None if color is None else _normalize(color)
        self._attr_brightness = None if color is None else max(color)
        dyn = self._io_data.get(desc.secondary_io) if desc.secondary_io else None
        dyn_type = self._valid_type(desc.secondary_io)
        self._attr_effect = None
        if dyn_type is not None and dyn_type & 1:
            # DYN 开启时优先于 RGBW 颜色显示（规格书 p28）
            self._attr_effect = _effect_name(DYN_EFFECT_MAP, dyn.get("val"))
            self._attr_rgbw_color = None
            self._attr_brightness = 255
        self._update_color_mode(ColorMode.RGBW)

    async def async_turn_on(self, **kwargs: Any) -> None:
        desc = self.entity_description
        io_key, dyn_io = desc.primary_io, desc.secondary_io
        if ATTR_EFFECT in kwargs:
            value = self._effect_value(DYN_EFFECT_MAP, kwargs[ATTR_EFFECT])
            if dyn_io is None:
                raise self._not_supported("set_effect_on")
            dyn_name = self._pick(dyn_io, _EFFECT_SET)
            await self._async_send_multi(
                [(io_key, "on", None), (dyn_io, dyn_name, value)]
            )
            self._apply_io(io_key, self._cmd_type(io_key, "on"))
            self._apply_io(dyn_io, self._cmd_type(dyn_io, dyn_name), value)
        elif ATTR_RGBW_COLOR in kwargs or ATTR_BRIGHTNESS in kwargs:
            current = self._attr_rgbw_color
            if current is None:
                # 动态效果中实体不报颜色，但 RGBW 口仍存着（p28、p33），与 main 一样沿用
                stored = _decode_color(self._val(io_key))
                current = None if stored is None else _normalize(stored)
            value = _encode_color(
                *self._scaled_color(
                    kwargs,
                    ATTR_RGBW_COLOR,
                    current,
                    self._attr_brightness,
                    (255, 255, 255, 255),
                )
            )
            items: list[tuple[str, str, int | None]] = [(io_key, "set_color_on", value)]
            if dyn_io is not None:
                items.append((dyn_io, "off", None))
            await self._async_send_multi(items)
            self._apply_io(io_key, self._cmd_type(io_key, "set_color_on"), value)
            if dyn_io is not None:
                self._apply_io(dyn_io, self._cmd_type(dyn_io, "off"))
        else:
            await self._async_power("on")
            return
        self._commit()

    async def async_turn_off(self, **kwargs: Any) -> None:
        desc = self.entity_description
        io_key, dyn_io = desc.primary_io, desc.secondary_io
        color_val = self._val(io_key)
        color_known = _decode_color(color_val) is not None
        color_name = "set_color_off" if color_known else "off"
        items: list[tuple[str, str, int | None]] = [
            (io_key, color_name, color_val if color_known else None)
        ]
        effect_val = DYN_EFFECT_MAP.get(self._attr_effect or "")
        effect_name = "off"
        if dyn_io is not None and effect_val is not None:
            effect_name = self._pick(dyn_io, _EFFECT_OFF)
        if dyn_io is not None:
            items.append((dyn_io, effect_name, effect_val))
        await self._async_send_multi(items)
        self._apply_io(
            io_key,
            self._cmd_type(io_key, color_name),
            color_val if color_known else None,
        )
        if dyn_io is not None:
            self._apply_io(dyn_io, self._cmd_type(dyn_io, effect_name), effect_val)
        self._commit()


class LifeSmartSPOTRGBWLight(LifeSmartDualIORGBWLight):
    """超级碗 RGBW 灯（MSL_IRCTL，规格书 p33），与双 IO RGBW 灯同协议。"""


class LifeSmartZigBeeColorTempLight(LifeSmartBaseLight):
    """ZigBee 独立 WW 16 位色温灯（ZigBeeAPI PDF §1.3 p7）。

    val 为 16 位无符号色温值（0 最暖 2700K，65535 最冷 6500K），设置色温下发
    type=0xCF。多路 endpoint 各自独立建实体，unique_id 携带 IO 键。
    """

    _attr_color_mode = ColorMode.COLOR_TEMP
    _attr_supported_color_modes = {ColorMode.COLOR_TEMP}
    _attr_min_color_temp_kelvin = DEFAULT_MIN_KELVIN
    _attr_max_color_temp_kelvin = DEFAULT_MAX_KELVIN

    def _recompute_state(self) -> None:
        super()._recompute_state()
        io_key = self.entity_description.primary_io
        self._attr_color_temp_kelvin = self._io_value(
            io_key, self._io_data.get(io_key)
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_COLOR_TEMP_KELVIN not in kwargs:
            await self._async_power("on")
            return
        io_key = self.entity_description.primary_io
        raw_temp = _kelvin_to_u16(kwargs[ATTR_COLOR_TEMP_KELVIN])
        name = await self._async_send_first(io_key, ("set_color_temp",), raw_temp)
        self._apply_io(io_key, self._cmd_type(io_key, name), raw_temp)
        self._commit()


class LifeSmartZigBeeRGBWWLight(LifeSmartBaseLight):
    """ZigBee 同 endpoint 聚合的 RGB + WW 灯（ZigBeeAPI PDF §1.3 p7）。

    主 IO 为 RGB<ep>（0x81/0x80/0xFF/0xFE），辅助 IO 为 WW<ep>（16 位色温
    0~65535，type=0xCF）。
    """

    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = DYN_EFFECT_LIST
    _attr_min_color_temp_kelvin = DEFAULT_MIN_KELVIN
    _attr_max_color_temp_kelvin = DEFAULT_MAX_KELVIN

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartLightEntityDescription,
    ) -> None:
        self._prefer_color_temp = False
        super().__init__(entry, device, model, description)

    def _is_color_change_push(self, io: Mapping[str, Any]) -> bool:
        """判断主 IO 推送是否显式设置或改变了颜色/动态值（排除纯开关回执）。"""
        io_type = normalize_io_type(io.get("type"))
        if io_type is not None and is_invalid_io_type(io_type):
            return False
        new_val = io.get("val")
        if io_type == CMD_TYPE_SET_RAW_ON:
            return _decode_color(new_val) is not None
        if io_type in (CMD_TYPE_OFF, CMD_TYPE_ON):
            return False
        return (
            _decode_color(new_val) is not None
            and new_val != self._val(self.entity_description.primary_io)
        )

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        if io_key == self.entity_description.secondary_io:
            if self._io_value(io_key, io) is not None:
                self._prefer_color_temp = True
        elif io_key == self.entity_description.primary_io:
            if self._is_color_change_push(io):
                self._prefer_color_temp = False
        super()._update_from_push(io_key, io)

    def _recompute_state(self) -> None:
        super()._recompute_state()
        desc = self.entity_description
        rgb, brightness, effect = self._decode_rgb_mode()
        temp_kelvin = (
            self._io_value(desc.secondary_io, self._io_data.get(desc.secondary_io))
            if desc.secondary_io
            else None
        )
        if self._prefer_color_temp and temp_kelvin is not None:
            self._attr_effect = None
            self._attr_rgb_color = None
            self._attr_color_temp_kelvin = temp_kelvin
            self._attr_brightness = brightness or None
            self._attr_color_mode = ColorMode.COLOR_TEMP
        elif effect is not None:
            self._attr_effect = effect
            self._attr_rgb_color = None
            self._attr_color_temp_kelvin = None
            self._attr_brightness = 255
            self._attr_color_mode = ColorMode.BRIGHTNESS
        elif rgb is None and temp_kelvin is not None:
            self._attr_effect = None
            self._attr_rgb_color = None
            self._attr_color_temp_kelvin = temp_kelvin
            self._attr_brightness = brightness or None
            self._attr_color_mode = ColorMode.COLOR_TEMP
        else:
            self._attr_effect = None
            self._attr_rgb_color = rgb
            self._attr_color_temp_kelvin = None
            self._attr_brightness = brightness
            self._attr_color_mode = ColorMode.RGB

    async def async_turn_on(self, **kwargs: Any) -> None:
        desc = self.entity_description
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            temp_io = desc.secondary_io
            if temp_io is None:
                raise self._not_supported("set_color_temp")
            raw_temp = _kelvin_to_u16(kwargs[ATTR_COLOR_TEMP_KELVIN])
            cmd_name = self._pick(temp_io, ("set_color_temp",))
            if not self._power_bit():
                await self._async_send_multi(
                    [(desc.primary_io, "on", None), (temp_io, cmd_name, raw_temp)]
                )
                self._apply_io(desc.primary_io, self._cmd_type(desc.primary_io, "on"))
                self._apply_io(temp_io, self._cmd_type(temp_io, cmd_name), raw_temp)
            else:
                await self._async_send(temp_io, cmd_name, raw_temp)
                self._apply_io(temp_io, self._cmd_type(temp_io, cmd_name), raw_temp)
            self._prefer_color_temp = True
            self._commit()
            return

        if (
            self._attr_color_mode == ColorMode.COLOR_TEMP
            and ATTR_BRIGHTNESS in kwargs
            and ATTR_RGB_COLOR not in kwargs
            and ATTR_EFFECT not in kwargs
        ):
            # ZigBeeAPI PDF §1.3 p7 的 WW 口仅有 16 位色温字段，无独立亮度命令；
            # 色温模式下仅调亮度时绝不能落入 _rgb_set_value 把旧 RGB 彩色发回。
            if not self._power_bit():
                await self._async_power("on")
            self._prefer_color_temp = True
            return

        value = self._rgb_set_value(kwargs)
        if value is None:
            await self._async_power("on")
            return
        io_key = desc.primary_io
        name = await self._async_send_first(io_key, ("set_color_on",), value)
        self._prefer_color_temp = False
        self._apply_io(io_key, self._cmd_type(io_key, name), value)
        self._commit()

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self._prefer_color_temp or self._attr_color_mode == ColorMode.COLOR_TEMP:
            await self._async_power("off")
            return
        await self._async_color_turn_off()


_LIGHT_CLASS_MAP: dict[str, type[LifeSmartBaseLight]] = {
    "brightness_light": LifeSmartBrightnessLight,
    "dimmer_light": LifeSmartDimmerLight,
    "quantum_light": LifeSmartQuantumLight,
    "dual_rgbw_light": LifeSmartDualIORGBWLight,
    "spot_rgbw_light": LifeSmartSPOTRGBWLight,
    "spot_rgb_light": LifeSmartSPOTRGBLight,
    "single_io_rgbw_light": LifeSmartSingleIORGBWLight,
    "indicator_light": LifeSmartIndicatorLight,
    "cover_light": LifeSmartCoverLight,
    "zigbee_color_temp_light": LifeSmartZigBeeColorTempLight,
    "zigbee_rgb_ww_light": LifeSmartZigBeeRGBWWLight,
}
