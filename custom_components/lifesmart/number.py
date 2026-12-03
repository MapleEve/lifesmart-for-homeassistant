"""
LifeSmart 数值控制器平台支持模块

由 @MapleEve 创建和维护

本模块为LifeSmart平台提供数值控制器设备支持，实现了对各种
数值型控制参数的调节和管理。

支持的数值控制类型：
- 温度设定：空调、地暖等温度控制
- 亮度调节：可调光LED灯亮度控制
- 音量控制：音响设备音量调节
- 参数设定：各种设备的数值参数配置

技术特性：
- 灵活的数值范围和步长配置
- 多种数值转换模式
- 支持滑块和数字输入模式
- 实时数值同步和更新
"""

import logging
from typing import Any

from homeassistant.components.number import NumberEntity, NumberDeviceClass, NumberMode
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core.const import (
    # 核心常量
    HUB_ID_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_NAME_KEY,
    DEVICE_DATA_KEY,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
    # 数值平台相关
    NUMBER_MIN_VALUE,
    NUMBER_MAX_VALUE,
    NUMBER_STEP,
)
from .core.command_dispatch import async_send_io_command_with_value
from .core.data.processors import process_io_data
from .core.entity import LifeSmartEntity
from .core.error_handling import log_device_unavailable
from .core.helpers import generate_unique_id
from .core.hub import LifeSmartConfigEntry
from .core.platform.platform_detection import get_device_platform_mapping
from .core.resolver import get_device_resolver

_LOGGER = logging.getLogger(__name__)


def _get_number_mapping(source_mapping: dict | None) -> dict:
    """只从当前 Gen2 source mapping 返回 number IO 配置。"""
    if not isinstance(source_mapping, dict):
        return {}

    platforms = source_mapping.get("platforms")
    if isinstance(platforms, dict):
        number_platform = platforms.get("number")
        if isinstance(number_platform, dict):
            io_configs = number_platform.get("io_configs")
            if isinstance(io_configs, dict):
                return io_configs

    return {}


def _get_number_platform_config(device: dict[str, Any]) -> dict[str, Any]:
    """返回当前设备已解析的 Gen2 原生 number 平台 IO 配置。"""
    resolver = get_device_resolver()
    platform_config = resolver.get_platform_config(device, "number")
    if isinstance(platform_config, dict):
        return platform_config
    return {}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LifeSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """
    从配置条目设置 LifeSmart 数值控制器。
    """
    hub = config_entry.runtime_data
    exclude_devices, exclude_hubs = hub.get_exclude_config()

    numbers = []
    for device in hub.get_devices():
        if (
            device[DEVICE_ID_KEY] in exclude_devices
            or device[HUB_ID_KEY] in exclude_hubs
        ):
            continue

        device_type = device.get(DEVICE_TYPE_KEY)
        if not device_type:
            continue

        # 检查是否支持数值平台
        platform_mapping = get_device_platform_mapping(device)
        if "number" not in platform_mapping:
            continue

        number_subdevices = platform_mapping.get("number", [])
        if not number_subdevices:
            continue

        number_mapping = _get_number_platform_config(device)
        if not number_mapping:
            _LOGGER.warning(
                "Skipping number setup for %s: no resolved Gen2 number platform config",
                device.get(DEVICE_NAME_KEY),
            )
            continue

        # 为每个支持的数值控制器创建实体
        for number_key in number_subdevices:
            number_cfg = number_mapping.get(number_key)
            if not isinstance(number_cfg, dict):
                continue

            if number_cfg.get("enabled", True):
                number = LifeSmartNumber(
                    device,
                    number_key,
                    number_cfg,
                    hub.get_client(),
                    config_entry.entry_id,
                )
                numbers.append(number)
                _LOGGER.debug(
                    "Added number %s for device %s",
                    number_key,
                    device.get(DEVICE_NAME_KEY),
                )

    if numbers:
        async_add_entities(numbers)
        _LOGGER.info("Added %d LifeSmart numbers", len(numbers))


class LifeSmartNumber(LifeSmartEntity, NumberEntity):
    """
    LifeSmart 数值控制器实现类。
    """

    def __init__(
        self,
        device: dict,
        sub_key: str,
        number_config: dict,
        client,
        entry_id: str,
    ) -> None:
        """
        初始化数值实体。

        Args:
            device: 原始设备数据字典（保存在基类 _raw_device）
            sub_key: IO 口键名
            number_config: 该 IO 口的 number 平台配置
            client: LifeSmart 客户端实例
            entry_id: 配置条目 ID，全局刷新时据此读取 hub 当前设备表
        """
        super().__init__(device, client)
        self._sub_key = sub_key
        self._entry_id = entry_id
        self._number_config = number_config
        # 本 IO 口最新的原始数据（type、val 等），写入时按它判定当前状态
        self._io_data = (device.get(DEVICE_DATA_KEY) or {}).get(sub_key)

        self._attr_unique_id = generate_unique_id(
            self.devtype,
            self.agt,
            self.me,
            sub_key,
        )
        number_name = self._number_config.get("name") or self._number_config.get(
            "description", sub_key
        )
        self._attr_name = f"{self._device_name} {number_name}"

        # 从配置获取数值范围和步长
        self._attr_native_min_value = number_config.get(
            "min_value", number_config.get("min", NUMBER_MIN_VALUE)
        )
        self._attr_native_max_value = number_config.get(
            "max_value", number_config.get("max", NUMBER_MAX_VALUE)
        )
        self._attr_native_step = number_config.get("step", NUMBER_STEP)

        # 设置数值模式
        mode = number_config.get("mode", "slider")
        try:
            self._attr_mode = NumberMode(mode)
        except ValueError:
            self._attr_mode = NumberMode.SLIDER
            _LOGGER.warning("Invalid number mode: %s", mode)

        # 设置设备类别
        device_class = number_config.get("device_class")
        if device_class:
            try:
                self._attr_device_class = NumberDeviceClass(device_class)
            except ValueError:
                _LOGGER.warning("Invalid number device class: %s", device_class)

        # 设置单位
        self._attr_native_unit_of_measurement = number_config.get("unit_of_measurement")

        self._attr_native_value = None

    @property
    def unique_id(self) -> str:
        """
        返回数值控制器的唯一ID。

        Returns:
            基于设备和子设备信息的唯一标识符
        """
        return self._attr_unique_id

    @property
    def name(self) -> str:
        """
        返回数值实体的名称。

        Returns:
            组合设备名称和数值控制器名称的字符串
        """
        return self._attr_name

    @property
    def native_step(self) -> float | None:
        """返回 HA NumberEntity 原生步长配置。"""
        return self._attr_native_step

    @property
    def available(self) -> bool:
        """
        返回实体是否可用。

        Returns:
            如果设备有数据则返回True
        """
        return bool(self._raw_device.get(DEVICE_DATA_KEY, {}))

    async def async_set_native_value(self, value: float) -> None:
        """
        设置数值。
        """
        try:
            # 确保值在有效范围内
            value = max(self.native_min_value, min(self.native_max_value, value))

            # 根据配置转换值
            device_value = self._convert_to_device_value(value)
            command_name = self._get_set_command_name()

            await self._send_number_command(command_name, device_value)

            _LOGGER.debug(
                "Set number %s to %s (device value: %s, command: %s) on device %s",
                self._sub_key,
                value,
                device_value,
                command_name,
                self._raw_device.get(DEVICE_NAME_KEY),
            )

        except Exception as err:
            _LOGGER.error(
                "Failed to set number %s to %s on device %s: %s",
                self._sub_key,
                value,
                self._raw_device.get(DEVICE_NAME_KEY),
                err,
            )
            raise

    def _convert_to_device_value(self, ha_value: float) -> Any:
        """将HA值转换为设备值。

        配置声明 device_value_type: "int" 时，换算结果须为整数：整数值转为
        int 下发，非整数抛出 HomeAssistantError、不下发。未声明时行为不变。
        """
        conversion = self._number_config.get("conversion", "direct")

        if conversion == "percentage":
            # 转换为0-100的百分比
            device_value = int(
                (ha_value - self.native_min_value)
                / (self.native_max_value - self.native_min_value)
                * 100
            )
        elif conversion == "scale":
            # 使用自定义缩放因子
            scale = self._number_config.get("scale", 1)
            device_value = int(ha_value * scale)
        elif conversion == "inverse":
            # 反向值
            device_value = self.native_max_value - ha_value + self.native_min_value
        else:
            # 直接值
            device_value = ha_value

        return self._apply_device_value_type(device_value)

    def _apply_device_value_type(self, device_value: Any) -> Any:
        """按配置的 device_value_type 约束下发值类型。"""
        value_type = self._number_config.get("device_value_type")
        if value_type is None:
            return device_value

        if value_type != "int":
            raise HomeAssistantError(
                f"Unsupported device_value_type {value_type!r} for number "
                f"{self._sub_key} on device {self._raw_device.get('me', 'unknown')}"
            )

        try:
            is_integer = float(device_value).is_integer()
        except (TypeError, ValueError) as err:
            raise HomeAssistantError(
                f"Number {self._sub_key} value {device_value!r} is not numeric; "
                "device requires an integer"
            ) from err

        if not is_integer:
            raise HomeAssistantError(
                f"Number {self._sub_key} value {device_value!r} is not an integer; "
                "device requires an integer"
            )
        return int(device_value)

    def _convert_from_device_value(self, device_value: Any) -> float | None:
        """将设备值转换为HA值。"""
        if device_value is None:
            return None

        conversion = self._number_config.get("conversion", "direct")

        try:
            if conversion == "percentage":
                # 从0-100的百分比转换
                percentage = float(device_value)
                return self.native_min_value + (
                    percentage / 100 * (self.native_max_value - self.native_min_value)
                )
            elif conversion == "scale":
                # 使用自定义缩放因子
                scale = self._number_config.get("scale", 1)
                return float(device_value) / scale
            elif conversion == "inverse":
                # 反向值
                return (
                    self.native_max_value - float(device_value) + self.native_min_value
                )
            else:
                # 直接值
                return float(device_value)
        except (ValueError, TypeError):
            _LOGGER.warning(
                "Failed to convert device value %s for %s",
                device_value,
                self._sub_key,
            )
            return None

    def _get_set_command_name(self) -> str:
        """返回当前 number 实体配置的 Gen2 写入命令名。

        配置声明了 set_command_by_state 时，按本 IO 口当前上报状态选择命令；
        未声明时按固定顺序取第一个可写命令。
        """
        state_rule = self._number_config.get("set_command_by_state")
        if state_rule is not None:
            return self._get_state_based_command_name(state_rule)

        commands = self._number_config.get("commands") or {}
        if not isinstance(commands, dict):
            return "set_value"

        set_capable_command_names = (
            "set_value",
            "enable_and_set",
            "disable_and_set",
            "set_config",
            "set_sensitivity",
            "set_threshold",
            "set_brightness",
            "set_temperature",
            "set_position",
            "set",
        )
        for command_name in set_capable_command_names:
            command = commands.get(command_name)
            if isinstance(command, dict):
                return command_name

        for command_name, command in commands.items():
            if (
                isinstance(command_name, str)
                and "set" in command_name.lower()
                and isinstance(command, dict)
            ):
                return command_name

        return "set_value"

    def _get_state_based_command_name(self, state_rule: Any) -> str:
        """按本 IO 口当前上报状态从 set_command_by_state 中选出写入命令名。

        state_rule 形如 {"state_processor_type": str, "on": 命令名, "off": 命令名}：
        用 state_processor_type 处理当前 IO 数据得到布尔状态，真取 on、假取 off。
        当前 IO 数据缺 type 时状态未知，抛出 HomeAssistantError，不下发。
        """
        device_id = self._raw_device.get("me", "unknown")
        if not isinstance(state_rule, dict):
            raise HomeAssistantError(
                f"Invalid set_command_by_state for number {self._sub_key} "
                f"on device {device_id}: expected a dict"
            )

        processor_type = state_rule.get("state_processor_type")
        on_command = state_rule.get("on")
        off_command = state_rule.get("off")
        for field_name, field_value in (
            ("state_processor_type", processor_type),
            ("on", on_command),
            ("off", off_command),
        ):
            if not isinstance(field_value, str) or not field_value:
                raise HomeAssistantError(
                    f"Invalid set_command_by_state for number {self._sub_key} "
                    f"on device {device_id}: missing {field_name}"
                )

        io_data = self._io_data
        if not isinstance(io_data, dict) or io_data.get("type") is None:
            raise HomeAssistantError(
                f"Number {self._sub_key} on device {device_id} has no reported "
                "type; current state is unknown, command not sent"
            )

        is_on = process_io_data({"processor_type": processor_type}, io_data)
        return on_command if is_on else off_command

    async def _send_number_command(self, command_name: str, value: Any) -> None:
        """
        向数值控制器发送命令。
        """
        await async_send_io_command_with_value(
            self._client,
            self._raw_device,
            "number",
            self._sub_key,
            command_name,
            value,
        )

    def _apply_io_data(self, io_data: dict) -> None:
        """保存本 IO 口最新原始数据，并据此更新 HA 数值。"""
        self._io_data = io_data
        processed_value = process_io_data(self._number_config, io_data)
        self._attr_native_value = self._convert_from_device_value(processed_value)

    @callback
    def _handle_update(self, new_data: dict) -> None:
        """
        处理逐实体实时推送。

        载荷解析与 sensor、event 平台一致：有 msg 取 msg[sub_key]；有 sub_key
        键取该键；否则按平铺 IO 处理。取不到 IO 数据时不写状态。
        """
        if not new_data:
            return

        if "msg" in new_data and isinstance(new_data["msg"], dict):
            io_data = new_data["msg"].get(self._sub_key, {})
        elif self._sub_key in new_data:
            io_data = new_data[self._sub_key]
        else:
            io_data = new_data

        if not io_data:
            return

        self._apply_io_data(io_data)
        self.async_write_ha_state()

    @callback
    def _handle_global_refresh(self) -> None:
        """
        处理全局刷新：按 hub 当前设备表更新本实体。

        找不到当前设备时记录日志、不写状态；本 IO 口缺失时不写状态、
        不改可用性；否则更新设备数据与数值并写状态。
        """
        hub = self.hass.config_entries.async_get_known_entry(
            self._entry_id
        ).runtime_data
        current_device = next(
            (
                device
                for device in hub.get_devices()
                if device.get(HUB_ID_KEY) == self.agt
                and device.get(DEVICE_ID_KEY) == self.me
            ),
            None,
        )
        if current_device is None:
            log_device_unavailable(self.unique_id, "global refresh")
            return

        self._raw_device = current_device
        io_data = (current_device.get(DEVICE_DATA_KEY) or {}).get(self._sub_key)
        if io_data is None:
            return

        self._apply_io_data(io_data)
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """
        订阅逐实体实时推送与全局刷新。

        初始数值取自构造时的本 IO 口数据，不读 hub；实体加入后由 HA 写入首个状态。
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                LIFESMART_SIGNAL_UPDATE_ENTITY,
                self._handle_global_refresh,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{self._attr_unique_id}",
                self._handle_update,
            )
        )
        if self._io_data is not None:
            self._apply_io_data(self._io_data)
