"""LifeSmart 选项平台。

- 每个映射为 select 的配置对应一个实体，配置取自 hub 已解析的设备配置；一个 IO 可
  按位段拆成多个实体（io、bit_shift、bit_mask）。
- 当前选项由 IO 的 val 得到：options 把码映射为选项，value_ranges 按区间读取；没有
  定义的值为未知。
- 写入时位段以外的位保留；命令成功之后才更新状态。
- 声明了 write_enable_bit 的配置：当前 val 该位为 0 时设备不接受设置，不下发。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import DEVICE_DATA_KEY, DEVICE_NAME_KEY, DOMAIN
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
    bit_field,
    build_command,
    match_value_range,
    parse_value_ranges,
    read_bits,
    valid_io_val,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LifeSmartSelectEntityDescription(
    SelectEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart select 实体描述；option_map 为码到选项的映射。"""

    io: str
    set_command_name: str
    bit_shift: int = 0
    bit_mask: int = 0
    write_enable_bit: int | None = None
    option_map: Mapping[int, str] = field(default_factory=dict)
    value_ranges: tuple[tuple[int, int | None, str], ...] = ()


def build_select_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartSelectEntityDescription:
    """由 select 配置构造实体描述；io_key 为实体键，io 未声明时它就是 IO 键。

    缺 processor_type、options 不是整数到字符串的映射、value_ranges 的名称不在
    options 里、写入命令不是恰好一条、位段参数不合法时抛 ValueError。
    """
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in select IO config for {io_key}")
    option_map = io_config.get("options")
    # 配置来自设备规格数据，这里是外部数据边界
    if (
        not isinstance(option_map, Mapping)
        or not option_map
        or any(
            type(code) is not int or not isinstance(name, str)
            for code, name in option_map.items()
        )
    ):
        raise ValueError(f"options for {io_key} must map int to str")
    options = list(dict.fromkeys(option_map.values()))
    value_ranges = parse_value_ranges(io_key, io_config.get("value_ranges", ()))
    if not {name for _, _, name in value_ranges} <= set(options):
        raise ValueError(f"value_ranges for {io_key} has unknown option")
    io = io_config.get("io", io_key)
    bit_shift, bit_mask = bit_field(io_key, io_config)
    commands = {
        cmd_name: build_command(io, cmd_name, cmd_meta)
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    if len(commands) != 1:
        raise ValueError(f"select {io_key} needs exactly one command: {list(commands)}")
    write_enable_bit = io_config.get("write_enable_bit")
    if write_enable_bit is not None and (
        type(write_enable_bit) is not int or not 0 <= write_enable_bit < 32
    ):
        raise ValueError(f"write_enable_bit for {io_key} must be int in 0..31")
    declared_ec = io_config.get("entity_category")
    return LifeSmartSelectEntityDescription(
        key=io_key,
        options=options,
        entity_category=EntityCategory(declared_ec) if declared_ec else None,
        translation_key=io_config.get("translation_key"),
        io=io,
        set_command_name=next(iter(commands)),
        bit_shift=bit_shift,
        bit_mask=bit_mask,
        write_enable_bit=write_enable_bit,
        option_map=dict(option_map),
        value_ranges=value_ranges,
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
    """为每台已解析设备映射为 select 的配置创建实体。"""
    selects: list[LifeSmartSelect] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        select_configs = config.platforms.get("select")
        if not select_configs:
            continue
        for io_key in get_device_platform_mapping(device).get("select", []):
            selects.append(
                LifeSmartSelect(
                    config_entry,
                    device,
                    config.model,
                    build_select_description(io_key, select_configs[io_key]),
                )
            )
    async_add_entities(selects)


class LifeSmartSelect(LifeSmartDeviceEntity, SelectEntity):
    """LifeSmart 选项实体：一个实体对应一个 IO 或 IO 中的一个位段。"""

    entity_description: LifeSmartSelectEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartSelectEntityDescription,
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

    def _current_code(self) -> int | None:
        """当前 val 的位段；val 未知时为 None。"""
        desc = self.entity_description
        val = valid_io_val(self._io_data)
        return None if val is None else read_bits(val, desc.bit_shift, desc.bit_mask)

    def _apply_io(self, io: dict[str, Any] | None) -> None:
        """保存本 IO 的最新原始数据，并据此更新当前选项。"""
        desc = self.entity_description
        self._io_data = io
        code = self._current_code()
        if code is None:
            self._attr_current_option = None
        elif desc.value_ranges:
            self._attr_current_option = match_value_range(desc.value_ranges, code)
        else:
            self._attr_current_option = desc.option_map.get(code)

    def _update_from_device(self, device: dict[str, Any]) -> None:
        self._apply_io(device.get(DEVICE_DATA_KEY, {}).get(self.entity_description.io))

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._apply_io(io)

    def _check_write_enabled(self) -> None:
        """设备报告该设置不可由软件修改时抛错；val 未知交给位段写入处理。"""
        bit = self.entity_description.write_enable_bit
        val = valid_io_val(self._io_data)
        if bit is None or val is None or read_bits(val, bit, 1):
            return
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="setting_locked_by_device",
            translation_placeholders={
                "entity_id": self.entity_id or self._attr_unique_id or "",
            },
        )

    async def async_select_option(self, option: str) -> None:
        """下发选项；多个码对应同一选项时，当前码已属于该选项就保持原码。"""
        desc = self.entity_description
        name = desc.set_command_name
        codes = [code for code, value in desc.option_map.items() if value == option]
        if not codes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="command_not_supported",
                translation_placeholders={
                    "entity_id": self.entity_id or self._attr_unique_id or "",
                    "command": f"{name}({option})",
                },
            )
        async with self._io_lock(desc.io):
            self._check_write_enabled()
            current = self._current_code()
            code = current if current in codes else codes[0]
            cmd_type = self._runtime_type(desc.io, name, self._io_data)
            val = self._merged_val(
                desc.io, self._io_data, desc.bit_shift, desc.bit_mask, code
            )
            await self._async_send(desc.io, name, val, cmd_type=cmd_type)
            io = {**(self._io_data or {}), "val": val}
            io.pop("v", None)
            self._apply_io(io)
            self.async_write_ha_state()
            self._publish_io(desc.io, io)
