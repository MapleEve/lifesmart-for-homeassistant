"""LifeSmart 按钮平台。

- 每个映射为 button 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 按钮没有状态；设备数据里没有该 IO 时实体照常创建。
- 按下时下发 IO 配置里的 press 命令。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_button_subdevices
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartButtonEntityDescription(
    ButtonEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart button 实体描述。"""


def build_button_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartButtonEntityDescription:
    """由 button IO 配置构造实体描述。

    缺 processor_type 或声明的 device_class 不合法时抛 ValueError。
    """
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in button IO config for {io_key}")
    declared_class = io_config.get("device_class")
    device_class = ButtonDeviceClass(declared_class) if declared_class else None
    commands = {
        cmd_name: LifeSmartCommand(
            idx=cmd_meta.get("idx", io_key),
            cmd_type=resolve_command_type(cmd_meta["type"]),
            val=cmd_meta.get("val"),
        )
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    return LifeSmartButtonEntityDescription(
        key=io_key,
        device_class=device_class,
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
    """为每台已解析设备映射为 button 的 IO 创建实体。"""
    buttons: list[LifeSmartButton] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        button_configs = config.platforms.get("button")
        if not button_configs:
            continue
        for io_key in get_button_subdevices(device):
            buttons.append(
                LifeSmartButton(
                    config_entry,
                    device,
                    config.model,
                    build_button_description(io_key, button_configs[io_key]),
                )
            )
    async_add_entities(buttons)


class LifeSmartButton(LifeSmartDeviceEntity, ButtonEntity):
    """LifeSmart 按钮实体：一个实体对应一个 button IO。"""

    entity_description: LifeSmartButtonEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartButtonEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        io = device.get(DEVICE_DATA_KEY, {}).get(description.key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        self._attr_name = (
            sub_name
            if sub_name and sub_name != description.key
            else description.key.upper()
        )

    def _update_from_device(self, device: dict[str, Any]) -> None:
        return

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        return

    async def async_press(self) -> None:
        await self._async_send(self.entity_description.key, "press")
