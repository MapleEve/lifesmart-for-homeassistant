"""2.9.6 温控阀门（Thermostat Valve）

仓库规格 md「#### 2.9.6 温控阀门（Thermostat Valve）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_CP_VL": {
        "name": "温控阀门",
        "category": "climate",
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
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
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
                        "processor_type": "v_field",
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
                    },
                },
            },
        },
    },
}
