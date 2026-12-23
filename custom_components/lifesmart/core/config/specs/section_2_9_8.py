"""2.9.8 星玉地暖（Smart Controller）

仓库规格 md「#### 2.9.8 星玉地暖（Smart Controller）」一节的设备规格。

PDF v2.32 第 60-61 页：P2 的 val 按位段存放温度限制、回差与控温模式；P2、P8 下发时
type 保持当前值，PDF 没有给出数值，未知时不下发。没有模式 IO，开机即制热。目标温度
范围 PDF 没有给出，取 HA 默认的 7 至 35。P3 的 val 是电量统计，但编码与附录 3.4.1 的
浮点判定矛盾、单位也没有写，不建实体。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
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
                    "P1": {
                        "description": "switch",
                        "data_type": "binary_switch",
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
                    "P2_temp_limit": {
                        "description": "temperature_limit",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "io": "P2",
                        "bit_shift": 0,
                        "bit_mask": 0x3F,
                        "scale": 1,
                        "offset": 17,
                        "min": 17,
                        "max": 80,
                        "step": 1,
                        "mode": "box",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "entity_category": "config",
                        "translation_key": "temperature_limit",
                        "commands": {"set_value": {"type_from_state": True}},
                    },
                    "P2_hysteresis": {
                        "description": "hysteresis",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "io": "P2",
                        "bit_shift": 6,
                        "bit_mask": 0xF,
                        "scale": 0.5,
                        "offset": 0.5,
                        "min": 0.5,
                        "max": 8.0,
                        "step": 0.5,
                        "mode": "box",
                        "device_class": "temperature_delta",
                        "unit_of_measurement": "°C",
                        "entity_category": "config",
                        "translation_key": "hysteresis",
                        "commands": {"set_value": {"type_from_state": True}},
                    },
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
                    "P3": {
                        "description": "valve",
                        "data_type": "valve_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "opening",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                    "P9": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
