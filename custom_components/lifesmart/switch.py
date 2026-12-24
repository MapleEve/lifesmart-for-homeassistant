"""LifeSmart 开关平台。

- 每个映射为 switch 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 通配符 IO（如 `L*`）只按设备数据中实际存在的数字后缀 IO 展开，已声明的精确
  IO 优先且不重复创建。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 命令来自 IO 配置里的 commands；press 命令仅在配置声明时可用。
- 声明了 bit 的实体对应 io 指定的 IO 中 val 的一位，写入时其余位保留。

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

from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import (
    expand_wildcard_ios,
    get_device_platform_mapping,
)
from .entity import (
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
    build_command,
    read_bits,
    valid_io_val,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartSwitchEntityDescription(
    SwitchEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart switch 实体描述；bit 不为 None 时实体对应 val 的该位。"""

    io: str
    bit: int | None = None


def build_switch_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartSwitchEntityDescription:
    """由 switch IO 配置构造实体描述；io_key 为实体键，io 未声明时它就是 IO 键。

    device_class 未声明时为 SWITCH，声明值不合法时抛 ValueError；
    entity_category 未声明时为 None，声明值不合法时抛 ValueError；
    缺 processor_type 时抛 ValueError；bit 或命令配置不合法时抛 ValueError。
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
    io = io_config.get("io", io_key)
    bit = io_config.get("bit")
    if bit is not None and (type(bit) is not int or not 0 <= bit < 32):
        raise ValueError(f"bit for {io_key} must be int in 0..31")
    commands = {
        cmd_name: build_command(io, cmd_name, cmd_meta)
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    return LifeSmartSwitchEntityDescription(
        key=io_key,
        device_class=device_class,
        entity_category=entity_category,
        translation_key=io_config.get("translation_key"),
        io=io,
        bit=bit,
        ios={
            io: LifeSmartIO(
                key=io,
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
        device_data = device.get(DEVICE_DATA_KEY, {})
        mapped_keys = get_device_platform_mapping(device).get("switch", [])
        # 精确声明的 IO 先于通配符 IO，已创建的 IO 不被通配符展开重复创建
        ordered_keys = [k for k in mapped_keys if "*" not in k] + [
            k for k in mapped_keys if "*" in k
        ]
        seen_ios: set[str] = set()
        for io_key in ordered_keys:
            io_config = switch_configs[io_key]
            if "*" in io_key:
                io_keys = expand_wildcard_ios(io_key, device_data)
            else:
                io_keys = [io_key]
            for expanded_io in io_keys:
                if expanded_io in seen_ios:
                    continue
                seen_ios.add(expanded_io)
                if io_config.get("only_if_reported") and expanded_io not in device_data:
                    continue
                switches.append(
                    LifeSmartSwitch(
                        config_entry,
                        device,
                        config.model,
                        build_switch_description(expanded_io, io_config),
                    )
                )
    async_add_entities(switches)


class LifeSmartSwitch(LifeSmartDeviceEntity, SwitchEntity):
    """LifeSmart 开关实体：一个实体对应一个 switch IO 或 val 的一位。"""

    entity_description: LifeSmartSwitchEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartSwitchEntityDescription,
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

    def _apply_io(self, io: dict[str, Any] | None) -> None:
        """保存本 IO 的最新原始数据，并据此更新开关状态。"""
        desc = self.entity_description
        self._io_data = io
        if desc.bit is None:
            self._attr_is_on = self._io_value(desc.io, io)
            return
        val = valid_io_val(io)
        self._attr_is_on = None if val is None else bool(read_bits(val, desc.bit, 1))

    def _update_from_device(self, device: dict[str, Any]) -> None:
        self._apply_io(device.get(DEVICE_DATA_KEY, {}).get(self.entity_description.io))

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._apply_io(io)

    async def _async_switch(self, name: str, is_on: bool) -> None:
        """下发开或关；位开关在当前 val 上只改自己的位。"""
        desc = self.entity_description
        async with self._io_lock(desc.io):
            cmd_type = self._runtime_type(desc.io, name, self._io_data)
            if desc.bit is None:
                await self._async_send(desc.io, name, cmd_type=cmd_type)
                self._attr_is_on = is_on
                self.async_write_ha_state()
                self._publish_switched_type(desc.io, self._io_data, is_on)
                return
            val = self._merged_val(desc.io, self._io_data, desc.bit, 1, int(is_on))
            await self._async_send(desc.io, name, val, cmd_type=cmd_type)
            io = {**(self._io_data or {}), "val": val}
            io.pop("v", None)
            self._apply_io(io)
            self.async_write_ha_state()
            self._publish_io(desc.io, io)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_switch("on", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_switch("off", False)

    async def async_press(self, duration: int) -> None:
        """点动：按下后约 duration 毫秒自动关闭，命令值为 round(duration / 100)。"""
        await self._async_send(
            self.entity_description.io, "press", max(1, round(duration / 100))
        )
