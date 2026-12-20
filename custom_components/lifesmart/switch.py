"""LifeSmart 开关平台。

- 每个映射为 switch 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 命令来自 IO 配置里的 commands；press 命令仅在配置声明时可用。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartSwitchEntityDescription(
    SwitchEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart switch 实体描述。"""


def build_switch_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartSwitchEntityDescription:
    """由 switch IO 配置构造实体描述。

    device_class 未声明时为 SWITCH，声明值不合法时抛 ValueError；
    entity_category 未声明时为 None，声明值不合法时抛 ValueError；
    缺 processor_type 时抛 ValueError。
    """
    declared_class = io_config.get("device_class")
    device_class = (
        SwitchDeviceClass(declared_class)
        if declared_class
        else SwitchDeviceClass.SWITCH
    )
    declared_ec = io_config.get("entity_category")
    entity_category = EntityCategory(declared_ec) if declared_ec else None
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in switch IO config for {io_key}")
    commands = {
        cmd_name: LifeSmartCommand(
            idx=cmd_meta.get("idx", io_key),
            cmd_type=resolve_command_type(cmd_meta["type"]),
            val=cmd_meta.get("val"),
        )
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    return LifeSmartSwitchEntityDescription(
        key=io_key,
        device_class=device_class,
        entity_category=entity_category,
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
    """为每台已解析设备映射为 switch 的 IO 创建实体。"""
    switches: list[LifeSmartSwitch] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        switch_configs = config.platforms.get("switch")
        if not switch_configs:
            continue
        for io_key in get_device_platform_mapping(device).get("switch", []):
            switches.append(
                LifeSmartSwitch(
                    config_entry,
                    device,
                    config.model,
                    build_switch_description(io_key, switch_configs[io_key]),
                )
            )
    async_add_entities(switches)


class LifeSmartSwitch(LifeSmartDeviceEntity, SwitchEntity):
    """LifeSmart 开关实体：一个实体对应一个 switch IO。"""

    entity_description: LifeSmartSwitchEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartSwitchEntityDescription,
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

    async def async_press(self, duration: int) -> None:
        """点动：按下后约 duration 毫秒自动关闭，命令值为 round(duration / 100)。"""
        await self._async_send(
            self.entity_description.key, "press", max(1, round(duration / 100))
        )
