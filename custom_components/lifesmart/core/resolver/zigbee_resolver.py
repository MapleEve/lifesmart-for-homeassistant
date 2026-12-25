"""ZigBee 动态型号识别与 IO 驱动的设备配置构建。

依据官方《LifeSmart 云平台服务接口 - ZigBeeAPI.pdf》(v2.4) 与
《LifeSmart 智慧中心本地web服务接口 - ZigBeeAPI.pdf》(v1.0)：
- §1.2 (p4) 设备规格 devtype 仅支持两种格式：
  1. ``ZG#MODEL_NAME``（最多显示 17 字符，超长时截断为前 16 字符 + ``#``，
     如 ``ZG#SAMSUNG SDS_365p#``）；
  2. ``ZGAAAABBBBCCCC``（``ZG`` + 12 位十六进制：``AAAA`` 厂商码、``BBBB``
     ProfileId、``CCCC`` DeviceId，如 ``ZG11520104000A``）。
  注：云端 PDF §2.4 (p36) 范例出现过 ``Zg04110105000600``（14 位且小写 g），
  本地 Web PDF §2.4 (p29) 已改为大写 ``ZG``，规范格式以 §1.2 (p4) 为准。
- §1.2 (p4) 多路 IO 命名规则为 ``IOn``（n 为正整数 endpoint，如 ``O1``/``O2``、
  ``ALM0FA01``、``PM(1)1``），亦兼容单路不带数字后缀的写法（如 ``T``/``RGB``/``tD``）。
- §1.3 (p4-8)、§2.5 (p37-41)、§2.7 (p51-52)、§3 (p53) 定义全部 28 个 ZigBee IO；
  仅对 PDF 定义的 IO 构建标准 ``DeviceConfig`` 平台映射，未定义 IO 忽略。
- 同一 endpoint 同时上报 ``RGB`` 与 ``WW`` 时聚合为单盏支持 RGB + 16 位色温的灯
  （主 IO 为 ``RGB<ep>``，辅助 IO 为 ``WW<ep>``），不同 endpoint 各自独立不冲突。
"""

from __future__ import annotations

from collections.abc import Mapping
import copy
import re
from typing import Any

from ..const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DEVICE_TYPE_KEY,
)
from ..log_redaction import get_logger

_LOGGER = get_logger(__name__)

# §1.2 (p4): ZG + 12 位十六进制（AAAA 厂商码 + BBBB ProfileId + CCCC DeviceId）
_ZIGBEE_RAW_CODE_RE = re.compile(
    r"^ZG([0-9A-Fa-f]{4})([0-9A-Fa-f]{4})([0-9A-Fa-f]{4})$"
)
# §1.2 (p4): ZG#MODEL_NAME，型号名至少含 1 个非空白字符
_ZIGBEE_MODEL_PREFIX = "ZG#"
# §1.2 (p4): 000A 为 ZigBee Home Automation Door Lock DeviceId
_ZIGBEE_DOOR_LOCK_DEVICE_ID = "000A"
# HA 浓度单位：希腊字母 μ (U+03BC)，与仓库规格一致
_CONCENTRATION_UNIT = "\u03bcg/m\u00b3"

# 门锁专属 IO 集合：用于区分 §2.5.3 (p38) 门锁 ALM 与 §2.5.4 (p39) 感应器 ALM
_DOOR_LOCK_MARKER_IOS = frozenset({"EVTLO", "HISLK", "ALM0FA0", "ALM0009"})

# 全部 28 个官方 ZigBee 基础 IO（§1.3 p4-8 共 27 项 + §3 p53 BAT 1 项）。
# 必须按长度降序匹配，避免 ALM00011/ALM00091/ALM0FA01 被误拆成 ALM + 数字，
# 避免 PM(1)1/PM(10)1 被误拆成 PM，避免 BAT1 被误拆成 B。
_KNOWN_BASE_IOS: tuple[str, ...] = tuple(
    sorted(
        (
            "A",
            "ALM",
            "ALM0001",
            "ALM0009",
            "ALM0FA0",
            "ALM_T",
            "AXS",
            "B",
            "BAT",
            "CH2O",
            "EE",
            "EP",
            "EVTLO",
            "G",
            "H",
            "HISLK",
            "L",
            "M",
            "O",
            "PM",
            "PM(1)",
            "PM(10)",
            "RGB",
            "T",
            "V",
            "WW",
            "Z",
            "tD",
        ),
        key=len,
        reverse=True,
    )
)

# 静态映射模板：key 为基础 IO 名，value 为 (platform, io_config)。
# RGB、WW、ALM 因存在同 endpoint 聚合或门锁/感应器上下文差异，单独构造。
_SIMPLE_IO_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    # §1.3 p6, §2.4 p36, §3 p53: 开关 (RW)
    "L": (
        "switch",
        {
            "description": "switch",
            "rw": "RW",
            "data_type": "binary_switch",
            "conversion": "type_bit_0",
            "processor_type": "type_bit_0_switch",
            "device_class": "switch",
            "commands": {
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
            },
        },
    ),
    # §1.3 p6, §1.2 p4, §3 p53: 插座开关 (RW)
    "O": (
        "switch",
        {
            "description": "outlet_switch",
            "rw": "RW",
            "data_type": "binary_switch",
            "conversion": "type_bit_0",
            "processor_type": "type_bit_0_switch",
            "device_class": "outlet",
            "commands": {
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
            },
        },
    ),
    # §1.3 p8: 窗帘目标位置 (W) — open 0xCF/100, close 0xCF/0, stop 0xCE/0x80,
    # set_position 0xCF/[0,100]
    "tD": (
        "cover",
        {
            "description": "position_control",
            "rw": "W",
            "data_type": "position_control",
            "processor_type": "direct_value",
            "device_class": "curtain",
            "commands": {
                "open": {"type": CMD_TYPE_SET_VAL, "val": 100},
                "close": {"type": CMD_TYPE_SET_VAL, "val": 0},
                "stop": {"type": CMD_TYPE_SET_CONFIG, "val": 0x80},
                "set_position": {"type": CMD_TYPE_SET_VAL},
            },
        },
    ),
    # §1.3 p4, §2.5.7 p41, §3 p53: 警报 (R, val 非 0 表示存在警报)
    "A": (
        "binary_sensor",
        {
            "description": "alarm",
            "rw": "R",
            "data_type": "alarm_status",
            "processor_type": "motion_sensor",
            "device_class": "problem",
        },
    ),
    # §1.3 p4, §2.5.1 p37: ALM0001 电池电量类告警 (R, ZCL 0x0001)
    "ALM0001": (
        "binary_sensor",
        {
            "description": "battery_alarm",
            "rw": "R",
            "data_type": "alarm_status",
            "processor_type": "motion_sensor",
            "device_class": "battery",
            "attribute_generator": "zigbee_alm0001_attributes",
        },
    ),
    # §1.3 p5, §2.5.2 p37-38: ALM0009 专用告警 (R, ZCL 0x0009)
    "ALM0009": (
        "binary_sensor",
        {
            "description": "zigbee_alarm",
            "rw": "R",
            "data_type": "alarm_status",
            "processor_type": "motion_sensor",
            "device_class": "problem",
            "attribute_generator": "zigbee_alm0009_attributes",
        },
    ),
    # §1.3 p5, §2.5.5 p39-40: ALM0FA0 FUKI IO 门锁告警 (R, 0xXXYYAABB)
    "ALM0FA0": (
        "binary_sensor",
        {
            "description": "fuki_lock_alarm",
            "rw": "R",
            "data_type": "alarm_status",
            "processor_type": "zigbee_alm0fa0",
            "device_class": "problem",
            "attribute_generator": "zigbee_alm0fa0_attributes",
        },
    ),
    # §1.3 p5, §2.5.6 p40: 防撬告警 (R, 0 无告警 / 1 有告警)
    "ALM_T": (
        "binary_sensor",
        {
            "description": "tamper_alarm",
            "rw": "R",
            "data_type": "tamper_status",
            "processor_type": "motion_sensor",
            "device_class": "tamper",
        },
    ),
    # §1.3 p5: 震动状态 (R, 0 无震动 / 非 0 震动)
    "AXS": (
        "binary_sensor",
        {
            "description": "vibration_status",
            "rw": "R",
            "data_type": "binary_sensor",
            "processor_type": "motion_sensor",
            "device_class": "vibration",
        },
    ),
    # §1.3 p5: 按键状态 (R, 0 未按下 / 1 按下)
    "B": (
        "binary_sensor",
        {
            "description": "button",
            "rw": "R",
            "data_type": "button",
            "processor_type": "motion_sensor",
        },
    ),
    # §1.3 p5: 门磁吸合感应 (R, 0 打开 / 1 关闭)
    "G": (
        "binary_sensor",
        {
            "description": "current_state",
            "rw": "R",
            "data_type": "binary_sensor",
            "processor_type": "door_window_sensor",
            "device_class": "door",
        },
    ),
    # §1.3 p6, §3 p53: 移动侦测/人体存在 (R, 0 无 / 非 0 有)
    "M": (
        "binary_sensor",
        {
            "description": "motion",
            "rw": "R",
            "data_type": "motion_status",
            "processor_type": "motion_sensor",
            "device_class": "motion",
        },
    ),
    # §1.3 p5, §2.7.1 p51-52, §3 p53: 实时开锁信息 (R, type%2==1 打开, 0xAABBCCCC)
    "EVTLO": (
        "binary_sensor",
        {
            "description": "real_time_unlock",
            "rw": "R",
            "data_type": "door_lock",
            "processor_type": "type_bit_0_switch",
            "device_class": "lock",
            "attribute_generator": "zigbee_door_lock_event_attributes",
        },
    ),
    # §1.3 p6, §2.7.1 p51-52, §3 p53: 最近一次开锁信息 (R, 0xAABBCCCC)
    "HISLK": (
        "sensor",
        {
            "description": "last_unlock_info",
            "rw": "R",
            "data_type": "recent_unlock",
            "processor_type": "direct_value",
            "attribute_generator": "zigbee_door_lock_event_attributes",
        },
    ),
    # §3 p53: 电池电量 (R, val 范围 [0~100], 单位 %)
    "BAT": (
        "sensor",
        {
            "description": "battery",
            "rw": "R",
            "data_type": "battery",
            "processor_type": "direct_value",
            "device_class": "battery",
            "unit_of_measurement": "%",
            "state_class": "measurement",
        },
    ),
    # §1.3 p5: 甲醛浓度 (R, 实际值=原始值/1000)；与主规格基线 §2.6.5 p38
    # （安全区间 [0,0.086]mg/m³ 即 [0,86]μg/m³）一致，除以 1000 后单位为 mg/m³
    "CH2O": (
        "sensor",
        {
            "description": "formaldehyde_concentration",
            "rw": "R",
            "data_type": "formaldehyde_concentration",
            "processor_type": "val_div_1000",
            "device_class": "volatile_organic_compounds",
            "unit_of_measurement": "mg/m³",
            "state_class": "measurement",
        },
    ),
    # §1.3 p5, §3 p53: 累计用电量 (R, IEEE 754 32 位整数布局, 单位 kWh)
    "EE": (
        "sensor",
        {
            "description": "energy",
            "rw": "R",
            "data_type": "energy",
            "conversion": "ieee754_or_friendly",
            "processor_type": "ieee754_or_friendly",
            "device_class": "energy",
            "unit_of_measurement": "kWh",
            "state_class": "total_increasing",
        },
    ),
    # §1.3 p5: 当前负载功率 (R, IEEE 754 32 位整数布局, 单位 W)
    "EP": (
        "sensor",
        {
            "description": "power",
            "rw": "R",
            "data_type": "power",
            "conversion": "ieee754_or_friendly",
            "processor_type": "ieee754_or_friendly",
            "device_class": "power",
            "unit_of_measurement": "W",
            "state_class": "measurement",
        },
    ),
    # §1.3 p5, §3 p53: 湿度 (R, 实际湿度=val/10, 单位 %)
    "H": (
        "sensor",
        {
            "description": "humidity",
            "rw": "R",
            "data_type": "humidity",
            "processor_type": "val_div_10",
            "device_class": "humidity",
            "unit_of_measurement": "%",
            "state_class": "measurement",
        },
    ),
    # §1.3 p6, §3 p53: PM2.5 浓度 (R, 单位 ug/m³)
    "PM": (
        "sensor",
        {
            "description": "PM2.5",
            "rw": "R",
            "data_type": "pm25",
            "processor_type": "v_field",
            "device_class": "pm25",
            "unit_of_measurement": _CONCENTRATION_UNIT,
            "state_class": "measurement",
        },
    ),
    # §1.3 p6, §3 p53: PM1.0 浓度 (R, 单位 ug/m³)
    "PM(1)": (
        "sensor",
        {
            "description": "PM1",
            "rw": "R",
            "data_type": "pm1",
            "processor_type": "v_field",
            "device_class": "pm1",
            "unit_of_measurement": _CONCENTRATION_UNIT,
            "state_class": "measurement",
        },
    ),
    # §1.3 p6, §3 p53: PM10 浓度 (R, 单位 ug/m³)
    "PM(10)": (
        "sensor",
        {
            "description": "PM10",
            "rw": "R",
            "data_type": "pm10",
            "processor_type": "v_field",
            "device_class": "pm10",
            "unit_of_measurement": _CONCENTRATION_UNIT,
            "state_class": "measurement",
        },
    ),
    # §1.3 p7, §3 p53: 温度 (R, 实际温度=val/10, 单位 ℃)
    "T": (
        "sensor",
        {
            "description": "temperature",
            "rw": "R",
            "data_type": "temperature",
            "processor_type": "val_div_10",
            "device_class": "temperature",
            "unit_of_measurement": "°C",
            "state_class": "measurement",
        },
    ),
    # §1.3 p7, §3 p53: 电压 (R, 实际电压=val/10, 单位 V)
    "V": (
        "sensor",
        {
            "description": "voltage",
            "rw": "R",
            "data_type": "voltage",
            "processor_type": "val_div_10",
            "device_class": "voltage",
            "unit_of_measurement": "V",
            "state_class": "measurement",
        },
    ),
    # §1.3 p7, §3 p53: 照度 (R, val 表示光照值)
    "Z": (
        "sensor",
        {
            "description": "illuminance",
            "rw": "R",
            "data_type": "illuminance",
            "processor_type": "v_field",
            "device_class": "illuminance",
            "unit_of_measurement": "lx",
            "state_class": "measurement",
        },
    ),
}


def parse_zigbee_devtype(devtype: Any) -> dict[str, Any] | None:
    """解析 ZigBee 动态 devtype；不符合 §1.2 (p4) 规范时返回 None。

    规范格式：
    - ``ZG#MODEL_NAME``：返回 format=``model_name``、model_name、truncated；
    - ``ZGAAAABBBBCCCC``：返回 format=``raw_code``、manufacturer_code、
      profile_id、device_id（均归一为大写 4 位十六进制）。
    """
    if not isinstance(devtype, str) or not devtype:
        return None
    if devtype.startswith(_ZIGBEE_MODEL_PREFIX):
        model_name = devtype[len(_ZIGBEE_MODEL_PREFIX) :]
        if not model_name.strip():
            return None
        return {
            "format": "model_name",
            "model_name": model_name,
            "truncated": len(model_name) > 1 and model_name.endswith("#"),
        }
    match = _ZIGBEE_RAW_CODE_RE.match(devtype)
    if match:
        return {
            "format": "raw_code",
            "manufacturer_code": match.group(1).upper(),
            "profile_id": match.group(2).upper(),
            "device_id": match.group(3).upper(),
        }
    return None


def is_zigbee_devtype(devtype: Any) -> bool:
    """判断 devtype 是否符合官方 ZigBee 动态型号格式（§1.2 p4）。"""
    return parse_zigbee_devtype(devtype) is not None


# ZigBee ZCL 应用 endpoint 有效范围为 1..240（0 为 ZDO，241..255 保留/广播）
_MAX_ZIGBEE_ENDPOINT = 240


def parse_zigbee_io_key(io_key: str) -> tuple[str, str] | None:
    """将 ZigBee IO 键拆分为 ``(base_io, endpoint)``；不在 PDF 定义内返回 None。

    endpoint 为空串表示单路无数字后缀（如 ``T``、``RGB``、``tD``）；
    否则为不带前导零、范围 1..240 的正整数字符串（如 ``O1`` -> ``("O", "1")``，
    ``ALM0FA01`` -> ``("ALM0FA0", "1")``，``PM(1)1`` -> ``("PM(1)", "1")``）。
    """
    if not isinstance(io_key, str) or not io_key:
        return None
    for base in _KNOWN_BASE_IOS:
        if io_key == base:
            return base, ""
        if not io_key.startswith(base):
            continue
        suffix = io_key[len(base) :]
        if (
            suffix.isascii()
            and suffix.isdigit()
            and not suffix.startswith("0")
            and 1 <= int(suffix) <= _MAX_ZIGBEE_ENDPOINT
        ):
            return base, suffix
    return None


def _build_rgb_io_config(paired_ww_io: str | None) -> dict[str, Any]:
    """构造 §1.3 (p7) RGB IO 配置；同 endpoint 存在 WW 时聚合为双模式灯。"""
    config: dict[str, Any] = {
        "description": "rgb_ww" if paired_ww_io else "rgb",
        "rw": "RW",
        "data_type": "zigbee_rgb_ww_light" if paired_ww_io else "spot_rgb_light",
        "processor_type": "direct_value",
        "has_brightness": True,
        "has_color": True,
        "has_color_temp": bool(paired_ww_io),
        "switch_processor": "type_bit_0_switch",
        "color_processor": "rgbw_color",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
            "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
            "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
        },
    }
    if paired_ww_io:
        config["secondary_io"] = paired_ww_io
    return config


def _build_ww_io_config(paired_with_rgb: bool) -> dict[str, Any]:
    """构造 §1.3 (p7) WW 16 位色温 IO 配置（0 暖光 ~ 65535 冷光，type=0xCF）。"""
    commands: dict[str, dict[str, Any]] = {
        "set_color_temp": {"type": CMD_TYPE_SET_VAL},
    }
    if not paired_with_rgb:
        commands["on"] = {"type": CMD_TYPE_ON, "val": 1}
        commands["off"] = {"type": CMD_TYPE_OFF, "val": 0}
    return {
        "description": "color_temp",
        "rw": "RW",
        "data_type": (
            "color_temperature" if paired_with_rgb else "zigbee_color_temp_light"
        ),
        "processor_type": "color_temp_16bit",
        "has_brightness": False,
        "has_color": False,
        "has_color_temp": True,
        "switch_processor": "type_bit_0_switch",
        "temp_processor": "color_temp_16bit",
        "range": [0, 0xFFFF],
        "commands": commands,
    }


def _build_alm_io_config(is_door_lock: bool) -> dict[str, Any]:
    """构造 §1.3 (p4)、§2.5.3 (p38) 门锁或 §2.5.4 (p39) 感应器 ALM 配置。"""
    return {
        "description": "alarm",
        "rw": "R",
        "data_type": "alarm_status",
        "processor_type": "motion_sensor",
        "device_class": "problem",
        "attribute_generator": "zigbee_alm_attributes",
        "attribute_config": {
            "alm_profile": "door_lock" if is_door_lock else "ias_zone",
        },
    }


def _infer_category(
    platforms: Mapping[str, Any], is_door_lock: bool
) -> str:
    """按已生成的平台集合与门锁标记推导设备主分类。"""
    if "cover" in platforms:
        return "cover"
    if "light" in platforms:
        return "light"
    if is_door_lock:
        return "lock"
    if "switch" in platforms:
        return "switch"
    return "sensor"


def _display_name(devtype: str, parsed_devtype: Mapping[str, Any]) -> str:
    """生成 ZigBee 设备配置显示名（不含敏感信息，与静态规格 name 语义一致）。"""
    if parsed_devtype["format"] == "model_name":
        return f"ZigBee {parsed_devtype['model_name']}"
    return f"ZigBee {devtype}"


def build_zigbee_device_spec(device: Mapping[str, Any]) -> dict[str, Any] | None:
    """按 ZigBee 设备实际 ``data`` 动态生成与静态预处理器同构的配置字典。

    若 devtype 不符合 ZigBee 规范，或 ``data`` 为空 / 不包含任何 PDF 定义的 IO，
    返回 None（由调用方转为严格 ``ResolutionResult.error_result``，不建空实体）。
    """
    devtype = device.get(DEVICE_TYPE_KEY)
    parsed_devtype = parse_zigbee_devtype(devtype)
    if parsed_devtype is None:
        return None

    device_data = device.get(DEVICE_DATA_KEY)
    if not isinstance(device_data, Mapping) or not device_data:
        return None

    # 解析全部已知 IO，保持设备 data 中的原始键与顺序
    parsed_ios: list[tuple[str, str, str]] = []
    for raw_io_key in device_data:
        if not isinstance(raw_io_key, str):
            continue
        parsed = parse_zigbee_io_key(raw_io_key)
        if parsed is None:
            _LOGGER.debug(
                "Ignoring undocumented ZigBee IO %s on device %s",
                raw_io_key,
                devtype,
            )
            continue
        parsed_ios.append((raw_io_key, parsed[0], parsed[1]))

    if not parsed_ios:
        return None

    base_names = {base for _, base, _ in parsed_ios}
    is_door_lock = bool(base_names & _DOOR_LOCK_MARKER_IOS) or (
        parsed_devtype.get("device_id") == _ZIGBEE_DOOR_LOCK_DEVICE_ID
    )

    # 按 endpoint 记录 RGB / WW，支持同 endpoint 的 RGB + WW 聚合为单灯
    rgb_by_ep = {ep: io_key for io_key, base, ep in parsed_ios if base == "RGB"}
    ww_by_ep = {ep: io_key for io_key, base, ep in parsed_ios if base == "WW"}

    platforms: dict[str, dict[str, dict[str, Any]]] = {}

    for io_key, base, ep in parsed_ios:
        if base == "RGB":
            platforms.setdefault("light", {})[io_key] = _build_rgb_io_config(
                ww_by_ep.get(ep)
            )
        elif base == "WW":
            platforms.setdefault("light", {})[io_key] = _build_ww_io_config(
                ep in rgb_by_ep
            )
        elif base == "ALM":
            platforms.setdefault("binary_sensor", {})[io_key] = _build_alm_io_config(
                is_door_lock
            )
        else:
            platform_name, template = _SIMPLE_IO_SPECS[base]
            platforms.setdefault(platform_name, {})[io_key] = copy.deepcopy(template)

    if not platforms:
        return None

    category = _infer_category(platforms, is_door_lock)
    display_name = _display_name(devtype, parsed_devtype)
    features: dict[str, Any] = {
        "is_dynamic": False,
        "is_versioned": False,
        "is_zigbee": True,
        "zigbee_spec_format": parsed_devtype["format"],
        "category": category,
        "model": devtype,
    }
    if parsed_devtype["format"] == "raw_code":
        features["zigbee_manufacturer_code"] = parsed_devtype["manufacturer_code"]
        features["zigbee_profile_id"] = parsed_devtype["profile_id"]
        features["zigbee_device_id"] = parsed_devtype["device_id"]

    source_mapping: dict[str, Any] = {
        "name": display_name,
        "_features": features,
        "platforms": platforms,
    }
    if "cover" in platforms:
        # §1.3 p8: 每个 tDn 都是独立的单 IO 窗帘（0xCF 设位置 / 0xCE 0x80 停止）
        source_mapping["cover_features"] = {
            "position_feedback": True,
            "optimistic_mode": True,
            "per_io_entities": True,
        }
        features["has_cover_config"] = True
        features["has_positioning"] = True
        features["cover_device_class"] = "curtain"

    return {
        "device_type": devtype,
        "name": display_name,
        "model": devtype,
        "category": category,
        "platforms": platforms,
        "features": features,
        "source_mapping": source_mapping,
    }


__all__ = [
    "build_zigbee_device_spec",
    "is_zigbee_devtype",
    "parse_zigbee_devtype",
    "parse_zigbee_io_key",
]
