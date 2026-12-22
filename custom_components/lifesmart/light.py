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

作者: @MapleEve
"""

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
from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY, DOMAIN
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


def _effect_name(effect_map: Mapping[str, int], value: Any) -> str | None:
    return next((name for name, val in effect_map.items() if val == value), None)


def _byte(value: Any) -> int | None:
    """0~255 的整数，其余为未知。"""
    return value if type(value) is int and 0 <= value <= 255 else None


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
        """主 IO 的 type 奇偶；没有主 IO 数据或 type 不是整数时为未知。"""
        io = self._io_data.get(self.entity_description.primary_io)
        raw_type = None if io is None else io.get("type")
        return None if type(raw_type) is not int else bool(raw_type & 1)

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

    def _scaled_color(
        self,
        kwargs: dict[str, Any],
        color_key: str,
        current: tuple[int, ...] | None,
        current_brightness: int | None,
        default: tuple[int, ...],
    ) -> tuple[int, ...]:
        """按 HA 参数与当前状态算出下发的颜色通道（已按亮度缩放）。

        只给颜色时保留当前亮度（没有当前颜色则 255）；只给亮度时保留当前颜色
        （没有则取 default）。
        """
        given = kwargs.get(color_key)
        if given is not None:
            color = _normalize(tuple(given)) or default
            brightness = kwargs.get(
                ATTR_BRIGHTNESS, 255 if current is None else current_brightness
            )
        else:
            color = current or default
            brightness = kwargs[ATTR_BRIGHTNESS]
        return _scale(color, brightness)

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
    """色温灯（规格书 p30、p34）：P1 亮度 [0,255]，P2 色温 [0,255]（0 暖 255 冷）。"""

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
        if ATTR_BRIGHTNESS not in kwargs and ATTR_COLOR_TEMP_KELVIN not in kwargs:
            await self._async_power("on")
            return
        desc = self.entity_description
        if desc.secondary_io is None:
            raise self._not_supported("set_color_temp")
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        if brightness is None:
            brightness = 255 if self._attr_brightness is None else self._attr_brightness
        kelvin = kwargs.get(ATTR_COLOR_TEMP_KELVIN)
        if kelvin is None:
            kelvin = self._attr_color_temp_kelvin or DEFAULT_MIN_KELVIN
        kelvin = max(DEFAULT_MIN_KELVIN, min(kelvin, DEFAULT_MAX_KELVIN))
        # 规格 P2：0 为暖光（最小色温），255 为冷光（最大色温）
        span = DEFAULT_MAX_KELVIN - DEFAULT_MIN_KELVIN
        temp = round((kelvin - DEFAULT_MIN_KELVIN) * 255 / span)
        bright_name = self._pick(desc.primary_io, _BRIGHTNESS_SET)
        temp_name = self._pick(desc.secondary_io, ("set_color_temp",))
        await self._async_send_multi(
            [
                (desc.primary_io, bright_name, brightness),
                (desc.secondary_io, temp_name, temp),
            ]
        )
        self._apply_io(
            desc.primary_io, self._cmd_type(desc.primary_io, bright_name), brightness
        )
        self._apply_io(
            desc.secondary_io, self._cmd_type(desc.secondary_io, temp_name), temp
        )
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

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_color_turn_on(self._rgb_set_value(kwargs))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_color_turn_off()


class LifeSmartQuantumLight(LifeSmartBaseLight):
    """量子灯（OD_WE_QUAN，规格书 p29、p30、p83）：P1 亮度，P2 颜色或动态值。"""

    _attr_color_mode = ColorMode.RGBW
    _attr_supported_color_modes = {ColorMode.RGBW}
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
        color = _decode_color(self._val(desc.secondary_io))
        if color is None:
            self._attr_rgbw_color = None
            self._attr_effect = None
            return
        self._attr_rgbw_color = color
        # White 大于 0 为动态模式
        self._attr_effect = (
            _effect_name(ALL_EFFECT_MAP, self._val(desc.secondary_io))
            if color[3] > 0
            else None
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        desc = self.entity_description
        io_key, color_io = desc.primary_io, desc.secondary_io
        items: list[tuple[str, str, int | None]] = []
        scaled: int | None = None
        color_value: int | None = None
        if ATTR_BRIGHTNESS in kwargs:
            scaled = min(
                desc.brightness_max,
                max(0, round(kwargs[ATTR_BRIGHTNESS] * desc.brightness_max / 255)),
            )
            items.append((io_key, self._pick(io_key, _BRIGHTNESS_SET), scaled))
        if ATTR_EFFECT in kwargs:
            color_value = self._effect_value(ALL_EFFECT_MAP, kwargs[ATTR_EFFECT])
        elif ATTR_RGBW_COLOR in kwargs:
            color_value = _encode_color(*kwargs[ATTR_RGBW_COLOR])
        if color_value is not None:
            if color_io is None:
                raise self._not_supported("set_color_on")
            items.append((color_io, self._pick(color_io, _COLOR_SET), color_value))
        if items:
            await self._async_send_multi(items)
        await self._async_send(io_key, "on")
        for target, name, value in items:
            self._apply_io(target, self._cmd_type(target, name), value)
        self._apply_io(io_key, self._cmd_type(io_key, "on"))
        self._commit()

    async def async_turn_off(self, **kwargs: Any) -> None:
        # 量子灯只需关 P1，P2 没有关灯命令
        await self._async_power("off")


class LifeSmartSingleIORGBWLight(LifeSmartBaseLight):
    """单 IO RGBW 灯（SL_LI_UG1 p32、SL_CN_IF P4~P6 p26）：一个 IO 同时表示开关与颜色。

    SL_LI_UG1：White 0~100 为白光亮度，大于等于 128 为动态模式；其余设备 White
    大于 0 即为动态模式，静态颜色的 White 恒为 0。
    """

    _attr_color_mode = ColorMode.RGBW
    _attr_supported_color_modes = {ColorMode.RGBW}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = DYN_EFFECT_LIST

    @property
    def _has_white(self) -> bool:
        """是否有独立的白光通道（White 值域与动态阈值之间有空隙）。"""
        return self.entity_description.dyn_white_threshold > 1

    def _recompute_state(self) -> None:
        super()._recompute_state()
        desc = self.entity_description
        self._attr_effect = None
        self._attr_brightness = None
        self._attr_rgbw_color = None
        color = _decode_color(self._val(desc.primary_io))
        if color is None:
            return
        red, green, blue, white = color
        if white >= desc.dyn_white_threshold:
            self._attr_effect = _effect_name(DYN_EFFECT_MAP, self._val(desc.primary_io))
            self._attr_brightness = 255
            self._attr_rgbw_color = None
        elif self._has_white:
            if white <= desc.white_scale:
                self._attr_brightness = round(white * 255 / desc.white_scale)
                self._attr_rgbw_color = (red, green, blue, 255 if white > 0 else 0)
        else:
            normalized = _normalize((red, green, blue))
            self._attr_brightness = max(red, green, blue)
            self._attr_rgbw_color = None if normalized is None else (*normalized, 0)

    def _encode_rgbw(self, red: int, green: int, blue: int, white: int) -> int:
        """HA 的白光 0~255 换算到设备白光范围；静态颜色的 White 不得进入动态区间。"""
        desc = self.entity_description
        white = max(
            0,
            min(
                round(white * desc.white_scale / 255),
                desc.white_scale,
                desc.dyn_white_threshold - 1,
            ),
        )
        return _encode_color(red, green, blue, white)

    def _brightness_value(self, brightness: int) -> int:
        if self._has_white:
            # 只调亮度即白光亮度
            return self._encode_rgbw(0, 0, 0, brightness)
        current = self._attr_rgbw_color
        rgb = (255, 255, 255) if current is None else current[:3]
        return _encode_color(*_scale(rgb, brightness))

    async def async_turn_on(self, **kwargs: Any) -> None:
        value: int | None = None
        if ATTR_EFFECT in kwargs:
            value = self._effect_value(DYN_EFFECT_MAP, kwargs[ATTR_EFFECT])
        elif ATTR_RGBW_COLOR in kwargs:
            value = self._encode_rgbw(*kwargs[ATTR_RGBW_COLOR])
        elif ATTR_BRIGHTNESS in kwargs:
            value = self._brightness_value(kwargs[ATTR_BRIGHTNESS])
        await self._async_color_turn_on(value)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_color_turn_off()


class LifeSmartIndicatorLight(LifeSmartBaseLight):
    """开关面板指示灯（规格书 2.2.1 的 dark、bright 口，p25、p26）。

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
            self._attr_color_mode = ColorMode.RGB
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
        dyn_type = None if dyn is None else dyn.get("type")
        self._attr_effect = None
        if dyn is not None and type(dyn_type) is int and dyn_type & 1:
            # DYN 开启时优先于 RGBW 颜色显示（规格书 p28）
            self._attr_effect = _effect_name(DYN_EFFECT_MAP, dyn.get("val"))
            self._attr_rgbw_color = None
            self._attr_brightness = 255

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
            value = _encode_color(
                *self._scaled_color(
                    kwargs,
                    ATTR_RGBW_COLOR,
                    self._attr_rgbw_color,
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
}
