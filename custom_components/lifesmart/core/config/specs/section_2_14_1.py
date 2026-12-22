"""2.14.1 超级面板PRO(温控) / 2.14.2 超级面板PRO

仓库规格 md「#### 2.14.1 超级面板PRO(温控)」与「#### 2.14.2 超级面板PRO」两节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_TEMP_DECIMAL,
)


def _switch_io() -> dict[str, Any]:
    """P1/P2/P3 开关 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _device_type_io() -> dict[str, Any]:
    """P5 设备种类 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "device_type",
        "processor_type": "direct_value",
    }


def _temperature_io(description: str) -> dict[str, Any]:
    """P4/P8 温度 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "temperature",
        "processor_type": "v_field",
        "unit_of_measurement": "°C",
    }


def _valve_io() -> dict[str, Any]:
    """P2/P3 阀门状态 IO；每次调用返回全新的 dict。"""
    return {
        "description": "valve",
        "data_type": "valve_status",
        "processor_type": "type_bit_0_switch",
        "device_class": "opening",
    }


def _fan_speed_io(description: str) -> dict[str, Any]:
    """P9/P10 风速 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "fan_speed",
        "processor_type": "direct_value",
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_NATURE": {
        "name": "超级面板PRO",
        "category": "switch",
        "climate_config": {
            "template": "nature_panel",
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
            "temperature": {
                "target_io": "P8",
                "current_io": "P4",
                "range": [5, 35],
                "precision": 0.1,
            },
            # PDF p.72-74：P6 (val>>6)&0x7 决定 P7 可选模式与 P9 可选风速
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
                    6: {"hvac_modes": [2, 3, 4], "fan_modes": [0, 15]},
                },
            },
        },
        "platforms": {},
        "dynamic": True,
        "switch_mode": {
            "condition": "P5&0xFF==1",
            # PDF p.74 2.14.2：不存在 P5 属性时缺省认为是超能开关面板
            "default_when_missing": True,
            "switch": {
                "P1": _switch_io(),
                "P2": _switch_io(),
                "P3": _switch_io(),
            },
            "sensor": {
                "P5": _device_type_io(),
            },
        },
        "climate_mode": {
            "condition": "P5&0xFF in [3,6]",
            "climate": {
                "P1": _switch_io(),
                "P4": _temperature_io("temperature"),
                "P5": _device_type_io(),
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
                    "commands": {"set_config": {"type": CMD_TYPE_SET_CONFIG}},
                },
                "P8": {
                    **_temperature_io("target_temperature"),
                    "commands": {
                        "set_temperature": {"type": CMD_TYPE_SET_TEMP_DECIMAL}
                    },
                },
                "P9": {
                    **_fan_speed_io("target_fan_speed"),
                    "commands": {
                        "set_config": {
                            "type": CMD_TYPE_SET_CONFIG,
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
                "P10": _fan_speed_io("fan_speed"),
            },
            # PDF p.72：P4 当前温度（R），同时作为独立的温度传感器
            "sensor": {
                "P4": {
                    **_temperature_io("temperature"),
                    "device_class": "temperature",
                    "state_class": "measurement",
                },
            },
            "binary_sensor": {
                "P2": _valve_io(),
                "P3": _valve_io(),
            },
        },
    },
}
