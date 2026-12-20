"""2.9.5 空调控制面板（AIR Board）

仓库规格 md「#### 2.9.5 空调控制面板（AIR Board）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_UACCB": {
        "name": "空调控制面板",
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
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type": CMD_TYPE_SET_CONFIG,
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
                                "type": CMD_TYPE_SET_TEMP_DECIMAL,
                            },
                        },
                    },
                    "P4": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_fan_speed": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P6": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
