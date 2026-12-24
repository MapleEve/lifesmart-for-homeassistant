"""
LifeSmart O(1)配置驱动IO处理器 - 零硬编码纯新架构
由 @MapleEve 初始创建和维护

此模块实现完全基于配置驱动的IO处理架构：
- 零硬编码的设备类型判断
- 配置驱动的属性生成器系统
- O(1)复杂度的统一处理接口
- 基于processor_type的直接映射

核心架构原则：
- 所有逻辑通过配置驱动，不依赖硬编码判断
- 属性生成器注册表实现O(1)分配
- 统一的处理接口，零特殊case处理
"""

import datetime
from abc import ABC, abstractmethod
from typing import Any, Optional

from .logic_processors import (
    _coerce_optional_int,
    process_io_data,
    get_processor_registry,
)
from ...config.alm_config import ALM_BIT_CONFIG
from ...const import (
    UNLOCK_METHOD,
)
from ...log_redaction import get_logger
from ..conversion import is_invalid_io_type, normalize_io_type

_LOGGER = get_logger(__name__)


# ================= 配置驱动属性生成器 =================


class AttributeGenerator(ABC):
    """属性生成器基类 - 配置驱动架构"""

    @abstractmethod
    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成IO口属性"""
        pass

    @abstractmethod
    def get_generator_type(self) -> str:
        """获取生成器类型标识"""
        pass


class DefaultAttributeGenerator(AttributeGenerator):
    """显式空属性生成器 - 不暴露原始设备数据。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成空属性。"""
        return {}

    def get_generator_type(self) -> str:
        return "default"


class RawValueAttributeGenerator(AttributeGenerator):
    """原始字段属性生成器 - 仅按 Gen2 IO 配置显式保留底层字段。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成配置声明的原始字段属性。"""
        attr_config = io_config.get("attribute_config", {})
        raw_fields = attr_config.get("raw_fields", [])

        return {field: raw_data[field] for field in raw_fields if field in raw_data}

    def get_generator_type(self) -> str:
        return "raw_value_attributes"


class ValAboveAttributeGenerator(AttributeGenerator):
    """val 超过阈值的布尔属性；val 不是整数或数据无效时不给属性。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """按 attribute_config 的 attribute 与 threshold 生成属性。"""
        attr_config = io_config["attribute_config"]
        val = raw_data.get("val")
        io_type = normalize_io_type(raw_data.get("type"))
        if type(val) is not int or (
            io_type is not None and is_invalid_io_type(io_type)
        ):
            return {}
        return {attr_config["attribute"]: val > attr_config["threshold"]}

    def get_generator_type(self) -> str:
        return "val_above_attributes"


def _lock_val(raw_data: dict[str, Any]) -> int | None:
    """门锁 IO 的 val；不是数字或 type 是无效数据时为 None。"""
    io_type = normalize_io_type(raw_data.get("type"))
    if io_type is not None and is_invalid_io_type(io_type):
        return None
    return _coerce_optional_int(raw_data.get("val"))


def _unlock_method(val: int, shift: int) -> str:
    return UNLOCK_METHOD.get((val >> shift) & 0xF, "Unknown")


def _second_unlock(val: int) -> dict[str, Any]:
    """双开时的第二组用户与方式（bit16-31，PDF 第 50、52 页）；单开时高位为 0。"""
    if not (val >> 16) & 0xFFFF:
        return {}
    return {
        "second_unlocking_method": _unlock_method(val, 28),
        "second_unlocking_user": (val >> 16) & 0xFFF,
    }


def _format_valts(valts: Any) -> str:
    """毫秒时间戳的本地时间；取不到时与 main 一样按 0 处理。"""
    try:
        moment = datetime.datetime.fromtimestamp(valts / 1000)
    except (TypeError, ValueError, OverflowError, OSError):
        moment = datetime.datetime.fromtimestamp(0)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


class DoorLockAttributeGenerator(AttributeGenerator):
    """门锁实时开锁（EVTLO）属性。

    五个属性名与取值沿用 main，取不到 val 时按 0 处理；方式取 bit12-15。
    实体状态只看 type 最低位（PDF 第 50 页）；unlocking_success PDF 没有定义，
    沿用 main：打开、用户编号非 0 且方式不是 15，双开时看第一组。
    """

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成门锁事件属性"""
        val = _lock_val(raw_data) or 0

        # 从配置获取属性字段映射
        attr_config = io_config.get("attribute_config") or {}

        return {
            attr_config.get(
                "unlocking_method_field", "unlocking_method"
            ): _unlock_method(val, 12),
            attr_config.get("unlocking_user_field", "unlocking_user"): val & 0xFFF,
            attr_config.get("device_type_field", "device_type"): io_config.get(
                "device_type", "unknown"
            ),
            attr_config.get("unlocking_success_field", "unlocking_success"): (
                bool(current_state) and val & 0xFFF != 0 and (val >> 12) & 0xF != 15
            ),
            attr_config.get("last_updated_field", "last_updated"): _format_valts(
                raw_data.get("valts", 0)
            ),
            **_second_unlock(val),
        }

    def get_generator_type(self) -> str:
        return "door_lock_attributes"


class DoorLockAlarmAttributeGenerator(AttributeGenerator):
    """门锁告警（ALM）属性：main 的 alarm_type 加按位命名的告警（PDF 第 50 页）。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成门锁报警属性"""
        val = _lock_val(raw_data)
        attr_config = io_config.get("attribute_config") or {}
        attributes = {
            attr_config.get("alarm_type_field", "alarm_type"): raw_data.get("val", 0)
        }
        for bit, bit_config in ALM_BIT_CONFIG.items():
            attributes[bit_config["name"]] = (
                None if val is None else bool(val & (1 << bit))
            )
        return attributes

    def get_generator_type(self) -> str:
        return "door_lock_alarm_attributes"


class DoorLockHistoryAttributeGenerator(AttributeGenerator):
    """最近一次开锁（HISLK）属性；没有可用的 val 时不给属性。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        io_type = normalize_io_type(raw_data.get("type"))
        return {
            "unlocking_method": _unlock_method(val, 12),
            "unlocking_user": val & 0xFFF,
            "door_open": None if io_type is None else bool(io_type & 1),
            **_second_unlock(val),
        }

    def get_generator_type(self) -> str:
        return "door_lock_history_attributes"


# EVTOP 32 位记录的 type（PDF 第 50 页：0x40+(32-1)*2），最低位不表示长度
_RECORD_32BIT_TYPE = 0x40 + (32 - 1) * 2
_USER_ROLES = {0b11: "Admin", 0b01: "User", 0b00: "Deleted"}


class DoorLockRecordAttributeGenerator(AttributeGenerator):
    """操作记录（EVTOP）属性。

    只解码 32 位记录：1 字节记录类型、2 字节用户 id、1 字节用户标志。较短记录的
    长度写法 PDF 前后矛盾，只保留原始状态值。
    """

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        io_type = normalize_io_type(raw_data.get("type"))
        if val is None or io_type is None or io_type & ~1 != _RECORD_32BIT_TYPE:
            return {}
        word = val & 0xFFFFFFFF
        return {
            "record_type": word >> 24,
            "user_id": (word >> 8) & 0xFFFF,
            "user_role": _USER_ROLES.get(word & 0b11, "Unknown"),
        }

    def get_generator_type(self) -> str:
        return "door_lock_record_attributes"


class WaterSensorAttributeGenerator(AttributeGenerator):
    """水浸传感器属性生成器"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成水浸传感器属性"""
        val = raw_data.get("val")
        attr_config = io_config.get("attribute_config", {})

        return {
            attr_config.get("conductivity_level_field", "conductivity_level"): val,
            attr_config.get("water_detected_field", "water_detected"): (
                val != 0 if val is not None else None
            ),
        }

    def get_generator_type(self) -> str:
        return "water_sensor_attributes"


class BitmaskAlarmAttributeGenerator(AttributeGenerator):
    """位运算告警属性生成器"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        """生成位运算告警属性"""
        # 与状态处理器同样归一：非数字时各告警位为未知
        val = _coerce_optional_int(raw_data.get("val"))
        attr_config = io_config.get("attribute_config", {})

        # 可配置的位字段映射
        bit_mapping = attr_config.get(
            "bit_mapping",
            {
                "high_temp_protection": 0b1,
                "low_temp_protection": 0b10,
                "internal_sensor_fault": 0b100,
                "external_sensor_fault": 0b1000,
                "low_battery": 0b10000,
                "device_offline": 0b100000,
            },
        )

        attributes = {}
        for attr_name, bit_mask in bit_mapping.items():
            attributes[attr_name] = bool(val & bit_mask) if val is not None else None

        return attributes

    def get_generator_type(self) -> str:
        return "bitmask_alarm_attributes"


# ================= 属性生成器注册表 =================


class AttributeGeneratorRegistry:
    """O(1)属性生成器注册表"""

    def __init__(self):
        self._generators: dict[str, AttributeGenerator] = {}
        self._register_all_generators()

    def _register_all_generators(self):
        """预注册所有属性生成器"""
        generators = [
            DefaultAttributeGenerator(),
            RawValueAttributeGenerator(),
            ValAboveAttributeGenerator(),
            DoorLockAttributeGenerator(),
            DoorLockAlarmAttributeGenerator(),
            DoorLockHistoryAttributeGenerator(),
            DoorLockRecordAttributeGenerator(),
            WaterSensorAttributeGenerator(),
            BitmaskAlarmAttributeGenerator(),
        ]

        for generator in generators:
            generator_type = generator.get_generator_type()
            self._generators[generator_type] = generator
            _LOGGER.debug(f"Registered O(1) attribute generator: {generator_type}")

    def get_generator(self, generator_type: str) -> Optional[AttributeGenerator]:
        """O(1)属性生成器获取"""
        return self._generators.get(generator_type)

    def list_generators(self) -> dict[str, AttributeGenerator]:
        """获取所有已注册的生成器"""
        return dict(self._generators)


# ================= O(1)统一处理接口 =================

# 全局注册表实例
_attribute_registry = AttributeGeneratorRegistry()


def process_io_value(io_config: dict[str, Any], raw_data: dict[str, Any]) -> Any:
    """
    O(1)IO数值处理统一接口

    Args:
        io_config: IO口配置，包含processor_type字段
        raw_data: 原始数据

    Returns:
        处理后的值
    """
    return process_io_data(io_config, raw_data)


def process_io_attributes(
    io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
) -> dict[str, Any]:
    """
    O(1)IO属性处理统一接口 - 完全配置驱动，零硬编码

    Args:
        io_config: IO口配置，包含attribute_generator字段
        raw_data: 原始数据
        current_state: 当前状态值

    Returns:
        生成的属性字典
    """
    # 操作1: 获取属性生成器类型。未配置时没有属性可生成，直接返回空属性；
    # 已配置但未注册的生成器必须暴露为配置错误，不能静默改用默认生成器。
    generator_type = io_config.get("attribute_generator")
    if not generator_type:
        return {}

    # 操作2: O(1)获取属性生成器
    generator = _attribute_registry.get_generator(generator_type)
    if not generator:
        raise RuntimeError(f"Unknown attribute generator: {generator_type}")

    # 操作3: 生成属性
    try:
        attributes = generator.generate_attributes(io_config, raw_data, current_state)
        _LOGGER.debug(f"O(1) generated attributes with {generator_type}")
        return attributes

    except Exception as e:
        _LOGGER.error(
            "Error in O(1) attribute generator %s: %s",
            generator_type,
            e,
            exc_info=True,
        )
        raise


def _require_light_config_field(io_config: dict[str, Any], field: str) -> Any:
    """Return a required light-state config field or fail as config error."""
    if field not in io_config:
        raise RuntimeError(f"Missing light state processor config field: {field}")
    return io_config[field]


def _require_light_processor(
    io_config: dict[str, Any], field: str, fallback_field: str | None = None
) -> str:
    """Return a required light-state processor name or fail as config error."""
    processor = io_config.get(field)
    if processor:
        return processor

    if fallback_field:
        fallback_processor = io_config.get(fallback_field)
        if fallback_processor:
            return fallback_processor

    expected = f"{field} or {fallback_field}" if fallback_field else field
    raise RuntimeError(f"Missing light state processor config field: {expected}")


def process_light_state(
    io_config: dict[str, Any], raw_data: dict[str, Any]
) -> dict[str, Any]:
    """
    O(1)灯光状态处理统一接口 - 配置驱动实现

    Args:
        io_config: IO口配置
        raw_data: 原始数据

    Returns:
        包含灯光所有状态信息的字典
    """
    has_brightness = _require_light_config_field(io_config, "has_brightness")
    has_color = _require_light_config_field(io_config, "has_color")
    has_color_temp = _require_light_config_field(io_config, "has_color_temp")

    # 开关状态处理。switch_processor 必须显式配置，不再合成
    # type_bit_0_switch 默认值，也不从 processor_type 隐式复用。
    switch_config = io_config.copy()
    switch_config["processor_type"] = _require_light_processor(
        io_config, "switch_processor"
    )
    is_on = process_io_data(switch_config, raw_data)

    result = {
        "is_on": is_on,
        "brightness": None,
        "rgb_color": None,
        "rgbw_color": None,
        "color_temp": None,
        "effect": None,
    }

    # 亮度处理 - 配置驱动
    if has_brightness:
        brightness_config = io_config.copy()
        brightness_config["processor_type"] = _require_light_processor(
            io_config, "brightness_processor"
        )
        brightness = process_io_data(brightness_config, raw_data)
        result["brightness"] = brightness if is_on else 0

    # 颜色处理 - 配置驱动
    if has_color:
        color_config = io_config.copy()
        color_config["processor_type"] = _require_light_processor(
            io_config, "color_processor"
        )
        color_result = process_io_data(color_config, raw_data)

        if isinstance(color_result, dict):
            result["rgb_color"] = color_result.get("rgb")
            result["rgbw_color"] = color_result.get("rgbw")
            if color_result.get("is_dynamic"):
                result["effect"] = io_config.get("dynamic_effect_name", "dynamic")

    # 色温处理 - 配置驱动
    if has_color_temp:
        temp_config = io_config.copy()
        temp_config["processor_type"] = _require_light_processor(
            io_config, "temp_processor"
        )
        result["color_temp"] = process_io_data(temp_config, raw_data)

    return result


def get_friendly_value(io_config: dict[str, Any], raw_data: dict[str, Any]) -> Any:
    """
    O(1)获取友好值统一接口 - 与process_io_value等效
    """
    return process_io_value(io_config, raw_data)


class EnhancedIOProcessor:
    """增强的IO状态处理器 - O(1)纯新架构实现"""

    def __init__(self):
        """初始化处理器 - 使用全局注册表"""
        self._processor_registry = get_processor_registry()
        self._attribute_registry = _attribute_registry

    def process_io_value(
        self, io_config: dict[str, Any], raw_data: dict[str, Any]
    ) -> Any:
        """处理IO口数据值 - O(1)实现"""
        return process_io_value(io_config, raw_data)

    def get_enhanced_value(
        self, io_config: dict[str, Any], raw_data: dict[str, Any]
    ) -> Any:
        """获取增强转换值 - O(1)实现"""
        return process_io_value(io_config, raw_data)


def get_attribute_generator_registry() -> AttributeGeneratorRegistry:
    """获取属性生成器注册表实例"""
    return _attribute_registry


# 创建全局实例
enhanced_io_processor = EnhancedIOProcessor()


# ================= 导出接口 =================

__all__ = [
    # O(1)统一接口
    "process_io_value",
    "process_io_attributes",
    "process_light_state",
    "get_friendly_value",
    # 增强处理器类
    "EnhancedIOProcessor",
    "enhanced_io_processor",
    # 属性生成器系统
    "get_attribute_generator_registry",
    "AttributeGenerator",
    "AttributeGeneratorRegistry",
]
