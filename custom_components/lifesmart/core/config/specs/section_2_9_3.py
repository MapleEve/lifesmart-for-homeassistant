"""2.9.3 地暖温控器（Thermostat）

仓库规格 md「#### 2.9.3 地暖温控器（Thermostat）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_CONFIG

DEVICES: Final[dict[str, dict[str, Any]]] = {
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
                "precision": 0.1,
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
                    "P3": {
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
                        "description": "switch",
                        "data_type": "binary_switch",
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
