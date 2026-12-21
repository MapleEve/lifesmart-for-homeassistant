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
        "processor_type": "type_bit_0_switch",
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
                                    "off": 0,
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
                        "state_class": "measurement",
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
                    0: "off",
                    15: "low",
                    45: "medium",
                    75: "high",
                    101: "auto",
                },
            },
            # PDF p.75-76：P6 (val>>6)&0x7 决定 P7 可选模式与 P9 可选风速
            "cfg_mode_gating": {
                "io_field": "P6",
                "bit_shift": 6,
                "bit_mask": 0x7,
                "modes": {
                    0: {"hvac_modes": [], "fan_modes": [0, 15, 45, 75, 101]},
                    1: {"hvac_modes": [2, 3, 4], "fan_modes": [0, 15, 45, 75, 101]},
                    2: {"hvac_modes": [], "fan_modes": []},
                    3: {
                        "hvac_modes": [2, 3, 4, 7, 8],
                        "fan_modes": [0, 15, 45, 75, 101],
                    },
                    4: {
                        "hvac_modes": [1, 2, 3, 4, 7],
                        "fan_modes": [0, 15, 45, 75, 101],
                    },
                    5: {"hvac_modes": [2, 7], "fan_modes": [0, 15, 45, 75, 101]},
                },
            },
        },
    },
}
