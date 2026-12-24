"""LifeSmart 警报器平台。

- 每个映射为 siren 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 只支持 IO 配置里声明的 on、off 命令。
- 声明了 turn_on_params 的 IO：siren.turn_on 带时长、音量或音频时，在当前 val 上
  只改对应位段，用 set_value 命令（设置值并播放）下发；不带参数时仍发 on。
  没给的参数沿用当前值，当前值会导致无声时改用配置的可发声值。
  当前 val 未知或无效时：参数覆盖全部 32 位则按 0 处理，否则拒绝下发。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.components.siren import (
    ATTR_DURATION,
    ATTR_TONE,
    ATTR_VOLUME_LEVEL,
    SirenEntity,
    SirenEntityDescription,
    SirenEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_siren_subdevices
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
    bit_field,
    read_bits,
    valid_io_val,
    write_bits,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartSirenEntityDescription(
    SirenEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart siren 实体描述；turn_on_params 为参数名到位段配置的映射。"""

    turn_on_params: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)


def build_siren_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartSirenEntityDescription:
    """由 siren IO 配置构造实体描述；缺 processor_type 时抛 ValueError。"""
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in siren IO config for {io_key}")
    commands = {
        cmd_name: LifeSmartCommand(
            idx=cmd_meta.get("idx", io_key),
            cmd_type=resolve_command_type(cmd_meta["type"]),
            val=cmd_meta.get("val"),
        )
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    params = io_config.get("turn_on_params", {})
    for param in params.values():
        bit_field(io_key, param)
    return LifeSmartSirenEntityDescription(
        key=io_key,
        turn_on_params=params,
        available_tones=(
            dict(params[ATTR_TONE]["options"])
            if ATTR_TONE in params
            else None
        ),
        ios={
            io_key: LifeSmartIO(
                key=io_key,
                processor_type=processor_type,
                conversion=io_config.get("conversion"),
                commands=commands,
            )
        },
    )


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台已解析设备映射为 siren 的 IO 创建实体。"""
    sirens: list[LifeSmartSiren] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        siren_configs = config.platforms.get("siren")
        if not siren_configs:
            continue
        for io_key in get_siren_subdevices(device):
            sirens.append(
                LifeSmartSiren(
                    config_entry,
                    device,
                    config.model,
                    build_siren_description(io_key, siren_configs[io_key]),
                )
            )
    async_add_entities(sirens)


class LifeSmartSiren(LifeSmartDeviceEntity, SirenEntity):
    """LifeSmart 警报器实体：一个实体对应一个 siren IO。"""

    entity_description: LifeSmartSirenEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartSirenEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        io_key = description.key
        io = device.get(DEVICE_DATA_KEY, {}).get(io_key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        self._attr_name = (
            sub_name if sub_name and sub_name != io_key else io_key.upper()
        )
        features = SirenEntityFeature(0)
        if self._supports(io_key, "on"):
            features |= SirenEntityFeature.TURN_ON
        if self._supports(io_key, "off"):
            features |= SirenEntityFeature.TURN_OFF
        for name, feature in (
            (ATTR_DURATION, SirenEntityFeature.DURATION),
            (ATTR_VOLUME_LEVEL, SirenEntityFeature.VOLUME_SET),
            (ATTR_TONE, SirenEntityFeature.TONES),
        ):
            if name in description.turn_on_params:
                features |= feature
        self._attr_supported_features = features

    def _apply_io(self, io_key: str, io: dict[str, Any] | None) -> None:
        self._io_data = io
        self._attr_is_on = self._io_value(io_key, io)

    def _update_from_device(self, device: dict[str, Any]) -> None:
        io_key = self.entity_description.key
        self._apply_io(io_key, device.get(DEVICE_DATA_KEY, {}).get(io_key))

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._apply_io(io_key, io)

    def _param_code(self, name: str, value: Any) -> int:
        """把 HA 服务参数换成位段码。"""
        param = self.entity_description.turn_on_params[name]
        if name == ATTR_DURATION:
            # HA 为整数秒，设备单位 0.1 秒；超过位段上限时截到上限，不报错
            return min(value * 10, param["bit_mask"])
        if name == ATTR_VOLUME_LEVEL:
            low, high = param["range"]
            return round(low + value * (high - low))
        return value

    async def async_turn_on(self, **kwargs: Any) -> None:
        io_key = self.entity_description.key
        params = self.entity_description.turn_on_params
        given = {name: value for name, value in kwargs.items() if name in params}
        async with self._io_lock(io_key):
            if not given:
                await self._async_send(io_key, "on")
                val = None
            else:
                current = valid_io_val(self._io_data)
                if current is None:
                    covered = 0
                    for param in params.values():
                        covered |= param["bit_mask"] << param["bit_shift"]
                    # 有参数之外的位时，未知的当前值无法保留
                    if covered != 0xFFFFFFFF:
                        raise self._io_state_unknown(io_key)
                    current = 0
                val = current
                for name, param in params.items():
                    shift, mask = param["bit_shift"], param["bit_mask"]
                    if name in given:
                        code = self._param_code(name, given[name])
                    elif read_bits(current, shift, mask) < param["audible_min"]:
                        code = param["audible_fallback"]
                    else:
                        continue
                    val = write_bits(val, shift, mask, code)
                await self._async_send(io_key, "set_value", val)
            self._publish_turned(True, val)

    async def async_turn_off(self, **kwargs: Any) -> None:
        io_key = self.entity_description.key
        async with self._io_lock(io_key):
            await self._async_send(io_key, "off")
            self._publish_turned(False, None)

    def _publish_turned(self, is_on: bool, val: int | None) -> None:
        """命令成功后更新自身，并把新的 val、开关位发给同一 IO 的设置实体。"""
        io_key = self.entity_description.key
        io = self._io_data
        if io is not None and val is not None:
            io = {**io, "val": val}
            io.pop("v", None)
            self._io_data = io
            self._publish_io(io_key, io)
        self._publish_switched_type(io_key, io, is_on)
        self._attr_is_on = is_on
        self.async_write_ha_state()
