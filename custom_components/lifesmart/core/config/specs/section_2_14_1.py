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


def _cfg_select() -> dict[str, Any]:
    """P6 的 CFG 位段（bit6-8）选项；每次调用返回全新的 dict。"""
    return {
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
            6: "cool_heat_fan_independent",
        },
        "entity_category": "config",
        "translation_key": "thermostat_config",
        "commands": {"set_config": {"type": CMD_TYPE_SET_RAW_ON}},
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
            # 4 制热与 7 地暖在 HA 里都是制热，用预设区分；8 地暖+空调沿用 main 的
            # heat_cool，老用户的自动化不用改
            "preset_modes": {
                "io_field": "P7",
                "modes": {
                    4: "heating",
                    7: "floor_heating",
                },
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
            "temperature": {
                "target_io": "P8",
                "current_io": "P4",
                "range": [5, 35],
                "precision": 0.1,
            },
            # PDF p.72-74：P6 (val>>6)&0x7 决定 P7 可选模式与 P9 可选风速。
            # main 在 5 水地暖+新风也列过 heat_cool，PDF p.73 只有 Fan 与 DN，不再列出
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
            # PDF p.74：P5 用 val&0xFF 表示设备种类；没有 P5 的面板不建实体
            "sensor": {
                "P5": {
                    **_device_type_io(),
                    "only_if_reported": True,
                    "bit_mask": 0xFF,
                    "device_class": "enum",
                    "value_map": {
                        1: "switch_panel",
                        2: "poe_panel",
                        3: "thermostat_panel",
                        6: "thermostat_panel",
                    },
                    "translation_key": "panel_type",
                },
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
            },
            # PDF p.72：P4 当前温度（R），同时作为独立的温度传感器
            "sensor": {
                "P4": {
                    **_temperature_io("temperature"),
                    "processor_type": "val_div_10",
                    "device_class": "temperature",
                    "state_class": "measurement",
                },
                # PDF p.73：P10 当前风速（R）
                "P10": {
                    **_fan_speed_io("fan_speed"),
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
            # PDF p.72：P6 只改 CFG 的 3 位，其余位保留
            "select": {
                "P6": _cfg_select(),
            },
            "binary_sensor": {
                "P2": _valve_io(),
                "P3": _valve_io(),
            },
        },
    },
}
