"""2.14.4 星玉温控面板(Nature Thermostat)

仓库规格 md「#### 2.14.4 星玉温控面板(Nature Thermostat)」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CFG_FCU,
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


def _bit_def(
    bit: int, name: str, description: str, translation_key: str
) -> dict[str, Any]:
    """P6 配置位 bit 的虚拟开关定义；每次调用返回全新的 dict。"""
    return {
        "name": name,
        "platform": "switch",
        "description": description,
        "translation_key": translation_key,
        "commands": {
            "on": {
                "type": CMD_TYPE_SET_CFG_FCU,
                "bit_position": bit,
                "bit_value": 1,
            },
            "off": {
                "type": CMD_TYPE_SET_CFG_FCU,
                "bit_position": bit,
                "bit_value": 0,
            },
        },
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
        "bitmask_config": {
            "P6": {
                "type": "multi_bit_switch",
                "virtual_device_template": "SL_FCU_P6_{name}",
                "bit_definitions": {
                    0: _bit_def(0, "hot_water", "hot_water_switch", "hot_water_switch"),
                    1: _bit_def(
                        1,
                        "floor_heating",
                        "floor_heating_switch",
                        "floor_heating_switch",
                    ),
                    2: _bit_def(2, "heating", "heating_switch", "heating_switch"),
                    3: _bit_def(3, "cooling", "cooling_switch", "cooling_switch"),
                    4: _bit_def(4, "ventilation", "switch", "ventilation_switch"),
                    5: _bit_def(5, "dehumidify", "switch", "dehumidify_switch"),
                    6: _bit_def(6, "humidify", "switch", "humidify_switch"),
                    7: _bit_def(
                        7,
                        "emergency_ventilation",
                        "switch",
                        "emergency_ventilation_switch",
                    ),
                    8: _bit_def(
                        8, "emergency_heating", "switch", "emergency_heating_switch"
                    ),
                    9: _bit_def(
                        9, "emergency_cooling", "switch", "emergency_cooling_switch"
                    ),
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
