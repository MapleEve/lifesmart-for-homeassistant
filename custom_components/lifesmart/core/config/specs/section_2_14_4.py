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
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "state_class": "measurement",
                        "unit_of_measurement": "°C",
                    },
                    "P10": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "device_class": "enum",
                        "value_ranges": [
                            (0, 1, "off"),
                            (1, 30, "low"),
                            (30, 65, "medium"),
                            (65, 100, "high"),
                            (101, 102, "auto"),
                        ],
                        "translation_key": "fan_speed",
                    },
                },
            },
            "select": {
                "io_configs": {
                    # PDF p.75：P6 只改 CFG 的 3 位（bit6-8），其余位保留
                    "P6": {
                        "description": "thermostat_config",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "bit_shift": 6,
                        "bit_mask": 0x7,
                        "options": {
                            0: "fresh_air",
                            1: "fan_coil_single_valve",
                            2: "floor_heating",
                            3: "fan_coil_floor_heating",
                            4: "fan_coil_dual_valve",
                            5: "floor_heating_fresh_air",
                        },
                        "entity_category": "config",
                        "translation_key": "thermostat_config",
                        "commands": {"set_config": {"type": CMD_TYPE_SET_RAW_ON}},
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
            # 4 制热与 7 地暖在 HA 里都是制热，用预设区分；8 地暖+空调沿用 main 的
            # heat_cool，老用户的自动化不用改
            "preset_modes": {
                "io_field": "P7",
                "modes": {
                    4: "heating",
                    7: "floor_heating",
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
                "modes": {
                    0: "off",
                    15: "low",
                    45: "medium",
                    75: "high",
                    101: "auto",
                },
            },
            # PDF p.75-76：P6 (val>>6)&0x7 决定 P7 可选模式与 P9 可选风速。
            # main 在 5 水地暖+新风也列过 heat_cool，PDF p.76 只有 Fan 与 DN，不再列出
            "cfg_mode_gating": {
                "io_field": "P6",
                "bit_shift": 6,
                "bit_mask": 0x7,
                "modes": {
                    # 0 新风、2 水地暖不支持 MODE，开机分别为通风与制热
                    0: {
                        "hvac_modes": [],
                        "fan_modes": [0, 15, 45, 75, 101],
                        "power_mode": "fan_only",
                    },
                    1: {"hvac_modes": [2, 3, 4], "fan_modes": [0, 15, 45, 75, 101]},
                    2: {"hvac_modes": [], "fan_modes": [], "power_mode": "heat"},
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
