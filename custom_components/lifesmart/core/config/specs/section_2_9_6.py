"""2.9.6 温控阀门（Thermostat Valve）

仓库规格 md「#### 2.9.6 温控阀门（Thermostat Valve）」一节的设备规格。

PDF v2.32 第 58-59 页（表 2-19-1）：开关机看 P1 的 type 最低位，val 的 bit2-1 为模式
（手动、节能、自动），bit0 为儿童锁。P1、P3 下发时 type 保持当前值，PDF 没有给出数值，
未知时不下发。目标温度范围沿用 main 的 5 至 35。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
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
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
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
                    "P1_child_lock": {
                        "description": "child_lock",
                        "data_type": "binary_switch",
                        "processor_type": "direct_value",
                        "io": "P1",
                        "bit": 0,
                        "entity_category": "config",
                        "translation_key": "child_lock",
                        "commands": {
                            "on": {"type_from_state": True},
                            "off": {"type_from_state": True},
                        },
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
                    "P5": {
                        "description": "alarm",
                        "data_type": "alarm_status",
                        "processor_type": "direct_value",
                    },
                    "P6": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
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
}
