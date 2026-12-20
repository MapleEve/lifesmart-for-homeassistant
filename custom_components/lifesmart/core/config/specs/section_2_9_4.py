"""2.9.4 风机盘管（Fan Coil Unit）

仓库规格 md「#### 2.9.4 风机盘管（Fan Coil Unit）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_CONFIG

DEVICES: Final[dict[str, dict[str, Any]]] = {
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
            "temperature": {
                "target_io": "P4",
                "current_io": "P5",
                "range": [10, 35],
                "precision": 0.1,
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "sl_cp_air",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_config": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                    "P4": {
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
                    "P2": {
                        "description": "valve",
                        "data_type": "valve_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "opening",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                    },
                    "P5": {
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
