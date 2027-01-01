"""
LifeSmart O(1)直接映射处理器
由 @MapleEve 初始创建和维护

此模块实现真正的O(1)复杂度IO处理架构：
- 零字符串匹配的直接处理器映射
- 预注册的处理器注册表实现O(1)查找
- 纯计算逻辑，移除所有can_handle判断逻辑
- 配置驱动的处理器分配机制

核心性能目标：
- 每次IO处理 ≤ 4次操作
- O(1)复杂度处理器分配
- 零硬编码设备逻辑
"""

import math
import struct
from abc import ABC, abstractmethod
from typing import Any, Optional

from ...log_redaction import get_logger
from ..conversion import (
    convert_ieee754_float,
    get_io_friendly_val,
    get_io_friendly_val_spec,
    is_ieee754_float_type,
    is_invalid_io_type,
    normalize_io_type,
)

_LOGGER = get_logger(__name__)


def _coerce_optional_int(raw_value: Any) -> int | None:
    """Convert a present raw IO value to int without fabricating missing/invalid 0."""
    if raw_value is None:
        return None
    try:
        return int(raw_value)
    except (TypeError, ValueError, OverflowError):
        return None


def _finite_v(raw_io: dict[str, Any]) -> float | None:
    """取 IO 数据里的实际值 v；缺失、bool、非数值或非有限值返回 None。"""
    friendly_value = raw_io.get("v")
    if friendly_value is None or isinstance(friendly_value, bool):
        return None
    try:
        parsed = float(friendly_value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


class DirectProcessor(ABC):
    """直接处理器基类 - 零字符串匹配架构"""

    # 为 True 时 type 是无效数据码也照常处理 val（仅位掩码告警使用）
    allow_invalid_io_type: bool = False

    @abstractmethod
    def process_value(self, raw_value: Any, type_value: int = 0) -> Any:
        """处理原始值并返回处理后的值 - 纯计算逻辑"""
        pass

    @abstractmethod
    def get_processor_type(self) -> str:
        """获取处理器类型标识"""
        pass


# ================= 基础数据处理器 =================


class TypeBit0Processor(DirectProcessor):
    """type&1开关逻辑处理器 - O(1)实现

    开关状态只由 type 的 bit0 决定；type 缺失时状态未知，不能当作关闭。
    """

    requires_type = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool:
        """解析开关状态: type&1==1 表示开启"""
        return bool(type_value & 1)

    def get_processor_type(self) -> str:
        return "type_bit_0_switch"


class TypeBit0GatedValueProcessor(DirectProcessor):
    """type&1 门控取值处理器：仅 type&1==1 时 val 才有效，否则为 None"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> Any:
        """type 为 int 且 type&1==1 时返回 val，否则返回 None"""
        if type(type_value) is int and (type_value & 1) == 1:
            return raw_value
        return None

    def get_processor_type(self) -> str:
        return "type_bit_0_gated_value"


class RGBWProcessor(DirectProcessor):
    """RGBW颜色处理器 - O(1)实现"""

    def process_value(
        self, raw_value: Any, type_value: int = 0
    ) -> dict[str, Any] | None:
        """解析RGBW位值"""
        if raw_value is None:
            return None
        try:
            val = int(raw_value)
        except (TypeError, ValueError):
            return None
        return {
            "blue": val & 0xFF,  # bit0-7
            "green": (val >> 8) & 0xFF,  # bit8-15
            "red": (val >> 16) & 0xFF,  # bit16-23
            "white": (val >> 24) & 0xFF,  # bit24-31
            "is_dynamic": (val >> 24) & 0xFF > 0,
            "brightness": (
                max(val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF)
                if (val >> 24) & 0xFF == 0
                else 255
            ),
            "state": bool(type_value & 1),
        }

    def get_processor_type(self) -> str:
        return "rgbw_color"


class HVACModeProcessor(DirectProcessor):
    """HVAC模式处理器 - O(1)实现"""

    # 静态模式映射表
    _MODE_MAPPING = {
        1: "auto",
        2: "fan_only",
        3: "cool",
        4: "heat",
        5: "dry",
        6: "heat",
        7: "heat",
        8: "heat_cool",
    }

    def process_value(self, raw_value: Any, type_value: int = 0) -> str | None:
        """解析HVAC模式值"""
        if raw_value is None:
            return None
        try:
            val = int(raw_value)
        except (TypeError, ValueError):
            return None
        return self._MODE_MAPPING.get(val, "unknown")

    def get_processor_type(self) -> str:
        return "hvac_mode"


class TemperatureProcessor(DirectProcessor):
    """温度值处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> float | None:
        """处理温度值 - 支持结构化和直接值"""
        if raw_value is None:
            return None

        # 处理结构化温度数据
        if isinstance(raw_value, dict):
            temp_raw = (
                raw_value.get("v")
                if raw_value.get("v") is not None
                else raw_value.get("val")
            )
        else:
            temp_raw = raw_value

        if temp_raw is None:
            return None
        try:
            temp_raw = int(temp_raw)
        except (TypeError, ValueError):
            return None
        return float(temp_raw) / 10.0  # 默认除以10处理

    def get_processor_type(self) -> str:
        return "temperature"


class DirectValueProcessor(DirectProcessor):
    """直接值处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> Any:
        """直接返回val或v字段的值"""
        if isinstance(raw_value, dict):
            return (
                raw_value.get("v")
                if raw_value.get("v") is not None
                else raw_value.get("val")
            )
        return raw_value

    def get_processor_type(self) -> str:
        return "direct_value"


class IEEE754FloatProcessor(DirectProcessor):
    """IEEE754浮点数处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> float | None:
        """处理IEEE754浮点数转换"""
        try:
            if isinstance(raw_value, dict):
                raw_value = raw_value.get("val")
            return struct.unpack("!f", struct.pack("!i", int(raw_value)))[0]
        except (TypeError, ValueError, struct.error):
            return None

    def get_processor_type(self) -> str:
        return "ieee754_float"


class ScaledValueProcessor(DirectProcessor):
    """设备表写明固定倍数的数值：优先取 ``v``，没有 ``v`` 时 ``val`` 除以倍数。

    倍数以设备表为准，不看 type 的精度位（实机上温湿度的 type 是 95，附录 3.5.1
    的通用算法对它不做缩放）。``val`` 大于 0x7FFF 时按附录（v2.33 第 91 页）减 0x10000。
    type 是 IEEE 754 浮点时 ``val`` 是浮点数的位布局而不是放大后的整数，按附录 3.4
    （v2.33 第 87 页）解码。无效数据返回 None。
    """

    use_raw_data = True
    divisor: float

    def process_value(self, raw_value: Any, type_value: int = 0) -> float | None:
        if not isinstance(raw_value, dict):
            return None
        friendly_value = _finite_v(raw_value)
        if friendly_value is not None:
            return friendly_value

        raw_val = raw_value.get("val")
        if raw_val is None or isinstance(raw_val, bool):
            return None
        raw_type = raw_value.get("type")
        if isinstance(raw_type, int) and not isinstance(raw_type, bool):
            if is_invalid_io_type(raw_type):
                return None
            if is_ieee754_float_type(raw_type):
                decoded = get_io_friendly_val(raw_type, raw_val)
                if decoded is None or not math.isfinite(decoded):
                    return None
                return decoded
        try:
            number = float(raw_val)
        except (TypeError, ValueError, OverflowError):
            return None
        if number > 0x7FFF:
            number -= 0x10000
        return number / self.divisor


class ValDiv10Processor(ScaledValueProcessor):
    """设备表写明 ``val`` 是实际值的 10 倍。"""

    divisor = 10.0

    def get_processor_type(self) -> str:
        return "val_div_10"


class ValDiv1000Processor(ScaledValueProcessor):
    """设备表写明 ``val`` 是实际值的 1000 倍。"""

    divisor = 1000.0

    def get_processor_type(self) -> str:
        return "val_div_1000"


class BatteryPercentageProcessor(DirectProcessor):
    """电量百分比：只取 ``v``，没有 ``v`` 时为未知。

    设备表写明电量口的 ``val`` 是原始电压值，只有 ``v`` 是剩余电量百分比，且没有
    给出换算公式（例如第 36-38 页），所以不适用附录 3.5.1「换算不出取 val」。
    门锁 BAT 的 ``val`` 本身就是百分比（第 49、51 页），不使用本处理器。
    """

    use_raw_data = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> float | None:
        return _finite_v(raw_value) if isinstance(raw_value, dict) else None

    def get_processor_type(self) -> str:
        return "battery_percentage"


class FriendlyValueProcessor(DirectProcessor):
    """按规格基线附录 3.5.1 取 IO 实际值：优先 ``v``，缺 ``v`` 按附录换算，
    换算不出取 ``val``（``if (not IO.v) then IO.v = IO_VAL``）；无效数据为 None。"""

    use_raw_data = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> Any:
        if not isinstance(raw_value, dict):
            return None

        # 附录：IO 数据存在实际值 IO.v 时不需要手动转换（v=0 也算存在）
        friendly_value = raw_value.get("v")
        if isinstance(friendly_value, bool):
            return None
        if friendly_value is not None:
            try:
                parsed = float(friendly_value)
            except (TypeError, ValueError, OverflowError):
                pass
            else:
                return parsed if math.isfinite(parsed) else None

        raw_val = raw_value.get("val")
        if raw_val is None:
            return None

        # 附录：IO.v = getIoFriendVal(IO_TYPE, IO_VAL)；非法时 IO.v = IO_VAL
        raw_type = raw_value.get("type")
        if isinstance(raw_type, int) and not isinstance(raw_type, bool):
            # 第 86 页：无效数据的 VAL 长度为 0，没有 val 可以退回
            if is_invalid_io_type(raw_type):
                return None
            if not isinstance(raw_val, int) or isinstance(raw_val, bool):
                return raw_val
            converted = get_io_friendly_val(raw_type, raw_val)
            if converted is not None:
                return converted
        return raw_val

    def get_processor_type(self) -> str:
        return "friendly_value"


class IEEE754OrFriendlyProcessor(DirectProcessor):
    """设备表写明 ``val`` 是 IEEE 754 位布局的口（2.1.2、2.10.3、2.10.4）。

    第 7 页等：``v值可以直接使用，若不存在v值，则需要手动转换``。没有 ``v`` 时：
    type 是浮点类型或缺失，按设备表以 IEEE 754 解码；type 是其他类型，``val`` 不是
    浮点数（第 84 页「只有满足下面条件的IO数据其值IO_VAL才是浮点类型数据」），按
    附录 3.5.1 换算。无效数据与 NaN/Inf 返回 None。
    """

    use_raw_data = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> float | None:
        if not isinstance(raw_value, dict):
            return None

        friendly_value = raw_value.get("v")
        if isinstance(friendly_value, bool):
            return None
        if friendly_value is not None:
            try:
                parsed = float(friendly_value)
            except (TypeError, ValueError, OverflowError):
                pass
            else:
                return parsed if math.isfinite(parsed) else None

        raw_val = raw_value.get("val")
        if not isinstance(raw_val, int) or isinstance(raw_val, bool):
            return None
        raw_type = raw_value.get("type")
        decoded: float | None
        if isinstance(raw_type, int) and not isinstance(raw_type, bool):
            # 浮点与非浮点类型都由附录换算区分；无效数据得到 None
            decoded = get_io_friendly_val(raw_type, raw_val)
        else:
            try:
                decoded = convert_ieee754_float(raw_val)
            except (TypeError, ValueError, struct.error):
                return None
        if decoded is None or not math.isfinite(decoded):
            return None
        return decoded

    def get_processor_type(self) -> str:
        return "ieee754_or_friendly"


class VFieldProcessor(DirectProcessor):
    """按规格基线附录 3.5.1 取 IO 实际值：优先 v，缺 v 按附录换算，换算不出取 val。

    附录 3.5.1 伪代码：IO 存在实际值 IO.v 时不需要转换；不存在时
    ``IO.v = getIoFriendVal(IO_TYPE, IO_VAL)``，换算结果非法时 ``IO.v = IO_VAL``。

    - type 从 IO dict 自身的 ``type`` 取，不使用 ``type_value`` 参数
      （``process_io_data`` 传入的 ``type_value`` 会把缺 type 变成 0）。
    - 缺 type、或 type/val 不是 int（val 为浮点、字符串等）时视为无法换算，
      原样返回 val，不做截断或字符串转数。
    - type 是无效数据（第 86 页，VAL 长度为 0）时没有 val 可以退回，返回 None。
    - 设备表写明固定倍数的口用 ``val_div_10``/``val_div_1000``，``val`` 是原始电压的
      电量口用 ``battery_percentage``，都不使用本处理器。
    - v 存在但不能转成数值时，记 debug 日志并按 v 不存在处理。
    """

    use_raw_data = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> Any:
        if not isinstance(raw_value, dict):
            return None

        # 附录：IO 数据存在实际值 IO.v 时不需要手动转换（v=0 也算存在）
        friendly_value = raw_value.get("v")
        if friendly_value is not None:
            try:
                return float(friendly_value)
            except (TypeError, ValueError, OverflowError):
                _LOGGER.debug(
                    "v_field: non-numeric v %r, falling back to val conversion",
                    friendly_value,
                )

        raw_val = raw_value.get("val")
        if raw_val is None:
            return None

        # 缺 type 视为无法换算，直接取 val
        raw_type = raw_value.get("type")
        if raw_type is None:
            return raw_val

        # 附录：IO.v = getIoFriendVal(IO_TYPE, IO_VAL)；非法时 IO.v = IO_VAL
        if isinstance(raw_type, int) and not isinstance(raw_type, bool):
            if is_invalid_io_type(raw_type):
                return None
            if not isinstance(raw_val, int) or isinstance(raw_val, bool):
                return raw_val
            converted = get_io_friendly_val_spec(raw_type, raw_val)
            if converted is not None:
                return converted
        return raw_val

    def get_processor_type(self) -> str:
        return "v_field"


# ================= 专用业务逻辑处理器 =================


class LockEventProcessor(DirectProcessor):
    """门锁事件处理器 - O(1)实现

    开锁为 on 需同时满足：type 最低位为 1、val 非 0、用户编号（bit0-11）非 0、
    开锁方式（bit12-15）不是 15。双开时高 16 位非零，方式只看第一组，必须按
    0xF 掩码取。实机 SL_LK_YL 开锁约 21 秒后推送 {"type": 1, "val": 0} 复位。
    缺 type 或 val 时状态未知，不能当作关闭。
    """

    requires_type = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """处理门锁事件逻辑"""
        if isinstance(raw_value, bool):
            return None
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        unlock_user = val & 0xFFF
        unlock_method = (val >> 12) & 0xF
        return (
            val != 0
            and (type_value & 0x01) == 1
            and unlock_user != 0
            and unlock_method != 15
        )

    def get_processor_type(self) -> str:
        return "lock_event"


class EVTLOProcessor(DirectProcessor):
    """EVTLO锁设备事件处理器 - 实用版本

    处理EVTLO格式的锁设备数据，提取用户ID、解锁方法和状态信息。
    适合家用规模的简化实现，无需过度优化。
    """

    def process_value(self, raw_value: Any, type_value: int = 0) -> dict | None:
        """处理EVTLO锁设备数据

        Args:
            raw_value: 原始数值，通常是32位整数
            type_value: 类型值（可选）

        Returns:
            包含解析后锁设备信息的字典
        """
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None

        if val == 0:
            return {
                "user_id": 0,
                "unlock_method": 0,
                "lock_status": "unknown",
                "event_type": "none",
                "is_valid": False,
            }

        # 基础位运算提取 - 简单实用版本
        user_id = val & 0xFFF  # 12位用户ID (0-4095)
        unlock_method_id = (val >> 12) & 0xF  # 4位解锁方法 (0-15)
        status_flags = (val >> 16) & 0xFFFF  # 16位状态标志

        # 解锁方法映射 - PDF v2.32 第 50 页
        unlock_methods = {
            0: "unknown",
            1: "password",
            2: "fingerprint",
            3: "nfc",
            4: "key",
            5: "remote",
            6: "one_touch",
            7: "app",
            8: "bluetooth",
            9: "manual",
            15: "error",
        }

        # 状态判断 - 简化版本
        unlock_method = unlock_methods.get(unlock_method_id, "unknown")
        is_unlock_event = unlock_method_id != 15 and user_id > 0

        return {
            "user_id": user_id,
            "unlock_method": unlock_method,
            "unlock_method_id": unlock_method_id,
            "lock_status": "unlocked" if is_unlock_event else "locked",
            "event_type": "unlock" if is_unlock_event else "status",
            "status_flags": status_flags,
            "raw_value": val,
            "is_valid": val != 0,
        }

    def get_processor_type(self) -> str:
        return "evtlo_lock"


class DoorWindowSensorProcessor(DirectProcessor):
    """门窗感应器处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """处理门窗感应器逻辑"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        return val == 0  # 门窗传感器的G口逻辑

    def get_processor_type(self) -> str:
        return "door_window_sensor"


class MotionSensorProcessor(DirectProcessor):
    """动态感应器处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """处理动态感应器逻辑"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        return val != 0

    def get_processor_type(self) -> str:
        return "motion_sensor"


class SecurityAlarmProcessor(DirectProcessor):
    """安防报警处理器 - O(1)实现"""

    # 实机门锁 ALM、阀门 P5 未初始化或无告警时上报 type=0x1E，val 仍然有效
    allow_invalid_io_type = True

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """处理安防报警逻辑"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        return val > 0

    def get_processor_type(self) -> str:
        return "security_alarm"


class BitmaskAlarmValueProcessor(DirectValueProcessor):
    """位掩码告警的原始值处理器：取值同 direct_value，但放行无效数据 type 码。"""

    allow_invalid_io_type = True

    def get_processor_type(self) -> str:
        return "bitmask_alarm_value"


class WaterLeakSensorProcessor(DirectProcessor):
    """水浸传感器处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """处理水浸传感器逻辑"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        return val != 0

    def get_processor_type(self) -> str:
        return "water_leak_sensor"


class BitmaskAlarmProcessor(DirectProcessor):
    """位运算告警处理器 - O(1)实现"""

    def process_value(
        self, raw_value: Any, type_value: int = 0
    ) -> dict[str, bool] | None:
        """处理位运算告警"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        return {
            "high_temp_protection": bool(val & 0b1),
            "low_temp_protection": bool(val & 0b10),
            "internal_sensor_fault": bool(val & 0b100),
            "external_sensor_fault": bool(val & 0b1000),
            "low_battery": bool(val & 0b10000),
            "device_offline": bool(val & 0b100000),
            "alarm_active": val > 0,
        }

    def get_processor_type(self) -> str:
        return "bitmask_alarm"


class BitmaskConfigProcessor(DirectProcessor):
    """位掩码配置处理器 - O(1)实现"""

    def process_value(
        self, raw_value: Any, type_value: int = 0
    ) -> dict[str, Any] | None:
        """解析位掩码配置"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        config = {}

        # 解析每4位对应一个按键的配置（P1-P6）
        for i in range(6):
            bit_value = (val >> (i * 4)) & 0xF
            port_name = f"P{i + 1}"

            if bit_value == 0:
                config[port_name] = {"mode": "auto_reset", "delay": 5}
            elif 1 <= bit_value <= 3:
                config[port_name] = {"mode": "relay", "relay_id": f"L{bit_value}"}
            elif 4 <= bit_value <= 14:
                delay = 5 + (bit_value - 3) * 15
                config[port_name] = {"mode": "auto_reset", "delay": delay}
            elif bit_value == 15:
                config[port_name] = {"mode": "general_switch", "delay": 0}

        return config

    def get_processor_type(self) -> str:
        return "bitmask_config"


class CoverPositionProcessor(DirectProcessor):
    """窗帘位置处理器 - O(1)实现"""

    def process_value(
        self, raw_value: Any, type_value: int = 0
    ) -> dict[str, Any] | None:
        """处理窗帘位置和移动状态"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None

        # 解析val值的位信息
        position = val & 0x7F  # 低7位为位置（0-100）
        is_opening_direction = (val & 0x80) == 0  # 最高位为方向（0=开，1=关）
        is_moving = bool(type_value & 1)  # type最低位表示是否移动

        return {
            "position": position,
            "is_moving": is_moving,
            "is_opening": is_moving and is_opening_direction,
            "is_closing": is_moving and not is_opening_direction,
        }

    def get_processor_type(self) -> str:
        return "cover_position"


class DooyaCoverPositionProcessor(DirectProcessor):
    """DOOYA窗帘位置处理器 - 官方规格中高位1表示开启方向。"""

    def process_value(
        self, raw_value: Any, type_value: int = 0
    ) -> dict[str, Any] | None:
        """处理SL_DOOYA窗帘位置和移动状态。"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        position = val & 0x7F
        is_opening_direction = bool(val & 0x80)
        is_moving = bool(type_value & 1)

        return {
            "position": position,
            "is_moving": is_moving,
            "is_opening": is_moving and is_opening_direction,
            "is_closing": is_moving and not is_opening_direction,
        }

    def get_processor_type(self) -> str:
        return "dooya_cover_position"


class CoverDirectionProcessor(DirectProcessor):
    """窗帘方向处理器 - O(1)实现"""

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """处理窗帘移动方向"""
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        # val的最高位表示方向：0=开启方向，1=关闭方向
        return (val & 0x80) == 0

    def get_processor_type(self) -> str:
        return "cover_direction"


# ================= ZigBee 专用处理器 =================

# ZigBeeAPI PDF §1.3 (p7): WW 16 位色温 0（最暖）~ 65535（最冷），对应 HA 2700K ~ 6500K
_ZIGBEE_WW_MIN_KELVIN = 2700
_ZIGBEE_WW_MAX_KELVIN = 6500
_ZIGBEE_WW_MAX_RAW = 0xFFFF

# ZigBeeAPI PDF §2.5.5 (p40): ALM0FA0 当 Byte(AA)==0xFF 时代表告警/失败的 BB 码
_ZIGBEE_ALM0FA0_ALARM_CODES = frozenset({0xF7, 0xF8, 0xF9, 0xFA, 0xFB, 0xFC})


class ColorTemp16BitProcessor(DirectProcessor):
    """ZigBee WW 16 位色温处理器（ZigBeeAPI PDF §1.3 p7）。

    val 有效范围为 0~65535：值越小越暖（2700K），值越大越冷（6500K）。
    非整数、bool 或超出 16 位无符号范围时返回 None。
    """

    def process_value(self, raw_value: Any, type_value: int = 0) -> int | None:
        """将 16 位色温原始值换算为开尔文色温 [2700, 6500]。"""
        if raw_value is None or isinstance(raw_value, bool):
            return None
        val = _coerce_optional_int(raw_value)
        if val is None or not 0 <= val <= _ZIGBEE_WW_MAX_RAW:
            return None
        span = _ZIGBEE_WW_MAX_KELVIN - _ZIGBEE_WW_MIN_KELVIN
        return round(_ZIGBEE_WW_MIN_KELVIN + val * span / _ZIGBEE_WW_MAX_RAW)

    def get_processor_type(self) -> str:
        return "color_temp_16bit"


class ZigBeeALM0FA0Processor(DirectProcessor):
    """FUKI IO 门锁 ALM0FA0 告警判定处理器（ZigBeeAPI PDF §2.5.5 p39-40）。

    val 占 4 字节 0xXXYYAABB：
    - Byte(AA) 为 0~9 时表示正常 Master/User 操作；
    - Byte(AA) 为 0xFF 时 Byte(BB) 为辅助/告警码，其中 0xF7~0xFC 为告警或操作失败。
    """

    def process_value(self, raw_value: Any, type_value: int = 0) -> bool | None:
        """仅当 AA==0xFF 且 BB 属于告警/失败码（0xF7~0xFC）时返回 True。"""
        if raw_value is None or isinstance(raw_value, bool):
            return None
        val = _coerce_optional_int(raw_value)
        if val is None:
            return None
        if val == 0:
            return False
        word = val & 0xFFFFFFFF
        aa = (word >> 8) & 0xFF
        bb = word & 0xFF
        return aa == 0xFF and bb in _ZIGBEE_ALM0FA0_ALARM_CODES

    def get_processor_type(self) -> str:
        return "zigbee_alm0fa0"


# ================= O(1)处理器注册表 =================


class ProcessorRegistry:
    """O(1)处理器注册表 - 零查找延迟"""

    def __init__(self):
        self._processors: dict[str, DirectProcessor] = {}
        self._register_all_processors()

    def _register_all_processors(self):
        """预注册所有处理器 - 初始化时完成"""
        processors = [
            # 基础处理器
            TypeBit0Processor(),
            TypeBit0GatedValueProcessor(),
            RGBWProcessor(),
            HVACModeProcessor(),
            TemperatureProcessor(),
            DirectValueProcessor(),
            IEEE754FloatProcessor(),
            ValDiv10Processor(),
            ValDiv1000Processor(),
            BatteryPercentageProcessor(),
            FriendlyValueProcessor(),
            IEEE754OrFriendlyProcessor(),
            VFieldProcessor(),
            # 专用业务逻辑处理器
            LockEventProcessor(),
            EVTLOProcessor(),  # 新增EVTLO处理器
            DoorWindowSensorProcessor(),
            MotionSensorProcessor(),
            SecurityAlarmProcessor(),
            BitmaskAlarmValueProcessor(),
            WaterLeakSensorProcessor(),
            BitmaskAlarmProcessor(),
            BitmaskConfigProcessor(),
            # 窗帘/覆盖物处理器
            CoverPositionProcessor(),
            DooyaCoverPositionProcessor(),
            CoverDirectionProcessor(),
            # ZigBee 专用处理器
            ColorTemp16BitProcessor(),
            ZigBeeALM0FA0Processor(),
        ]

        for processor in processors:
            processor_type = processor.get_processor_type()
            self._processors[processor_type] = processor
            _LOGGER.debug(f"Registered O(1) processor: {processor_type}")

    def get_processor(self, processor_type: str) -> Optional[DirectProcessor]:
        """O(1)处理器获取 - 单次字典查找"""
        return self._processors.get(processor_type)


# ================= O(1)统一处理接口 =================

# 全局处理器注册表实例
_processor_registry = ProcessorRegistry()


def process_io_data(io_config: dict[str, Any], raw_data: dict[str, Any]) -> Any:
    """
    O(1)IO数据处理统一接口

    性能保证：≤ 4次操作完成处理
    - 1次: 获取processor_type
    - 1次: 字典查找获取processor
    - 1次: 调用process_value
    - 1次: 获取raw_value

    Args:
        io_config: IO口配置，必须包含processor_type字段
        raw_data: 原始数据，包含val和type字段

    Returns:
        处理后的值
    """
    # 防御性检查：确保raw_data不为None
    if raw_data is None:
        _LOGGER.warning("Received None raw_data in process_io_data")
        return None

    # 操作1: 获取处理器类型
    processor_type = io_config.get("processor_type")
    if not processor_type:
        raise RuntimeError("Missing processor_type in process_io_data config")

    # 操作2: O(1)获取处理器
    processor = _processor_registry.get_processor(processor_type)
    if not processor:
        raise RuntimeError(
            f"Unknown processor type in process_io_data: {processor_type}"
        )

    # 操作3&4: 获取数据并处理
    try:
        raw_type = raw_data.get("type")
        # 云端返回过字符串 type；无法解析时按 type 缺失处理
        io_type = normalize_io_type(raw_type)
        if getattr(processor, "use_raw_data", False):
            # 这类处理器优先取 v，缺 type 与无效数据由处理器自行判定
            raw_value = (
                raw_data if io_type is raw_type else {**raw_data, "type": io_type}
            )
        elif io_type is None and getattr(processor, "requires_type", False):
            return None
        elif (
            io_type is not None
            and is_invalid_io_type(io_type)
            and not getattr(processor, "allow_invalid_io_type", False)
        ):
            # 第 86 页：无效数据的 val 与开关位都没有意义，状态为未知
            return None
        else:
            raw_value = raw_data.get("val")
        result = processor.process_value(raw_value, 0 if io_type is None else io_type)

        _LOGGER.debug(f"O(1) processed with {processor_type}: {raw_value} -> {result}")
        return result

    except Exception as err:
        _LOGGER.exception("Error in O(1) processor %s", processor_type)
        raise RuntimeError(f"Error in O(1) processor {processor_type}") from err


def get_processor_registry() -> ProcessorRegistry:
    """获取处理器注册表实例"""
    return _processor_registry


# ================= 导出接口 =================

__all__ = [
    # 核心处理接口
    "process_io_data",
    "get_processor_registry",
    # 处理器基类
    "DirectProcessor",
    # 基础处理器
    "TypeBit0Processor",
    # 处理器注册表
    "ProcessorRegistry",
]
