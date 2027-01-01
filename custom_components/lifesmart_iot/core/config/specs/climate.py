"""温控器系列设备规格（PDF v2.32 §2.9）。

包含 8 个规格小节共 8 个型号：
- §2.9.1 智控器空调面板（V_AIR_P）
- §2.9.2 新风系统（SL_TR_ACIPM）
- §2.9.3 地暖温控器（SL_CP_DN）
- §2.9.4 风机盘管（SL_CP_AIR）
- §2.9.5 空调控制面板（SL_UACCB）
- §2.9.6 温控阀门（SL_CP_VL）
- §2.9.7 艾弗纳 KV11（V_FRESH_P）
- §2.9.8 星玉地暖（SL_DN）
"""

from typing import Any, Final

from ._builders import (
    battery_sensor_io,
    build_v_air_p_climate_config,
    build_v_air_p_climate_ios,
    switch_io,
    temperature_sensor_io,
    valve_binary_io,
)
from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)


def _bit_temp_number(
    description: str,
    shift: int,
    mask: int,
    scale: float,
    offset: float,
    limits: tuple[float, float],
    device_class: str = "temperature_delta",
    io: str = "P1",
) -> dict[str, Any]:
    """温控器配置 IO 中温度类位段的数值配置：数值 = 位段 * scale + offset。"""
    return {
        "description": description,
        "data_type": "config_bitmask",
        "processor_type": "direct_value",
        "io": io,
        "bit_shift": shift,
        "bit_mask": mask,
        "scale": scale,
        "offset": offset,
        "min": limits[0],
        "max": limits[1],
        "step": scale,
        "mode": "box",
        "device_class": device_class,
        "unit_of_measurement": "°C",
        "entity_category": "config",
        "translation_key": description,
        "commands": {"set_value": {"type_from_state": True}},
    }


def _bit_switch(description: str, bit: int, io: str = "P1") -> dict[str, Any]:
    """温控器配置 IO 中单比特开关配置；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "binary_switch",
        "processor_type": "direct_value",
        "io": io,
        "bit": bit,
        "entity_category": "config",
        "translation_key": description,
        "commands": {
            "on": {"type_from_state": True},
            "off": {"type_from_state": True},
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.33 §2.9.1 智控器空调面板 =================
    # PDF v2.33 §2.9.1 智控器空调面板（Central AIR Board，p.54）：
    # MODE、F、tT 下发时 type 保持原样，当前 type 未知时用同页写明的
    # 0xCE、0xCE、0x88。PDF 未给目标温度范围，仅用于 HA UI 范围（10 至 35）。
    "V_AIR_P": {
        "name": "智控器空调面板",
        "category": "climate",
        "climate_config": build_v_air_p_climate_config(),
        "platforms": {
            "climate": {
                "io_configs": build_v_air_p_climate_ios(),
            },
        },
    },
    # ================= PDF v2.33 §2.9.2 新风系统 =================
    # PDF v2.33 §2.9.2 新风系统（Fresh Air System，p.54-55）：
    # P1 的 bit13-14 是工作模式（自动、手动、定时），开关机看 type 最低位；
    # 风速只在手动模式下设置有效。P1、P2 下发配置时 type 保持当前值。
    # P3 设置 VOC 标为 RW，但第 55 页下发命令栏只给出换算关系、未写明 type，
    # 按只读诊断传感器暴露。
    "SL_TR_ACIPM": {
        "name": "新风系统",
        "category": "climate",
        "climate_config": {
            "template": "fan_hvac",
            "power_mode": "fan_only",
            "preset_modes": {
                "io_field": "P1",
                "bit_shift": 13,
                "bit_mask": 3,
                "modes": {
                    1: "auto",
                    2: "manual",
                    3: "timer",
                },
            },
            "fan_modes": {
                "io_field": "P2",
                "modes": {
                    0: "off",
                    1: "low",
                    2: "medium",
                    3: "high",
                },
                "requires_preset": "manual",
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "sl_tr_acipm",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_mode": {"type_from_state": True},
                        },
                    },
                    "P2": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type_from_state": True,
                                "fan_modes": {
                                    "off": 0,
                                    "low": 1,
                                    "medium": 2,
                                    "high": 3,
                                },
                            },
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    # PDF v2.33 §2.9.2 p.55：P3 设置 VOC 标为 RW，但命令栏未写明 type，按只读诊断传感器暴露
                    "P3": {
                        "description": "set_VOC",
                        "data_type": "voc_concentration",
                        "processor_type": "val_div_10",
                        "device_class": "volatile_organic_compounds_parts",
                        "unit_of_measurement": "ppm",
                        "entity_category": "diagnostic",
                        "translation_key": "voc_setpoint",
                    },
                    "P4": {
                        "description": "VOC",
                        "data_type": "voc_concentration",
                        "processor_type": "val_div_10",
                        "device_class": "volatile_organic_compounds_parts",
                        "unit_of_measurement": "ppm",
                        "state_class": "measurement",
                    },
                    "P5": {
                        "description": "PM2.5",
                        "data_type": "pm25",
                        "processor_type": "v_field",
                        "device_class": "pm25",
                        "unit_of_measurement": "μg/m³",
                        "state_class": "measurement",
                    },
                    "P6": temperature_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.33 §2.9.3 地暖温控器 =================
    # PDF v2.33 §2.9.3 地暖温控器（Thermostat，p.55-56 表 2-17-1）：
    # 开关机看 P1 的 type 最低位，P1 的 val 按位段存放配置，修改时 type 保持
    # 当前值、其余位保留。bit18-17 控温模式与 bit16-15 时段模式只有名称、没有
    # 取值定义，不建实体。P2 继电器开关标为 RW，但第 55 页的下发命令一栏是空的，
    # 按只读诊断二元传感器暴露，不下发命令。
    "SL_CP_DN": {
        "name": "地暖温控器",
        "category": "climate",
        "climate_config": {
            "template": "floor_heating",
            "hvac_modes": {
                "io_field": "P1",
                "bit_shift": 31,
                "bit_mask": 1,
                "modes": {
                    0: "heat",
                    1: "auto",
                },
            },
            "temperature": {
                "target_io": "P3",
                "current_io": "P4",
                "range": [5, 40],
                "precision": 0.5,
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "sl_cp_dn",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config": {"type_from_state": True},
                        },
                    },
                    "P3": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {"type_from_state": True},
                        },
                    },
                },
            },
            "binary_sensor": {
                "io_configs": {
                    # PDF v2.33 §2.9.3 p.55：P2 继电器开关标为 RW，但下发命令栏为空，按只读诊断暴露
                    "P2": {
                        "description": "relay",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "running",
                        "entity_category": "diagnostic",
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P1_anti_freeze": _bit_switch("anti_freeze", 2),
                    "P1_power_restore": _bit_switch("power_restore", 1),
                    "P1_backlight": _bit_switch("backlight", 0),
                },
            },
            "number": {
                "io_configs": {
                    "P1_limit_temp": _bit_temp_number(
                        "temperature_limit", 19, 0x3F, 1, 40, (40, 103), "temperature"
                    ),
                    "P1_outer_probe_diff": _bit_temp_number(
                        "outer_probe_diff", 11, 0xF, 0.2, -2, (-2.0, 1.0)
                    ),
                    "P1_inner_probe_diff": _bit_temp_number(
                        "inner_probe_diff", 8, 0x7, 0.2, -2, (-2.0, -0.6)
                    ),
                    "P1_temp_correction": _bit_temp_number(
                        "temperature_correction", 3, 0x1F, 0.5, 5, (5, 20.5)
                    ),
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": temperature_sensor_io(),
                    "P5": temperature_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.33 §2.9.4 风机盘管 =================
    # PDF v2.33 §2.9.4 风机盘管（Fan Coil Unit，p.57 表 2-18-1）：
    # 开关机看 P1 的 type 最低位，P1 的 val 按位段存放模式、风速与配置，修改时
    # type 保持当前值、其余位保留。P4 目标温度标为 RW，但第 57 页下发命令栏
    # 为空，按只读诊断传感器暴露。
    "SL_CP_AIR": {
        "name": "风机盘管",
        "category": "climate",
        "climate_config": {
            "template": "fan_coil",
            "hvac_modes": {
                "io_field": "P1",
                "bit_shift": 13,
                "bit_mask": 3,
                "modes": {
                    0: "cool",
                    1: "heat",
                    2: "fan_only",
                },
            },
            "fan_modes": {
                "io_field": "P1",
                "bit_shift": 15,
                "bit_mask": 3,
                "modes": {
                    0: "auto",
                    1: "low",
                    2: "medium",
                    3: "high",
                },
            },
            "temperature": {"current_io": "P5"},
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "sl_cp_air",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config": {"type_from_state": True},
                        },
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P1_outer_probe_diff": _bit_temp_number(
                        "outer_probe_hysteresis", 8, 0x1F, 0.5, 0, (0, 15.5)
                    ),
                    "P1_temp_correction": _bit_temp_number(
                        "temperature_correction", 3, 0x1F, 0.5, 5, (5, 20.5)
                    ),
                },
            },
            "switch": {
                "io_configs": {
                    "P1_power_restore": _bit_switch("power_restore", 2),
                    "P1_backlight": _bit_switch("backlight", 1),
                    "P1_fan_fn": _bit_switch("fan_fn", 0),
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P2": valve_binary_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "device_class": "enum",
                        "value_map": {0: "auto", 1: "low", 2: "medium", 3: "high"},
                        "translation_key": "fan_speed",
                    },
                    # PDF v2.33 §2.9.4 p.57：P4 目标温度标为 RW，但下发命令栏为空，
                    # 按只读诊断传感器暴露
                    "P4": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "entity_category": "diagnostic",
                        "translation_key": "target_temperature",
                    },
                    "P5": temperature_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.33 §2.9.5 空调控制面板 =================
    # PDF v2.33 §2.9.5 空调控制面板（AIR Board，p.58）：
    # P2、P3、P4 下发时 type 保持原样，当前 type 未知时用同页写明的
    # 0xCE、0x88、0xCE。PDF 未给目标温度范围，仅用于 HA UI 范围（10 至 35）。
    "SL_UACCB": {
        "name": "空调控制面板",
        "category": "climate",
        "climate_config": {
            "template": "standard_hvac",
            "hvac_modes": {
                "io_field": "P2",
                "modes": {
                    1: "auto",
                    2: "fan_only",
                    3: "cool",
                    4: "heat",
                    5: "dry",
                },
            },
            "temperature": {
                "target_io": "P3",
                "current_io": "P6",
                "range": [10, 35],
                "precision": 0.1,
            },
            "fan_modes": {
                "io_field": "P4",
                "modes": {15: "low", 45: "medium", 75: "high"},
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": switch_io(),
                    "P2": {
                        "description": "mode",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type_from_state": True,
                                "fallback_type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                    "P3": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {
                                "type_from_state": True,
                                "fallback_type": CMD_TYPE_SET_TEMP_DECIMAL,
                            },
                        },
                    },
                    "P4": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_fan_speed": {
                                "type_from_state": True,
                                "fallback_type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P6": temperature_sensor_io(),
                },
            },
        },
    },
    # ================= PDF v2.33 §2.9.6 温控阀门 =================
    # PDF v2.33 §2.9.6 温控阀门（Thermostat Valve，p.58-59 表 2-19-1）：
    # 开关机看 P1 的 type 最低位，val 的 bit2-1 为模式（手动、节能、自动），
    # bit0 为儿童锁。P1、P3 下发时 type 保持当前值，PDF 没有给出数值，未知时
    # 不下发。PDF 未给目标温度范围，仅用于 HA UI 范围（5 至 35）。
    "SL_CP_VL": {
        "name": "温控阀门",
        "category": "climate",
        "climate_config": {
            "template": "thermostat_valve",
            "hvac_modes": {
                "io_field": "P1",
                "bit_shift": 1,
                "bit_mask": 3,
                "modes": {
                    0: "heat",
                    1: "heat",
                    2: "auto",
                },
            },
            "preset_modes": {
                "io_field": "P1",
                "bit_shift": 1,
                "bit_mask": 3,
                "modes": {
                    0: "manual",
                    1: "eco",
                },
            },
            "temperature": {
                "target_io": "P3",
                "current_io": "P4",
                "range": [5, 35],
                "precision": 0.1,
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "turn_on_switch",
                        "data_type": "hvac_mode",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config": {"type_from_state": True},
                        },
                    },
                    "P3": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {"type_from_state": True},
                        },
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P1_child_lock": _bit_switch("child_lock", 0),
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": temperature_sensor_io(),
                    "P5": {
                        "description": "alarm",
                        "data_type": "alarm_status",
                        "processor_type": "bitmask_alarm_value",
                    },
                    "P6": battery_sensor_io(),
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P5": {
                        "description": "status",
                        "data_type": "alarm_status",
                        "processor_type": "security_alarm",
                        "device_class": "problem",
                        "attribute_generator": "bitmask_alarm_attributes",
                        "attribute_config": {
                            "bit_mapping": {
                                "high_temp_protection": 1 << 0,
                                "low_temp_protection": 1 << 1,
                                "internal_sensor_fault": 1 << 2,
                                "external_sensor_fault": 1 << 3,
                                "low_battery": 1 << 4,
                                "device_offline": 1 << 5,
                            },
                        },
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.9.7 艾弗纳 KV11 =================
    # PDF v2.32 §2.9.7 艾弗纳 KV11（Controlador EFFNER KV11，p.59-60）：
    # MODE 的 0-1 位与 2-3 位各是一个两位字段，页上写的 0x01、0x10 是字段的
    # 二进制写法（01 为 1，10 为 2）。两位字段最大为 3，按十六进制读 0x10 是 16，
    # 既不在 0-1 位也不在 2-3 位；两个字段写的是同一组 01、10，其余的 00、11
    # 对应同页的「其它值则为未知」。MODE、F1、F2 下发时 type 保持当前值，
    # PDF 没有给出数值，未知时不下发。
    "V_FRESH_P": {
        "name": "艾弗纳KV11新风控制器",
        "category": "climate",
        "climate_config": {
            "template": "fresh_air",
            "power_mode": "fan_only",
            "preset_modes": {
                "io_field": "MODE",
                "bit_shift": 0,
                "bit_mask": 0b11,
                "modes": {
                    0b01: "manual",
                    0b10: "timer",
                },
            },
            "fan_modes": {
                "io_field": "F1",
                "modes": {0: "off", 15: "low", 45: "medium", 75: "high"},
            },
            "temperature": {"current_io": "T"},
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "O": switch_io(),
                    "MODE": {
                        "description": "mode",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_mode": {"type_from_state": True},
                        },
                    },
                    "F1": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_fan_speed": {
                                "type_from_state": True,
                                "fan_modes": {
                                    "off": 0,
                                    "low": 15,
                                    "medium": 45,
                                    "high": 75,
                                },
                            },
                        },
                    },
                },
            },
            "select": {
                "io_configs": {
                    "F2": {
                        "description": "exhaust_fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "options": {0: "off", 15: "low", 45: "medium", 75: "high"},
                        "value_ranges": [
                            (0, 1, "off"),
                            (1, 30, "low"),
                            (30, 65, "medium"),
                            (65, None, "high"),
                        ],
                        "translation_key": "exhaust_fan_speed",
                        "commands": {"set_fan_speed": {"type_from_state": True}},
                    },
                    "MODE_function": {
                        "description": "mode_function",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "io": "MODE",
                        "bit_shift": 2,
                        "bit_mask": 0b11,
                        "options": {0b01: "heat_exchange", 0b10: "anti_frost"},
                        "translation_key": "mode_function",
                        "commands": {"set_mode": {"type_from_state": True}},
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "T": temperature_sensor_io("ambient_temperature"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.9.8 星玉地暖 =================
    # PDF v2.32 §2.9.8 星玉地暖（Smart Controller，p.60-61）：
    # P2 的 val 按位段存放温度限制、回差与控温模式；P2、P8 下发时 type 保持
    # 当前值，PDF 没有给出数值，未知时不下发。没有模式 IO，开机即制热。目标温度
    # 范围 PDF 没有给出，取 HA 默认的 7 至 35。P3 的 val 是电量统计，但编码与
    # 附录 3.4.1 的浮点判定矛盾、单位也没有写，不建实体。
    "SL_DN": {
        "name": "星玉地暖",
        "category": "climate",
        "climate_config": {
            "template": "floor_heating",
            "power_mode": "heat",
            "temperature": {
                "target_io": "P8",
                "current_io": "P4",
                "range": [7, 35],
                "precision": 0.5,
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": switch_io(),
                    "P8": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {"type_from_state": True},
                        },
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2_temp_limit": _bit_temp_number(
                        "temperature_limit",
                        0,
                        0x3F,
                        1,
                        17,
                        (17, 80),
                        "temperature",
                        io="P2",
                    ),
                    "P2_hysteresis": _bit_temp_number(
                        "hysteresis",
                        6,
                        0xF,
                        0.5,
                        0.5,
                        (0.5, 8.0),
                        "temperature_delta",
                        io="P2",
                    ),
                },
            },
            "select": {
                "io_configs": {
                    "P2_control_mode": {
                        "description": "control_mode",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "io": "P2",
                        "bit_shift": 10,
                        "bit_mask": 0b11,
                        "options": {0: "in", 1: "in", 2: "out", 3: "all"},
                        "entity_category": "config",
                        "translation_key": "control_mode",
                        "commands": {"set_value": {"type_from_state": True}},
                    },
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P3": valve_binary_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": temperature_sensor_io(),
                    "P9": temperature_sensor_io(),
                },
            },
        },
    },
}
