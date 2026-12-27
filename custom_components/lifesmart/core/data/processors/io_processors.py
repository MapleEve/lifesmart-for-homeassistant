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

from .logic_processors import _coerce_optional_int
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
    实体状态由 lock_event 处理器给出：type 最低位为 1（PDF 第 50 页）、用户编号
    非 0 且方式不是 15，双开时看第一组；实机复位包 {"type": 1, "val": 0} 为关闭。
    unlocking_success PDF 没有定义，取实体打开且用户编号、方式同上有效。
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
        # 实机无告警时上报 type=0x1E，告警位只看 val，不按无效数据丢弃
        val = _coerce_optional_int(raw_data.get("val"))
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
    """最近一次开锁（HISLK）属性；没有可用的 val 时不给属性。

    HISLK 是常驻历史记录，不暴露 door_open，避免与实时门状态混淆。
    """

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        return {
            "unlocking_method": _unlock_method(val, 12),
            "unlocking_user": val & 0xFFF,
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


# ================= ZigBee 专用属性生成器 =================

# ZigBeeAPI PDF §2.5.1 (p37): ALM0001 电池电量类告警位定义 (ZCL 0x0001)
_ZIGBEE_ALM0001_BITS: dict[int, str] = {
    0: "battery_source_1_min_threshold",
    1: "battery_source_1_threshold_1",
    2: "battery_source_1_threshold_2",
    3: "battery_source_1_threshold_3",
    10: "battery_source_2_min_threshold",
    11: "battery_source_2_threshold_1",
    12: "battery_source_2_threshold_2",
    13: "battery_source_2_threshold_3",
    20: "battery_source_3_min_threshold",
    21: "battery_source_3_threshold_1",
    22: "battery_source_3_threshold_2",
    23: "battery_source_3_threshold_3",
    30: "mains_power_supply_lost",
}

# ZigBeeAPI PDF §2.5.2 (p37-38): ALM0009 门锁簇 0x0101 告警码
_ZIGBEE_ALM0009_DOORLOCK_CODES: dict[int, str] = {
    0x00: "Deadbolt Jammed",
    0x01: "Lock Reset to Factory Defaults",
    0x02: "Reserved",
    0x03: "RF Module Power Cycled",
    0x04: "Tamper Alarm - wrong code entry limit",
    0x05: "Tamper Alarm - front escutcheon removed from main",
    0x06: "Forced Door Open under Door Locked Condition",
}

# ZigBeeAPI PDF §2.5.3 (p38): ZigBee 门锁 ALM 告警位定义
_ZIGBEE_DOORLOCK_ALM_BITS: dict[int, str] = {
    0: "unknown_or_mfg_specific",
    1: "lock_failure_invalid_pin_or_id",
    2: "lock_failure_invalid_schedule",
    3: "unlock_failure_invalid_pin_or_id",
    4: "unlock_failure_invalid_schedule",
    5: "non_access_user_operational_event",
}

# ZigBeeAPI PDF §2.5.4 (p39): ZigBee 动态/门禁感应器 ALM 告警位定义 (IAS Zone)
_ZIGBEE_IAS_ALM_BITS: dict[int, str] = {
    0: "alarm1",
    1: "alarm2",
    2: "tamper",
    3: "low_battery",
    4: "supervision_reports",
    5: "restore_reports",
    6: "trouble",
    7: "ac_mains_fault",
    8: "test_mode",
    9: "battery_defect",
}

# ZigBeeAPI PDF §2.5.5 (p39-40): FUKI IO 门锁 ALM0FA0 状态与辅助事件定义
_ZIGBEE_ALM0FA0_LOCK_STATES: dict[int, str] = {
    0x01: "open",
    0x02: "keep",
    0x03: "close",
}
_ZIGBEE_ALM0FA0_DOOR_STATES: dict[int, str] = {
    0x01: "open",
    0x02: "close",
}
_ZIGBEE_ALM0FA0_BB_EVENTS: dict[int, str] = {
    0xF0: "oc_button",
    0xF1: "thumbturn",
    0xF2: "remote_control",
    0xF3: "remote_operation",
    0xF4: "main_sub_operation",
    0xF5: "auto_lock",
    0xF6: "keypad_touch_lock",
    0xF7: "auth_failure_alarm",
    0xF8: "clear_or_pry_alarm",
    0xF9: "low_voltage_alarm",
    0xFA: "unlock_failed",
    0xFB: "keep_failed",
    0xFC: "lock_failed",
    0xFE: "door_sensor_notification",
    0xFF: "status_query",
}

# ZigBeeAPI PDF §2.7.1.1 (p51): DoorLock Operation Event Sources
_ZIGBEE_LOCK_EVENT_SOURCES: dict[int, str] = {
    0x00: "Keypad",
    0x01: "RF",
    0x02: "Manual",
    0x03: "RFID",
    0xFF: "Indeterminate",
}

# ZigBeeAPI PDF §2.7.1.2 (p51-52): DoorLock Operation Event Codes
_ZIGBEE_LOCK_EVENT_CODES: dict[int, str] = {
    0x00: "UnknownOrMfgSpecific",
    0x01: "Lock",
    0x02: "Unlock",
    0x03: "LockFailureInvalidPINorID",
    0x04: "LockFailureInvalidSchedule",
    0x05: "UnlockFailureInvalidPINorID",
    0x06: "UnlockFailureInvalidSchedule",
    0x07: "OneTouchLock",
    0x08: "KeyLock",
    0x09: "KeyUnlock",
    0x0A: "AutoLock",
    0x0B: "ScheduleLock",
    0x0C: "ScheduleUnlock",
    0x0D: "Manual Lock (Key or Thumbturn)",
    0x0E: "Manual Unlock (Key or Thumbturn)",
    0x0F: "Non-Access User Operational Event",
}


class ZigBeeALMAttributeGenerator(AttributeGenerator):
    """ZigBee ALM 告警属性生成器（§2.5.3 p38 门锁 / §2.5.4 p39 感应器）。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        attr_config = io_config.get("attribute_config") or {}
        profile = attr_config.get("alm_profile", "ias_zone")
        bit_map = (
            _ZIGBEE_DOORLOCK_ALM_BITS
            if profile == "door_lock"
            else _ZIGBEE_IAS_ALM_BITS
        )
        attributes: dict[str, Any] = {
            "alm_profile": profile,
            "raw_val": val,
        }
        for bit, name in bit_map.items():
            attributes[name] = bool(val & (1 << bit))
        return attributes

    def get_generator_type(self) -> str:
        return "zigbee_alm_attributes"


class ZigBeeALM0001AttributeGenerator(AttributeGenerator):
    """ZigBee ALM0001 电池电量告警属性生成器（§2.5.1 p37）。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        attributes: dict[str, Any] = {"raw_val": val}
        for bit, name in _ZIGBEE_ALM0001_BITS.items():
            attributes[name] = bool(val & (1 << bit))
        return attributes

    def get_generator_type(self) -> str:
        return "zigbee_alm0001_attributes"


class ZigBeeALM0009AttributeGenerator(AttributeGenerator):
    """ZigBee ALM0009 专用告警属性生成器（§2.5.2 p37-38）。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        device_cluster = (val >> 8) & 0xFFFF
        alarm_code = val & 0xFF
        condition = (
            _ZIGBEE_ALM0009_DOORLOCK_CODES.get(alarm_code, "Unknown")
            if device_cluster == 0x0101
            else "Unknown"
        )
        return {
            "device_cluster": f"0x{device_cluster:04X}",
            "device_cluster_id": device_cluster,
            "alarm_code": alarm_code,
            "alarm_condition": condition,
            "raw_val": val,
        }

    def get_generator_type(self) -> str:
        return "zigbee_alm0009_attributes"


class ZigBeeALM0FA0AttributeGenerator(AttributeGenerator):
    """ZigBee FUKI IO 门锁 ALM0FA0 属性生成器（§2.5.5 p39-40）。"""

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        word = val & 0xFFFFFFFF
        xx = (word >> 24) & 0xFF
        yy = (word >> 16) & 0xFF
        aa = (word >> 8) & 0xFF
        bb = word & 0xFF
        attributes: dict[str, Any] = {
            "lock_state": _ZIGBEE_ALM0FA0_LOCK_STATES.get(xx, "unknown"),
            "door_state": _ZIGBEE_ALM0FA0_DOOR_STATES.get(yy, "unknown"),
            "raw_val": val,
        }
        if 0x00 <= aa <= 0x09:
            attributes["master_id"] = aa
            attributes["user_id"] = bb
        elif aa == 0xFF:
            attributes["aux_code"] = bb
            attributes["aux_event"] = _ZIGBEE_ALM0FA0_BB_EVENTS.get(bb, "unknown")
        return attributes

    def get_generator_type(self) -> str:
        return "zigbee_alm0fa0_attributes"


class ZigBeeDoorLockEventAttributeGenerator(AttributeGenerator):
    """ZigBee 门锁 EVTLO / HISLK 属性生成器（§1.3 p5-6，§2.7.1 p51-52）。

    val 为 4 字节 0xAABBCCCC：AA 为事件来源，BB 为事件码，CCCC 为 16 位用户编号。
    """

    def generate_attributes(
        self, io_config: dict[str, Any], raw_data: dict[str, Any], current_state: Any
    ) -> dict[str, Any]:
        val = _lock_val(raw_data)
        if val is None:
            return {}
        word = val & 0xFFFFFFFF
        source_code = (word >> 24) & 0xFF
        event_code = (word >> 16) & 0xFF
        user_id = word & 0xFFFF
        io_type = normalize_io_type(raw_data.get("type"))
        attributes: dict[str, Any] = {
            "event_source": _ZIGBEE_LOCK_EVENT_SOURCES.get(source_code, "Unknown"),
            "event_source_code": source_code,
            "event_code": event_code,
            "event_name": _ZIGBEE_LOCK_EVENT_CODES.get(event_code, "Unknown"),
            "user_id": user_id,
            "door_open": None if io_type is None else bool(io_type & 1),
            "raw_val": val,
        }
        if "valts" in raw_data:
            attributes["last_updated"] = _format_valts(raw_data.get("valts"))
        return attributes

    def get_generator_type(self) -> str:
        return "zigbee_door_lock_event_attributes"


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
            ZigBeeALMAttributeGenerator(),
            ZigBeeALM0001AttributeGenerator(),
            ZigBeeALM0009AttributeGenerator(),
            ZigBeeALM0FA0AttributeGenerator(),
            ZigBeeDoorLockEventAttributeGenerator(),
        ]

        for generator in generators:
            generator_type = generator.get_generator_type()
            self._generators[generator_type] = generator
            _LOGGER.debug(f"Registered O(1) attribute generator: {generator_type}")

    def get_generator(self, generator_type: str) -> Optional[AttributeGenerator]:
        """O(1)属性生成器获取"""
        return self._generators.get(generator_type)


# ================= O(1)统一处理接口 =================

# 全局注册表实例
_attribute_registry = AttributeGeneratorRegistry()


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


# ================= 导出接口 =================

__all__ = [
    "process_io_attributes",
    # 属性生成器系统
    "AttributeGenerator",
    "AttributeGeneratorRegistry",
]
