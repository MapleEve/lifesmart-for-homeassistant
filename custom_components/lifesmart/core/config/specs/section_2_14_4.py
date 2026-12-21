"""2.14.4 星玉温控面板(Nature Thermostat)

仓库规格 md「#### 2.14.4 星玉温控面板(Nature Thermostat)」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_TEMP_FCU,
    CMD_TYPE_SET_VAL,
)


def _valve_io() -> dict[str, Any]:
    """P2/P3 阀门状态 IO；每次调用返回全新的 dict。"""
    return {
        "description": "valve",
        "data_type": "valve_status",
        "processor_type": "direct_value",
        "device_class": "opening",
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_FCU": {
        "name": "星玉温控面板",
        "category": "climate",
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                        },
                    },
                    "P6": {
                        "description": "switch",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "commands": {"set_config": {"type": CMD_TYPE_SET_RAW_ON}},
                    },
                    "P7": {
                        "description": "mode",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {"set_config": {"type": CMD_TYPE_SET_VAL}},
                    },
                    "P8": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {"type": CMD_TYPE_SET_TEMP_FCU}
                        },
                    },
                    "P9": {
                        "description": "target_fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type": CMD_TYPE_SET_VAL,
                                "fan_modes": {
                                    "low": 15,
                                    "medium": 45,
                                    "high": 75,
                                    "auto": 101,
                                },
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
                    },
                    "P10": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                    },
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P2": _valve_io(),
                    "P3": _valve_io(),
                },
            },
        },
        "climate_config": {
            "template": "advanced_hvac",
            "hvac_modes": {
                "io_field": "P7",
                "modes": {
                    1: "auto",
                    2: "fan_only",
                    3: "cool",
                    4: "heat",
                    7: "heat",
                    8: "heat_cool",
                },
            },
            "temperature": {
                "target_io": "P8",
                "current_io": "P4",
                "range": [5, 35],
                "precision": 0.1,
            },
            "fan_modes": {
                "io_field": "P9",
                "status_io": "P10",
                "modes": {
                    15: "low",
                    45: "medium",
                    75: "high",
                    101: "auto",
                },
            },
        },
    },
}
