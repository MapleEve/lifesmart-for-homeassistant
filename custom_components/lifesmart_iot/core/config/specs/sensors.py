"""感应器、空气净化器与智能报警器设备规格（PDF v2.32 §2.6、§2.7、§2.12）。

包含 18 个规格小节共 24 个型号：
- §2.6.1 门禁感应器（3 个型号）
- §2.6.2 动态感应器（4 个型号）
- §2.6.3 环境感应器（2 个型号）
- §2.6.4 水浸传感器（1 个型号）
- §2.6.5 气体感应器(甲醛)（1 个型号）
- §2.6.6 气体感应器(燃气)（1 个型号）
- §2.6.7 环境感应器(TVOC+CO2)（1 个型号）
- §2.6.8 ELIQ 电量计量器（1 个型号）
- §2.6.9 烟雾感应器（1 个型号）
- §2.6.10 环境感应器(CO2)（1 个型号）
- §2.6.11 人体存在感应器（1 个型号）
- §2.6.12 云防门窗感应器（1 个型号）
- §2.6.13 云防动态感应器（1 个型号）
- §2.6.14 云防室内警铃（1 个型号）
- §2.6.15 云防遥控器（1 个型号）
- §2.6.16 噪音感应器（1 个型号）
- §2.7 空气净化器（1 个型号）
- §2.12 智能报警器(CoSS版)（1 个型号）
"""

from typing import Any, Final

from ._builders import (
    battery_sensor_io,
    humidity_sensor_io,
    illuminance_sensor_io,
    motion_binary_io,
    switch_io,
    temperature_sensor_io,
)
from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_SENSITIVITY,
    CMD_TYPE_SET_SENSITIVITY_CH2O,
    CMD_TYPE_SET_VAL,
)
from .setting_fields import number_field, select_field

# §2.6.11 SL_P_RM：灵敏度与锁定时间命令
_RM_SET: Final = {"type": CMD_TYPE_SET_SENSITIVITY}

# §2.6.14 SL_DF_SR / §2.6.16 SL_SC_CN / §2.12 SL_ALM：只改设置时 type 保持当前值
_KEEP_TYPE: Final = {"type_from_state": True}

# §2.6.14 SL_DF_SR：PDF p.44 音频模式
_SR_TONES: Final = {0: "none", 1: "info", 2: "alarm"}

# §2.6.16 SL_SC_CN：PDF p.46 P2 修改用 type=255；p.47 DD 0x80-0xFF 为自定义模式，
# 当前不是自定义时选它下发 0xE0（p.47 示例：一直响）
_CN_THRESHOLD: Final = {"type": CMD_TYPE_SET_RAW_ON}
_CN_TONE_MODES: Final = {
    0: "none",
    1: "indicator",
    2: "alarm",
    127: "test",
    0xE0: "custom",
    **{code: "custom" for code in range(0x80, 0x100)},
}


def _guard_state_io() -> dict[str, Any]:
    """§2.6.1 SL_SC_G 与 SL_SC_BG 共用的门禁状态 G；每次返回新对象，避免共享。"""
    return {
        "description": "current_state",
        "rw": "R",
        "data_type": "binary_sensor",
        "processor_type": "door_window_sensor",
        "device_class": "door",
    }


def _motion_battery_platforms() -> dict[str, Any]:
    """§2.6.2 SL_SC_MHW 与 SL_SC_BM 共用的 M 移动检测与 V 电量。"""
    return {
        "binary_sensor": {"io_configs": {"M": motion_binary_io()}},
        "sensor": {"io_configs": {"V": battery_sensor_io()}},
    }


def _env_platforms() -> dict[str, Any]:
    """§2.6.3 SL_SC_THL 与 SL_SC_BE 共用的温湿度/光照/电量；每次返回新对象。"""
    return {
        "sensor": {
            "io_configs": {
                "T": temperature_sensor_io(),
                "H": humidity_sensor_io(),
                "Z": illuminance_sensor_io("v_field"),
                "V": battery_sensor_io(),
            },
        },
    }


def _co2_io() -> dict[str, Any]:
    """§2.6.7 / §2.6.10 共用的 CO2 浓度传感器 IO。"""
    return {
        "description": "co2_concentration",
        "data_type": "co2_concentration",
        "processor_type": "v_field",
        "device_class": "carbon_dioxide",
        "unit_of_measurement": "ppm",
        "state_class": "measurement",
    }


def _usb_voltage_charged_io(description: str) -> dict[str, Any]:
    """§2.6.2 SL_SC_CM / §2.6.7 SL_SC_CQ 共用的 USB 电压传感器（>430 为已充满）。"""
    return {
        "description": description,
        "data_type": "voltage",
        "processor_type": "direct_value",
        "state_class": "measurement",
        "attribute_generator": "val_above_attributes",
        "attribute_config": {
            "attribute": "fully_charged",
            "threshold": 430,
        },
    }


def _low_battery_alarm_io() -> dict[str, Any]:
    """§2.6.12~2.6.15 云防系列共用的低电报警二元传感器（V 的 type%2==1）。"""
    return {
        "description": "low_battery",
        "data_type": "alarm_status",
        "processor_type": "type_bit_0_switch",
        "device_class": "battery",
    }


def _tamper_io() -> dict[str, Any]:
    """§2.6.12~2.6.14 云防系列共用的防拆告警二元传感器 TR。"""
    return {
        "description": "tamper",
        "data_type": "tamper_status",
        "processor_type": "type_bit_0_switch",
        "device_class": "tamper",
    }


def _defed_temp_battery_ios() -> dict[str, dict[str, Any]]:
    """§2.6.12~2.6.14 云防系列共用的温度 T 与电量 V 传感器。"""
    return {
        "T": temperature_sensor_io(),
        "V": battery_sensor_io(),
    }


def _alarm_threshold_binary_io(
    description: str, device_class: str = "problem"
) -> dict[str, Any]:
    """§2.6.5/2.6.6/2.6.16 超限告警二元传感器（P1 的 type%2==1）。"""
    return {
        "description": description,
        "data_type": "alarm_status",
        "processor_type": "type_bit_0_switch",
        "device_class": device_class,
    }


def _cn_threshold_byte(
    key: str, shift: int, unit: str | None = None
) -> dict[str, Any]:
    """§2.6.16 SL_SC_CN P2 单字节门限/计数设置。"""
    return number_field(
        "P2",
        key,
        _CN_THRESHOLD,
        shift=shift,
        mask=0xFF,
        min_value=0,
        max_value=255,
        unit=unit,
    )


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.6.1 门禁感应器（Guard Sensor） =================
    # PDF v2.32 §2.6.1 门禁感应器
    "SL_SC_G": {
        "name": "门禁感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "G": _guard_state_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "V": battery_sensor_io(),
                },
            },
        },
    },
    # PDF v2.32 §2.6.1 多功能(CUBE)门禁感应器
    "SL_SC_BG": {
        "name": "多功能(CUBE)门禁感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "G": _guard_state_io(),
                    "B": {
                        "description": "button",
                        "data_type": "button",
                        "processor_type": "motion_sensor",
                    },
                    "AXS": {
                        "description": "vibration_status",
                        "data_type": "binary_sensor",
                        "processor_type": "motion_sensor",
                        "device_class": "vibration",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "V": battery_sensor_io(),
                },
            },
        },
    },
    # PDF v2.32 §2.6.1 门窗感应器（p.36）
    "SL_SC_GS": {
        "name": "门窗感应器",
        "category": "sensor",
        # PDF p.36：P1 门禁状态、P2 震动状态（val 为震动强度）、P3 电量。
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": {
                        "description": "current_state",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "door",
                    },
                    "P2": {
                        "description": "vibration_status",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "vibration",
                        # PDF p.36：val 为震动强度
                        "attribute_generator": "raw_value_attributes",
                        "attribute_config": {"raw_fields": ["val"]},
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": battery_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.2 动态感应器（Motion Sensor） =================
    # PDF v2.32 §2.6.2 动态感应器
    "SL_SC_MHW": {
        "name": "动态感应器",
        "category": "sensor",
        "platforms": _motion_battery_platforms(),
    },
    # PDF v2.32 §2.6.2 多功能(CUBE)动态感应器
    "SL_SC_BM": {
        "name": "多功能(CUBE)动态感应器",
        "category": "sensor",
        "platforms": _motion_battery_platforms(),
    },
    # PDF v2.32 §2.6.2 动态感应器（7号电池版，p.37）
    "SL_SC_CM": {
        "name": "动态感应器（7号电池版）",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": motion_binary_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    # PDF p.37 要求 USB 供电在工作时忽略 P3，没写判定办法；p.42 对
                    # 同名口写明 val 大于 0 表示供电在工作，P4>0 沿用该写法。
                    # 纯电池供电时 P4 的上报值待真机确认
                    "P3": battery_sensor_io(unknown_when_powered="P4"),
                    # PDF p.37：val 是原始电压值，倍数没有给出，不标单位；
                    # 大于 430 为已充满
                    "P4": _usb_voltage_charged_io("electric"),
                },
            },
        },
    },
    # PDF v2.32 §2.6.2 动态感应器PRO
    "SL_BP_MZ": {
        "name": "动态感应器PRO",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": motion_binary_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": illuminance_sensor_io("v_field"),
                    "P3": battery_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.3 环境感应器（Env Sensor） =================
    # PDF v2.32 §2.6.3 环境感应器
    "SL_SC_THL": {
        "name": "环境感应器",
        "category": "sensor",
        "platforms": _env_platforms(),
    },
    # PDF v2.32 §2.6.3 多功能(CUBE)环境感应器
    "SL_SC_BE": {
        "name": "多功能(CUBE)环境感应器",
        "category": "sensor",
        "platforms": _env_platforms(),
    },
    # ================= PDF v2.32 §2.6.4 水浸传感器 =================
    # PDF v2.32 §2.6.4 水浸传感器（Water Flooding Sensor）
    "SL_SC_WA": {
        "name": "水浸感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "WA": {
                        "description": "water_leak_detection",
                        "data_type": "binary_sensor",
                        "processor_type": "water_leak_sensor",
                        "attribute_generator": "raw_value_attributes",
                        "attribute_config": {"raw_fields": ["val"]},
                        "device_class": "moisture",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "WA": {
                        "description": "electric",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "state_class": "measurement",
                    },
                    "V": battery_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.5 气体感应器(甲醛) =================
    # PDF v2.32 §2.6.5 气体感应器(甲醛)（CH2O Sensor，p.38）
    "SL_SC_CH": {
        "name": "气体感应器(甲醛)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.38：P1 的 type%2==1 为甲醛超过告警门限
                    "P1": _alarm_threshold_binary_io("formaldehyde_alarm"),
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "formaldehyde_concentration",
                        "data_type": "formaldehyde_concentration",
                        "processor_type": "val_div_1000",
                        "device_class": "volatile_organic_compounds",
                        # 规格书第 38 页写除以 1000 后单位是 ug/m3，但同一栏的安全
                        # 区间 [0,0.086]mg/m3 即 [0,86]ug/m3，除以 1000 后只能是 mg/m³
                        "unit_of_measurement": "mg/m³",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "formaldehyde_threshold",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min_value": 80,
                        "max_value": 5000,
                        "step": 1,
                        "mode": "box",
                        "unit_of_measurement": "μg/m³",
                        "commands": {
                            "set_sensitivity": {
                                "type": CMD_TYPE_SET_SENSITIVITY_CH2O,
                            },
                        },
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P3": switch_io("alarm_sound", data_type="alarm_status"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.6 气体感应器(燃气) =================
    # PDF v2.32 §2.6.6 气体感应器(燃气)（Gas Sensor，p.39）
    "SL_SC_CP": {
        "name": "气体感应器(燃气)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.39：P1 的 type%2==1 为燃气超过告警门限
                    "P1": _alarm_threshold_binary_io("gas_alarm", device_class="gas"),
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "gas_concentration",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "gas_threshold",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min_value": 90,
                        "max_value": 150,
                        "step": 1,
                        "mode": "box",
                        "commands": {
                            "set_sensitivity": {"type": CMD_TYPE_SET_SENSITIVITY},
                        },
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P3": switch_io("alarm_sound", data_type="alarm_status"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.7 环境感应器(TVOC+CO2) =================
    # PDF v2.32 §2.6.7 环境感应器(TVOC+CO2)（p.40）
    "SL_SC_CQ": {
        "name": "环境感应器(CO2+TVOC)",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "P1": temperature_sensor_io(),
                    "P2": humidity_sensor_io(),
                    "P3": _co2_io(),
                    "P4": {
                        "description": "tvoc_concentration",
                        "data_type": "tvoc_concentration",
                        "processor_type": "val_div_1000",
                        "device_class": "volatile_organic_compounds",
                        "unit_of_measurement": "mg/m³",
                        "state_class": "measurement",
                    },
                    # PDF p.40 要求 USB 供电在工作时忽略电量（原文写成 P3，本表电量
                    # 是 P5），没写判定办法；p.42 对同名口写明 val 大于 0 表示供电在
                    # 工作，P6>0 沿用该写法。纯电池供电时 P6 的上报值待真机确认
                    "P5": battery_sensor_io(unknown_when_powered="P6"),
                    # PDF p.40：val 是原始电压值，倍数没有给出，不标单位；
                    # 大于 430 为已充满
                    "P6": _usb_voltage_charged_io("usb_voltage"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.8 ELIQ电量计量器 =================
    # PDF v2.32 §2.6.8 ELIQ电量计量器（ELIQ）
    "ELIQ_EM": {
        "name": "ELIQ电量计量器",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "EPA": {
                        "description": "average_power",
                        "data_type": "power",
                        "processor_type": "direct_value",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.9 烟雾感应器 =================
    # PDF v2.32 §2.6.9 烟雾感应器（Smoke Sensor，p.41）
    "SL_P_A": {
        "name": "烟雾感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": {
                        "description": "smoke_alarm",
                        "data_type": "alarm_status",
                        "processor_type": "motion_sensor",
                        "device_class": "smoke",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    # PDF p.41：9V 电池的实际电压是 (val/100)*3；外接 12V
                    # 供电时该值无效，PDF 没有给出判断办法，所以默认停用
                    "P2": battery_sensor_io(
                        "voltage",
                        extra_sensors={
                            "battery_voltage": {
                                "description": "battery_voltage",
                                "data_type": "voltage",
                                "processor_type": "direct_value",
                                "scale": 0.03,
                                "device_class": "voltage",
                                "unit_of_measurement": "V",
                                "state_class": "measurement",
                                "entity_category": "diagnostic",
                                "entity_registry_enabled_default": False,
                                "translation_key": "battery_voltage",
                            },
                        },
                    ),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.10 环境感应器(CO2) =================
    # PDF v2.32 §2.6.10 环境感应器(CO2)（CO2 Sensor，p.42）
    "SL_SC_CA": {
        "name": "环境感应器(CO2)",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "P1": temperature_sensor_io(),
                    "P2": humidity_sensor_io(),
                    "P3": _co2_io(),
                    "P4": battery_sensor_io(),
                    # PDF p.42：val 是原始电压值，倍数没有给出，不标单位
                    "P5": {
                        "description": "usb_voltage",
                        "data_type": "voltage",
                        "processor_type": "direct_value",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.11 人体存在感应器 =================
    # PDF v2.32 §2.6.11 人体存在感应器（Radar Motion Sensor，p.42）
    "SL_P_RM": {
        "name": "人体存在感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": motion_binary_io("motion_detection"),
                },
            },
            # PDF p.42：bit0-7 锁定时间（*4 秒），bit8 起灵敏度（越小越灵敏）。
            # 灵敏度写作 bit8-25 而范围是 1-255，只写 8 位，其余位保留
            "number": {
                "io_configs": {
                    "P2_lock_time": number_field(
                        "P2",
                        "motion_lock_time",
                        _RM_SET,
                        shift=0,
                        mask=0xFF,
                        scale=4,
                        min_value=4,
                        max_value=1020,
                        step=4,
                        unit="s",
                    ),
                    "P2_sensitivity": number_field(
                        "P2",
                        "motion_sensitivity",
                        _RM_SET,
                        shift=8,
                        mask=0xFF,
                        min_value=1,
                        max_value=255,
                    ),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.12 云防门窗感应器 =================
    # PDF v2.32 §2.6.12 云防门窗感应器（DEFED Window/Door，p.43）
    "SL_DF_GG": {
        "name": "云防门窗感应器（DEFED Window/Door）",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.43：V 的 type%2==1 为低电报警
                    "V": _low_battery_alarm_io(),
                    "A": {
                        "description": "current_state",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "door",
                    },
                    "A2": {
                        "description": "external_sensor_state",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "door",
                    },
                    "TR": _tamper_io(),
                },
            },
            "sensor": {
                "io_configs": _defed_temp_battery_ios(),
            },
        },
    },
    # ================= PDF v2.32 §2.6.13 云防动态感应器 =================
    # PDF v2.32 §2.6.13 云防动态感应器（DEFED Motion，p.43）
    "SL_DF_MM": {
        "name": "云防动态感应器（DEFED Motion）",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.43：V 的 type%2==1 为低电报警
                    "V": _low_battery_alarm_io(),
                    "M": motion_binary_io(processor_type="type_bit_0_switch"),
                    "TR": _tamper_io(),
                },
            },
            "sensor": {
                "io_configs": _defed_temp_battery_ios(),
            },
        },
    },
    # ================= PDF v2.32 §2.6.14 云防室内警铃 =================
    # PDF v2.32 §2.6.14 云防室内警铃（DEFED Indoor Siren，p.44）
    "SL_DF_SR": {
        "name": "云防室内警铃（DEFED Indoor Siren）",
        "category": "siren",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.44：V 的 type%2==1 为低电报警
                    "V": _low_battery_alarm_io(),
                    "SR": {
                        "description": "siren_playing",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "sound",
                    },
                    "TR": _tamper_io(),
                },
            },
            "sensor": {
                "io_configs": _defed_temp_battery_ios(),
            },
            # PDF p.44：0xAABBCCDD，AABB 时长（0.1 秒）、CC 音量（136-255）、DD 音频
            "number": {
                "io_configs": {
                    "P1_duration": number_field(
                        "P1",
                        "siren_duration",
                        _KEEP_TYPE,
                        shift=16,
                        mask=0xFFFF,
                        scale=0.1,
                        min_value=0,
                        max_value=6553.5,
                        step=0.1,
                        unit="s",
                    ),
                    "P1_volume": number_field(
                        "P1",
                        "siren_volume",
                        _KEEP_TYPE,
                        shift=8,
                        mask=0xFF,
                        min_value=136,
                        max_value=255,
                    ),
                },
            },
            "select": {
                "io_configs": {
                    "P1_tone": select_field(
                        "P1", "siren_tone", _KEEP_TYPE, _SR_TONES, shift=0, mask=0xFF
                    ),
                },
            },
            "siren": {
                "io_configs": {
                    "P1": {
                        "description": "alarm_setting",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "rw": "RW",
                        # siren.turn_on 的参数在当前 val 上改对应位段后用 0xFF 下发
                        # 没给的参数若当前位段低于 audible_min 会无声播放，
                        # 改写为 audible_fallback。PDF p.44 没有写默认值，以下是
                        # 产品侧选定的值：时长 600（60 秒）、音频 2（告警）、
                        # 音量 255
                        "turn_on_params": {
                            "duration": {
                                "bit_shift": 16,
                                "bit_mask": 0xFFFF,
                                "audible_min": 1,
                                "audible_fallback": 600,
                            },
                            "volume_level": {
                                "bit_shift": 8,
                                "bit_mask": 0xFF,
                                "range": (136, 255),
                                "audible_min": 136,
                                "audible_fallback": 255,
                            },
                            "tone": {
                                "bit_shift": 0,
                                "bit_mask": 0xFF,
                                "options": dict(_SR_TONES),
                                "audible_min": 1,
                                "audible_fallback": 2,
                            },
                        },
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_value": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_value_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.15 云防遥控器 =================
    # PDF v2.32 §2.6.15 云防遥控器（DEFED Key Fob，p.45）
    "SL_DF_BB": {
        "name": "云防遥控器（DEFED Key Fob）",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.45：V 的 type%2==1 为低电报警
                    "V": _low_battery_alarm_io(),
                    "eB1": {
                        "description": "arm_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                    "eB2": {
                        "description": "disarm_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                    "eB3": {
                        "description": "warning_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                    "eB4": {
                        "description": "home_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "V": battery_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.6.16 噪音感应器 =================
    # PDF v2.32 §2.6.16 噪音感应器（Noise Sensor，p.45-47）
    "SL_SC_CN": {
        "name": "噪音感应器(Noise Sensor)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.45：P1 的 type%2==1 为噪音超过告警门限
                    "P1": _alarm_threshold_binary_io("noise_alarm"),
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "noise_level",
                        "data_type": "noise_level",
                        "processor_type": "direct_value",
                        "device_class": "sound_pressure",
                        "unit_of_measurement": "dB",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    # PDF p.46：0xAABBCCDD，DD 门限、CC 超限次数、BB 采样次数、
                    # AA 持续时间（0.5 秒）
                    "P2_threshold": _cn_threshold_byte("noise_threshold", 0, "dB"),
                    "P2_over_count": _cn_threshold_byte("noise_over_count", 8),
                    "P2_sample_count": _cn_threshold_byte("noise_sample_count", 16),
                    "P2_alarm_duration": number_field(
                        "P2",
                        "noise_alarm_duration",
                        _CN_THRESHOLD,
                        shift=24,
                        mask=0xFF,
                        scale=0.5,
                        min_value=0,
                        max_value=127.5,
                        step=0.5,
                        unit="s",
                    ),
                    # PDF p.47：0xAABBCCDD，AABB 时长（0.1 秒，65535 一直持续）、
                    # CC 音量（0 无声）、DD 音频模式
                    "P3_duration": number_field(
                        "P3",
                        "siren_duration",
                        _KEEP_TYPE,
                        shift=16,
                        mask=0xFFFF,
                        scale=0.1,
                        min_value=0,
                        max_value=6553.5,
                        step=0.1,
                        unit="s",
                    ),
                    "P3_volume": number_field(
                        "P3",
                        "siren_volume",
                        _KEEP_TYPE,
                        shift=8,
                        mask=0xFF,
                        min_value=0,
                        max_value=255,
                    ),
                    "P4": {
                        "description": "noise_calibration",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min": -128,
                        "max": 127,
                        "step": 1,
                        "mode": "box",
                        "unit_of_measurement": "dB",
                        "commands": {"set_value": {"type": CMD_TYPE_SET_VAL}},
                    },
                },
            },
            "select": {
                "io_configs": {
                    "P3_tone": select_field(
                        "P3",
                        "noise_tone_mode",
                        _KEEP_TYPE,
                        _CN_TONE_MODES,
                        shift=0,
                        mask=0xFF,
                    ),
                },
            },
            "switch": {
                "io_configs": {
                    "P3": {
                        "description": "alarm_setting",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_config_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.7 空气净化器（AIR Purifier） =================
    # PDF v2.32 §2.7 空气净化器（p.49）
    "OD_MFRESH_M8088": {
        "name": "空气净化器",
        "category": "fan",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": switch_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "T": temperature_sensor_io(),
                    "H": humidity_sensor_io(),
                    "PM": {
                        "description": "PM2.5",
                        "data_type": "pm25",
                        "processor_type": "v_field",
                        "unit_of_measurement": "μg/m³",
                        "device_class": "pm25",
                        "state_class": "measurement",
                    },
                    "FL": {
                        "description": "filter_life",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "h",
                        "state_class": "measurement",
                    },
                    "UV": {
                        "description": "uv_index",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                    },
                    # PDF p.49 定义了 RM 的六个取值，但命令栏为空，所以 RM 只读
                    "RM": {
                        "description": "purifier_mode",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "device_class": "enum",
                        "value_map": {
                            0: "auto",
                            1: "fan_1",
                            2: "fan_2",
                            3: "fan_3",
                            4: "fan_max",
                            5: "sleep",
                        },
                        "translation_key": "purifier_mode",
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.12 智能报警器(CoSS版) =================
    # PDF v2.32 §2.12 智能报警器(CoSS版)（Smart Alarm(CoSS)，p.70）
    "SL_ALM": {
        "name": "智能报警器(CoSS版)",
        "category": "switch",
        "platforms": {
            # PDF p.70：P1 为 0xAABBCCDD，AABB 最高位 1 表示次数、否则秒数；
            # CC 音量只用高 4 位（0 表示用 P2 的音量）；DD 音频序号。
            # P2 音量有效位是 0xF0
            "select": {
                "io_configs": {
                    "P1_duration_mode": select_field(
                        "P1",
                        "alarm_duration_mode",
                        _KEEP_TYPE,
                        {0: "time", 1: "count"},
                        shift=31,
                        mask=1,
                    ),
                },
            },
            "number": {
                "io_configs": {
                    "P1_duration": number_field(
                        "P1",
                        "alarm_duration_value",
                        _KEEP_TYPE,
                        shift=16,
                        mask=0x7FFF,
                        min_value=0,
                        max_value=32767,
                    ),
                    "P1_volume": number_field(
                        "P1",
                        "alarm_playback_volume",
                        _KEEP_TYPE,
                        shift=12,
                        mask=0xF,
                        min_value=0,
                        max_value=15,
                    ),
                    "P1_tone": number_field(
                        "P1",
                        "alarm_tone_number",
                        _KEEP_TYPE,
                        shift=0,
                        mask=0xFF,
                        min_value=0,
                        max_value=255,
                    ),
                    "P2_volume": number_field(
                        "P2",
                        "alarm_volume",
                        _KEEP_TYPE,
                        shift=4,
                        mask=0xF,
                        min_value=0,
                        max_value=15,
                    ),
                },
            },
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "control",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_config_off": {"type": CMD_TYPE_SET_RAW_OFF},
                            "set_config_keep": {"type_from_state": True},
                        },
                    },
                    "P2": {
                        "description": "control",
                        "data_type": "volume_control",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "unmute": {"type": CMD_TYPE_ON, "val": 1},
                            "mute": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_volume": {"type_from_state": True},
                        },
                    },
                },
            },
        },
    },
}
