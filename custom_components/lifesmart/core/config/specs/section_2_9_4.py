"""2.9.4 风机盘管（Fan Coil Unit）

仓库规格 md「#### 2.9.4 风机盘管（Fan Coil Unit）」一节的设备规格。

PDF v2.32 第 57 页（表 2-18-1）：开关机看 P1 的 type 最低位，P1 的 val 按位段存放模式、
风速与配置，修改时 type 保持当前值、其余位保留。P4 没有写明下发 type，取当前上报值
（附录 3.5：0xCE 只表示 8 位数据，放不下 25.5 度以上的温度）。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON


def _bit_number(
    description: str,
    shift: int,
    mask: int,
    scale: float,
    offset: float,
    limits: tuple[float, float],
) -> dict[str, Any]:
    """P1 中一个位段的数值配置：数值 = 位段 * scale + offset。"""
    return {
        "description": description,
        "data_type": "config_bitmask",
        "processor_type": "direct_value",
        "io": "P1",
        "bit_shift": shift,
        "bit_mask": mask,
        "scale": scale,
        "offset": offset,
        "min": limits[0],
        "max": limits[1],
        "step": scale,
        "mode": "box",
        "device_class": "temperature_delta",
        "unit_of_measurement": "°C",
        "entity_category": "config",
        "translation_key": description,
        "commands": {"set_value": {"type_from_state": True}},
    }


def _bit_switch(description: str, bit: int) -> dict[str, Any]:
    """P1 中一位的开关配置；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "binary_switch",
        "processor_type": "direct_value",
        "io": "P1",
        "bit": bit,
        "entity_category": "config",
        "translation_key": description,
        "commands": {
            "on": {"type_from_state": True},
            "off": {"type_from_state": True},
        },
    }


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
                "precision": 0.5,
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
                            "set_config": {"type_from_state": True},
                        },
                    },
                    "P4": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {"type_from_state": True},
                        },
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P1_outer_probe_diff": _bit_number(
                        "outer_probe_hysteresis", 8, 0x1F, 0.5, 0, (0, 15.5)
                    ),
                    "P1_temp_correction": _bit_number(
                        "temperature_correction", 3, 0x1F, 0.5, 5, (5, 20.5)
                    ),
                },
            },
            "switch": {
                "io_configs": {
                    "P1_power_restore": _bit_switch("power_restore", 2),
                    "P1_backlight": _bit_switch("backlight", 1),
                    "P1_fan_fn": _bit_switch("fan_fn", 0),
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
                        "device_class": "enum",
                        "value_map": {0: "auto", 1: "low", 2: "medium", 3: "high"},
                        "translation_key": "fan_speed",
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
