"""
LifeSmart 设备规格汇总入口
由 @MapleEve 初始创建和维护

已归类整理的规格来自 specs/ 的 10 个设备品类模块，其余是未见官方 IO 表的余量；
本模块把两者合成为 _RAW_DEVICE_DATA，并导出生产与测试使用的全部规格名字。
规格是纯 Python 数据，不依赖 Home Assistant。
"""

from typing import Dict, Any

from .specs import CATEGORY_DEVICES
from .specs.command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_PRESS,
)

# 总设备数量
TOTAL_DEVICES = 128

# 余量按规格章节顺序排列，各章节批迁出到 specs/。
_UNSPLIT_DEVICES: dict[str, dict[str, Any]] = {
    # ================= 2.2 开关系列 (Switch Series) =================
    # 2.2.3.5 环境传感器 B1 系列 (Environmental Sensor B1 Series)
    # 规格 PDF（v2.32）没有这个型号的 IO 表，以下配置没有规格依据，不计为已验收。
    "SL_SC_B1": {
        "name": "高级环境传感器",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "T": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "conversion": "val_div_10",
                                      "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                    "H": {
                        "description": "humidity",
                        "data_type": "humidity",
                        "conversion": "val_div_10",
                                      "processor_type": "val_div_10",
                        "device_class": "humidity",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                    "CO2": {
                        "description": "co2_concentration",
                        "data_type": "co2_concentration",
                        "processor_type": "v_field",
                        "device_class": "carbon_dioxide",
                        "unit_of_measurement": "ppm",
                        "state_class": "measurement",
                    },
                    "TVOC": {
                        "description": "tvoc_concentration",
                        "data_type": "tvoc_concentration",
                        "conversion": "val_div_1000",
                                      "processor_type": "val_div_1000",
                        "device_class": "volatile_organic_compounds",
                        "unit_of_measurement": "mg/m³",
                        "state_class": "measurement",
                    },
                    "V": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    # 2.2.4 随心开关按钮系列 (Button Switch Series)
    # 规格 PDF（v2.32）没有这个型号的 IO 表，以下配置没有规格依据，不计为已验收。
    "SL_P_B": {
        "name": "随心按键",
        "category": "button",
        "platforms": {
            "event": {
                "io_configs": {
                    "B": {
                        "description": "button_event",
                        "data_type": "button_state",
                        "conversion": "direct_value",
                                      "processor_type": "direct_value",
                        "device_class": "button",
                        "event_types": ["button_press"],
                        "event_value_map": {1: "button_press"},
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "V": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    "SL_SC_CV": {
        "name": "语音小Q",
        "official_name": "语音小Q",
        "category": "voice_assistant",
        # 官方文档仅在附录索引列出设备名称，未给出可映射到HA平台的IO属性表；不得保留旧的未溯源P1 switch。
        "platforms": {},
    },
    # ================= 第三方设备 (Third-party Devices) =================
    # 规格 PDF 第 82 页只有设备名称，没有 IO 表；以下配置没有规格依据，不计为已验收。
    "V_HG_L": {
        "name": "极速开关组",
        "official_name": "极速开关组",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                    "L2": {
                        "description": "switch_2",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                    "L3": {
                        "description": "switch_3",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                }
            },
        },
    },
    # 规格 PDF 第 82 页只有设备名称，没有 IO 表；以下配置没有规格依据，不计为已验收。
    "V_HG_XX": {
        "name": "极速虚拟设备",
        "official_name": "极速虚拟设备",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                }
            },
        },
    },
    # 规格 PDF（v2.32）没有这个型号，以下没有规格依据，依据是 main 的行为；
    # issue #137 的设备清单里有这个型号，但没有 IO 数据。
    # 按设备实际上报的 L 口与 P 口建开关，状态看 type 奇偶，开、关、点动命令与 main 一致，
    # 点动的 val 在运行时按时长覆盖。
    "V_IND_S": {
        "name": "工业传感器",
        "official_name": "工业传感器",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L*": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "press": {"type": CMD_TYPE_PRESS, "val": 2},
                        },
                    },
                    "P*": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "press": {"type": CMD_TYPE_PRESS, "val": 2},
                        },
                    },
                },
            },
        },
    },
    # ================= 2.11 摄像头系列 (Camera Series) =================
    # 基于官方文档2.13摄像头系列规格
    # 基础设备类型: cam，通过dev_rt属性区分具体型号
    # 规格 PDF 第 82 页只有设备名称，没有 IO 表；以下配置没有规格依据，不计为已验收。
    "LSSSMINIV1": {
        "name": "多功能报警器",
        "official_name": "多功能报警器",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "control",
                        "data_type": "infrared_light",
                        "conversion": "type_bit_0",
                                      "processor_type": "type_bit_0_switch",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                }
            },
            "binary_sensor": {
                "io_configs": {
                    "P2": {
                        "description": "motion",
                        "data_type": "motion_status",
                        "processor_type": "motion_sensor",
                        "device_class": "motion",
                    },
                }
            },
            "sensor": {
                "io_configs": {
                    "P3": {
                        "description": "illuminance",
                        "data_type": "illuminance",
                        "processor_type": "v_field",
                        "device_class": "illuminance",
                        "unit_of_measurement": "lx",
                        "state_class": "measurement",
                    },
                    "P4": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                }
            },
        },
    },
    # 依据 DEFED Keypad 键盘 PDF 第 5 页 2.1.1 的 IO 表（名称见规格 PDF 第 81 页）。
    # 同页起 2.1.2 的 9 个 P 属性（心跳、设备配置等）本集成不做。
    "SL_DF_KP": {
        "name": "云防KeyPad（DEFED KeyPad）",
        "official_name": "云防KeyPad (DEFED KeyPad)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # V 的 type%2==1 表示低电报警
                    "V": {
                        "description": "low_battery",
                        "data_type": "battery",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "battery",
                    },
                    "TR": {
                        "description": "tamper",
                        "data_type": "tamper_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "tamper",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    # val 是最近一次事件的键盘用户编号
                    "EVT": {
                        "description": "last_event_user_id",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                    },
                    "T": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                    "V": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                    # 辅助供电：键盘 PDF 没有写取值，只给原始值
                    "V_DC": {
                        "description": "auxiliary_power",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "entity_registry_enabled_default": False,
                    },
                },
            },
        },
    },
    # 依据官方 DEFED 本地 Web 接口 PDF §2.5（第 15-16 页）的 IO 表。
    # 第 16 页的 2 个 P 属性（P_HC、P_tHC）本集成不做，口径同 SL_DF_KP。
    # 全部 IO 按需建诊断实体，避免未上报口产生多余实体；
    # V_POE 与 V_DC 的 type%2==1 表示无供电，语义为供电异常（problem）。
    "V_SI": {
        "name": "网关状态指示",
        "official_name": "网关状态指示 (GateWay Status Indicator)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # type%2==1 表示正在充电
                    "C": {
                        "description": "charging_status",
                        "data_type": "charging_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "battery_charging",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_charging",
                        "only_if_reported": True,
                    },
                    # type%2==1 表示触发防拆警报
                    "TR": {
                        "description": "tamper",
                        "data_type": "tamper_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "tamper",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_tamper",
                        "only_if_reported": True,
                    },
                    # V_BAT 的 type%2==1 表示低电报警
                    "V_BAT": {
                        "description": "low_battery",
                        "data_type": "battery",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "battery",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_low_battery",
                        "only_if_reported": True,
                    },
                    # type%2==1 表示没有 POE 供电（反向语义，不可用 power 类）
                    "V_POE": {
                        "description": "poe_power_loss",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_poe_power_loss",
                        "only_if_reported": True,
                    },
                    # type%2==1 表示没有 DC 供电（反向语义，不可用 power 类）
                    "V_DC": {
                        "description": "dc_power_loss",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_dc_power_loss",
                        "only_if_reported": True,
                    },
                    # 以下 5 个连接状态均为 type%2==1 表示异常
                    "S_CON": {
                        "description": "connection_fault",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_connection_fault",
                        "only_if_reported": True,
                    },
                    "S_ETH0": {
                        "description": "ethernet_fault",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_ethernet_fault",
                        "only_if_reported": True,
                    },
                    "S_WLAN0": {
                        "description": "wifi_fault",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_wifi_fault",
                        "only_if_reported": True,
                    },
                    "S_CEL0": {
                        "description": "cellular_fault",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_cellular_fault",
                        "only_if_reported": True,
                    },
                    "S_ETH1": {
                        "description": "secondary_ethernet_fault",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_secondary_ethernet_fault",
                        "only_if_reported": True,
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    # PDF 第 15 页只定义 val/100（单位 V），未定义 v 字段；
                    # 使用 direct_value + scale=0.01 只读 val，避免把 v 当电压
                    "V_BAT": {
                        "description": "battery_voltage",
                        "data_type": "voltage",
                        "processor_type": "direct_value",
                        "scale": 0.01,
                        "device_class": "voltage",
                        "unit_of_measurement": "V",
                        "state_class": "measurement",
                        "entity_category": "diagnostic",
                        "translation_key": "gateway_battery_voltage",
                        "only_if_reported": True,
                    },
                },
            },
        },
    },
    "cam": {
        "name": "摄像头",
        "camera": {
            "stream": {
                "description": "camera_stream",
                "data_type": "camera_stream",
                "conversion": "camera_url",
            }
        },
        "dev_rt_variants": {
            "LSCAM:LSCAMV1": {
                "name": "FRAME摄像头",
                "supported_ios": ["M", "V", "CFST"],
            },
            "LSCAM:LSICAMEZ1": {
                "name": "户外摄像头",
                "supported_ios": ["M"],
            },
            "LSCAM:LSICAMEZ2": {
                "name": "户外摄像头",
                "supported_ios": ["M"],
            },
            "LSCAM:LSLKCAMV1": {
                "name": "视频门锁摄像头",
                "supported_ios": ["M"],
            },
            "LSCAM:LSICAMGOS1": {
                "name": "高清摄像头",
                "supported_ios": ["M"],
                "model_key_support": {
                    "0xd2": "高清摄像头",
                    "0xda": "云视户外摄像头",
                    "0xdb": "云瞳室内摄像头",
                    "0xdc": "云瞳室外摄像头",
                },
            },
        },
        "binary_sensor": {
            "M": {
                "description": "motion",
                "data_type": "motion_detection",
                "conversion": "direct_value",
                "device_class": "motion",
            },
        },
        "sensor": {
            "V": {
                "description": "voltage",
                "data_type": "battery",
                "conversion": "v_field",
                "device_class": "battery",
                "unit_of_measurement": "%",
                "state_class": "measurement",
                "availability_condition": "dev_rt == 'LSCAM:LSCAMV1'",
            },
            "CFST": {
                "description": "status",
                "data_type": "camera_status",
                "conversion": "direct_value",
                "availability_condition": "dev_rt == 'LSCAM:LSCAMV1'",
            },
        },
    },
}


# ================= 测试设备配置 =================
# 仅用于测试环境的虚拟设备配置。生产导出的 DEVICE_SPECS_DATA 不包含该条目；
# 测试如需显式访问虚拟/原始数据，应使用 VIRTUAL_TEST_DEVICE_SPEC、
# TEST_DEVICE_SPECS_DATA 或 _RAW_DEVICE_DATA。
VIRTUAL_TEST_DEVICE_SPEC: Dict[str, Any] = {
    "name": "虚拟测试设备",
    "sensor": {
        "TEST": {
            "description": "hs",
            "data_type": "generic",
            "conversion": "val_field",
            "state_class": "measurement",
        },
    },
}

# 原始规格：品类模块在前、余量在后，末尾是测试条目。
_RAW_DEVICE_DATA = {
    **CATEGORY_DEVICES,
    **_UNSPLIT_DEVICES,
    "VIRTUAL_TEST": VIRTUAL_TEST_DEVICE_SPEC,
}


def _is_strict_production_device_id(device_id: str) -> bool:
    """生产 strict corpus：大写设备键，排除显式测试/示例项。"""
    return device_id.isupper() and device_id != "VIRTUAL_TEST"


# 导出设备数据和配置供生产外部使用：仅 strict production corpus。
DEVICE_SPECS_DATA: Dict[str, Dict[str, Any]] = {
    device_id: spec
    for device_id, spec in _RAW_DEVICE_DATA.items()
    if _is_strict_production_device_id(device_id)
}

# 测试显式原始/虚拟数据入口；不得用于生产面导出。
TEST_DEVICE_SPECS_DATA = _RAW_DEVICE_DATA


def get_device_data(device_id: str) -> Dict[str, Any]:
    """获取生产设备的数据；不返回 VIRTUAL_TEST 或 lowercase 示例项。"""
    return DEVICE_SPECS_DATA.get(device_id, {})


def get_all_device_ids() -> list:
    """获取所有生产设备ID列表。"""
    return list(DEVICE_SPECS_DATA.keys())


def get_raw_device_data(device_id: str) -> Dict[str, Any]:
    """测试/审计专用：获取原始设备数据（包含 VIRTUAL_TEST 和 lowercase 示例项）。"""
    return _RAW_DEVICE_DATA.get(device_id, {})


def get_all_raw_device_ids() -> list:
    """测试/审计专用：获取全部原始设备ID列表。"""
    return list(_RAW_DEVICE_DATA.keys())


def get_device_count() -> int:
    """获取生产 strict 设备总数（大写设备键，排除测试/示例项）。"""
    return len(DEVICE_SPECS_DATA)


# [共享映射表说明]
# 设备规格自带平台命令映射。
# 以下常量仅保留为显式共享 HVAC 模式映射表，供 climate.py 与 client_base.py 按键直接访问。

LIFESMART_F_HVAC_MODE_MAP = {
    1: "auto",
    2: "fan_only",
    3: "cool",
    4: "heat",
}
REVERSE_F_HVAC_MODE_MAP = {v: k for k, v in LIFESMART_F_HVAC_MODE_MAP.items()}

LIFESMART_HVAC_MODE_MAP = {
    1: "auto",
    2: "fan_only",
    3: "cool",
    4: "heat",
    5: "dry",
    7: "heat",
    8: "heat_cool",
}
REVERSE_LIFESMART_HVAC_MODE_MAP = {
    "auto": 1,
    "fan_only": 2,
    "cool": 3,
    "heat": 4,
    "dry": 5,
    "heat_cool": 8,
}

LIFESMART_CP_AIR_HVAC_MODE_MAP = {
    0: "cool",
    1: "heat",
    2: "fan_only",
}
REVERSE_LIFESMART_CP_AIR_HVAC_MODE_MAP = {
    v: k for k, v in LIFESMART_CP_AIR_HVAC_MODE_MAP.items()
}

# 导出设备数据和配置供外部使用
# DEVICE_SPECS_DATA is intentionally production-facing only; VIRTUAL_TEST remains
# available via TEST_DEVICE_SPECS_DATA / VIRTUAL_TEST_DEVICE_SPEC / _RAW_DEVICE_DATA.
