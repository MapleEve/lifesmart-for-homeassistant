"""LifeSmart 警报器平台。

- 每个映射为 siren 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 只支持 IO 配置里声明的 on、off 命令。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.siren import (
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
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartSirenEntityDescription(
    SirenEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart siren 实体描述。"""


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
    return LifeSmartSirenEntityDescription(
        key=io_key,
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
        self._attr_supported_features = features

    def _update_from_device(self, device: dict[str, Any]) -> None:
        io_key = self.entity_description.key
        self._attr_is_on = self._io_value(
            io_key, device.get(DEVICE_DATA_KEY, {}).get(io_key)
        )

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._attr_is_on = self._io_value(io_key, io)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_send(self.entity_description.key, "on")
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_send(self.entity_description.key, "off")
        self._attr_is_on = False
        self.async_write_ha_state()
