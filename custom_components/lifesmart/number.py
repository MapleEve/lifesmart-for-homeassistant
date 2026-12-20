"""LifeSmart 数值平台。

- 每个映射为 number 的 IO 对应一个实体，配置取自 hub 已解析的设备配置。
- 状态由 IO 数据经处理器得到；设备数据里没有该 IO 时状态为未知，实体保持可用。
- 写入命令来自 IO 配置里的 commands：唯一的无固定值命令即写入命令，
  配置了 set_command_by_state 时按当前上报状态在两条命令中选择。

作者: @MapleEve
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.command_dispatch import resolve_command_type
from .core.const import (
    DEVICE_DATA_KEY,
    DEVICE_NAME_KEY,
    NUMBER_MAX_VALUE,
    NUMBER_MIN_VALUE,
    NUMBER_STEP,
)
from .core.data.processors import process_io_data
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .entity import (
    LifeSmartCommand,
    LifeSmartDeviceEntity,
    LifeSmartEntityDescription,
    LifeSmartIO,
)

PARALLEL_UPDATES = 0

_STATE_RULE_FIELDS = ("state_processor_type", "on", "off")


@dataclass(frozen=True, kw_only=True)
class LifeSmartNumberEntityDescription(
    NumberEntityDescription, LifeSmartEntityDescription
):
    """LifeSmart number 实体描述。"""

    device_value_type: str | None = None
    set_command_by_state: Mapping[str, str] | None = None
    set_command_name: str | None = None


def _build_state_rule(
    io_key: str,
    raw_rule: Any,
    commands: Mapping[str, LifeSmartCommand],
) -> Mapping[str, str]:
    """校验 set_command_by_state 并返回只读副本；不合法时抛 ValueError。"""
    if not isinstance(raw_rule, Mapping):
        raise ValueError(f"set_command_by_state for {io_key} must be a mapping")
    for field_name in _STATE_RULE_FIELDS:
        value = raw_rule.get(field_name)
        if not isinstance(value, str) or not value:
            raise ValueError(
                f"set_command_by_state for {io_key} is missing {field_name}"
            )
    for field_name in ("on", "off"):
        if raw_rule[field_name] not in commands:
            raise ValueError(
                f"set_command_by_state for {io_key} references unknown "
                f"command {raw_rule[field_name]!r}"
            )
    return MappingProxyType(dict(raw_rule))


def _build_command(
    io_key: str, cmd_name: str, cmd_meta: Mapping[str, Any]
) -> LifeSmartCommand:
    """由命令配置构造命令；type_from_state 命令不得同时声明 type。"""
    type_from_state = cmd_meta.get("type_from_state", False)
    if type(type_from_state) is not bool:
        raise ValueError(
            f"Command {cmd_name} for {io_key} has non-bool type_from_state: "
            f"{type_from_state!r}"
        )
    non_volatile = cmd_meta.get("non_volatile", False)
    if type(non_volatile) is not bool:
        raise ValueError(
            f"Command {cmd_name} for {io_key} has non-bool non_volatile: "
            f"{non_volatile!r}"
        )
    cmd_type: int | None
    if type_from_state:
        if "type" in cmd_meta:
            raise ValueError(
                f"Command {cmd_name} for {io_key} declares both type and "
                "type_from_state"
            )
        cmd_type = None
    else:
        cmd_type = resolve_command_type(cmd_meta["type"])
    return LifeSmartCommand(
        idx=cmd_meta.get("idx", io_key),
        cmd_type=cmd_type,
        val=cmd_meta.get("val"),
        type_from_state=type_from_state,
        non_volatile=non_volatile,
    )


def build_number_description(
    io_key: str, io_config: Mapping[str, Any]
) -> LifeSmartNumberEntityDescription:
    """由 number IO 配置构造实体描述。

    缺 processor_type、mode、device_class 或 entity_category 不合法、
    device_value_type 不受支持、set_command_by_state 不合法、命令同时声明
    type 与 type_from_state、存在多条无固定值命令时抛 ValueError。
    """
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise ValueError(f"Missing processor_type in number IO config for {io_key}")
    declared_mode = io_config.get("mode")
    mode = NumberMode(declared_mode) if declared_mode else NumberMode.SLIDER
    declared_class = io_config.get("device_class")
    device_class = NumberDeviceClass(declared_class) if declared_class else None
    declared_ec = io_config.get("entity_category")
    entity_category = EntityCategory(declared_ec) if declared_ec else None
    device_value_type = io_config.get("device_value_type")
    if device_value_type is not None and device_value_type != "int":
        raise ValueError(
            f"Unsupported device_value_type {device_value_type!r} for {io_key}"
        )
    commands = {
        cmd_name: _build_command(io_key, cmd_name, cmd_meta)
        for cmd_name, cmd_meta in io_config.get("commands", {}).items()
    }
    raw_rule = io_config.get("set_command_by_state")
    state_rule: Mapping[str, str] | None = None
    set_command_name: str | None = None
    if raw_rule is not None:
        state_rule = _build_state_rule(io_key, raw_rule, commands)
    else:
        val_less = [name for name, cmd in commands.items() if cmd.val is None]
        if len(val_less) > 1:
            raise ValueError(f"Ambiguous number set commands for {io_key}: {val_less}")
        if val_less:
            set_command_name = val_less[0]
    return LifeSmartNumberEntityDescription(
        key=io_key,
        native_min_value=io_config.get(
            "min_value", io_config.get("min", NUMBER_MIN_VALUE)
        ),
        native_max_value=io_config.get(
            "max_value", io_config.get("max", NUMBER_MAX_VALUE)
        ),
        native_step=io_config.get("step", NUMBER_STEP),
        mode=mode,
        device_class=device_class,
        entity_category=entity_category,
        native_unit_of_measurement=io_config.get("unit_of_measurement"),
        device_value_type=device_value_type,
        set_command_by_state=state_rule,
        set_command_name=set_command_name,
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
    """为每台已解析设备映射为 number 的 IO 创建实体。"""
    numbers: list[LifeSmartNumber] = []
    for device, config in config_entry.runtime_data.resolved_devices:
        number_configs = config.platforms.get("number")
        if not number_configs:
            continue
        for io_key in get_device_platform_mapping(device).get("number", []):
            numbers.append(
                LifeSmartNumber(
                    config_entry,
                    device,
                    config.model,
                    build_number_description(io_key, number_configs[io_key]),
                )
            )
    async_add_entities(numbers)


class LifeSmartNumber(LifeSmartDeviceEntity, NumberEntity):
    """LifeSmart 数值实体：一个实体对应一个 number IO。"""

    entity_description: LifeSmartNumberEntityDescription

    def __init__(
        self,
        entry: LifeSmartConfigEntry,
        device: dict[str, Any],
        model: str,
        description: LifeSmartNumberEntityDescription,
    ) -> None:
        super().__init__(entry, device, model, description)
        io = device.get(DEVICE_DATA_KEY, {}).get(description.key)
        sub_name = io.get(DEVICE_NAME_KEY) if io else None
        self._attr_name = (
            sub_name
            if sub_name and sub_name != description.key
            else description.key.upper()
        )

    def _apply_io(self, io_key: str, io: dict[str, Any] | None) -> None:
        """保存本 IO 的最新原始数据，并据此更新数值；无数据或非数值为 None。"""
        if io is None:
            self._io_data = None
            self._attr_native_value = None
            return
        self._io_data = io
        raw = self._io_value(io_key, io)
        # 布尔值不是数值；处理器可能返回 bool（如开关位）。
        if raw is None or isinstance(raw, bool):
            self._attr_native_value = None
            return
        try:
            self._attr_native_value = float(raw)
        except (TypeError, ValueError):
            self._attr_native_value = None

    def _update_from_device(self, device: dict[str, Any]) -> None:
        io_key = self.entity_description.key
        self._apply_io(io_key, device.get(DEVICE_DATA_KEY, {}).get(io_key))

    def _update_from_push(self, io_key: str, io: dict[str, Any]) -> None:
        self._apply_io(io_key, io)

    async def async_set_native_value(self, value: float) -> None:
        """夹取到 min/max 后下发；命令按配置或当前上报状态选择。"""
        description = self.entity_description
        io_key = description.key
        clamped = max(self.native_min_value, min(self.native_max_value, value))
        send_val: int | float
        if description.device_value_type == "int":
            if not float(clamped).is_integer():
                raise HomeAssistantError(
                    f"Number {io_key} value {clamped!r} is not an integer; "
                    "device requires an integer"
                )
            send_val = int(clamped)
        else:
            send_val = int(clamped) if float(clamped).is_integer() else clamped
        rule = description.set_command_by_state
        if rule is not None:
            # 当前 IO 数据来自外部推送，缺 type 时使能状态未知，不下发。
            if not isinstance(self._io_data, dict) or self._io_data.get("type") is None:
                raise HomeAssistantError(
                    f"Number {io_key} on device {self._me} has no reported type; "
                    "current state is unknown, command not sent"
                )
            is_on = process_io_data(
                {"processor_type": rule["state_processor_type"]}, self._io_data
            )
            command_name = rule["on"] if is_on else rule["off"]
        else:
            command_name = description.set_command_name or "set_value"
        command = description.ios[io_key].commands.get(command_name)
        if command is not None and command.type_from_state:
            # type_from_state 命令取该 IO 当前上报的 type 下发；缺失则不下发。
            if (
                not isinstance(self._io_data, dict)
                or type(self._io_data.get("type")) is not int
            ):
                raise HomeAssistantError(
                    f"Number {io_key} on device {self._me} has no reported int "
                    "type; command not sent"
                )
            await self._async_send(
                io_key, command_name, send_val, cmd_type=self._io_data["type"]
            )
            return
        await self._async_send(io_key, command_name, send_val)
