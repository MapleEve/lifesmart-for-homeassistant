"""2.9.8 星玉地暖（Smart Controller）

仓库规格 md「#### 2.9.8 星玉地暖（Smart Controller）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_CONFIG

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_DN": {
        "name": "星玉地暖",
        "category": "climate",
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
                    "P2": {
                        "description": "mode",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                    "P8": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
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
