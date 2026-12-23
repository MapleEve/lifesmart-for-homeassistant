"""2.9.3 地暖温控器（Thermostat）

仓库规格 md「#### 2.9.3 地暖温控器（Thermostat）」一节的设备规格。

PDF v2.32 第 55-56 页（表 2-17-1）：开关机看 P1 的 type 最低位，P1 的 val 按位段存放
配置，修改时 type 保持当前值、其余位保留。bit18-17 控温模式与 bit16-15 时段模式只有
名称、没有取值定义，不建实体。P2 继电器开关标为 RW，但第 55 页的下发命令一栏是空的；
命令按附录 3.5（第 86 页）的开关量定义推定为 0x81/1 与 0x80/0，待真机确认。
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
    device_class: str = "temperature_delta",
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
        "device_class": device_class,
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
                "precision": 0.5,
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
                            "set_config": {"type_from_state": True},
                        },
                    },
                    "P3": {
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
            "switch": {
                "io_configs": {
                    "P2": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        # 推定值，待真机确认（见文件头）
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                        },
                    },
                    "P1_anti_freeze": _bit_switch("anti_freeze", 2),
                    "P1_power_restore": _bit_switch("power_restore", 1),
                    "P1_backlight": _bit_switch("backlight", 0),
                },
            },
            "number": {
                "io_configs": {
                    "P1_limit_temp": _bit_number(
                        "temperature_limit", 19, 0x3F, 1, 40, (40, 103), "temperature"
                    ),
                    "P1_outer_probe_diff": _bit_number(
                        "outer_probe_diff", 11, 0xF, 0.2, -2, (-2.0, 1.0)
                    ),
                    "P1_inner_probe_diff": _bit_number(
                        "inner_probe_diff", 8, 0x7, 0.2, -2, (-2.0, -0.6)
                    ),
                    "P1_temp_correction": _bit_number(
                        "temperature_correction", 3, 0x1F, 0.5, 5, (5, 20.5)
                    ),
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
