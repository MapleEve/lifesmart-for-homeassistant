"""灯光系列设备规格（PDF v2.32 §2.4）。

包含 5 个规格小节共 7 个型号：
- §2.4.1 灯光系列（3 个型号）
- §2.4.2 量子灯（Quantum）（1 个型号）
- §2.4.3 调光调色控制器/白光智能灯泡（Smart Bulb）（1 个型号）
- §2.4.4 门廊壁灯（Porch Wall Lamp）（1 个型号）
- §2.4.5 花园地灯（Garden Landscape Light）（1 个型号）
"""

from typing import Any, Final

from ._builders import (
    battery_sensor_io,
    color_temp_io,
    dimmer_brightness_io,
    illuminance_sensor_io,
    motion_binary_io,
)
from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
)


def _rgbw_light_ios() -> dict[str, dict[str, Any]]:
    """SL_CT_RGBW 与 SL_LI_RGBW 共用的 RGBW 与 DYN；每次返回新对象，避免共享。"""
    return {
        "RGBW": {
            "description": "rgbw",
            "data_type": "dual_rgbw_light",
            "processor_type": "direct_value",
            "has_brightness": True,
            "has_color": True,
            "has_color_temp": False,
            "switch_processor": "type_bit_0_switch",
            "brightness_processor": "direct_value",
            "color_processor": "rgbw_color",
            "commands": {
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
                "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
                "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
            },
        },
        "DYN": {
            "description": "dynamic_effect",
            "data_type": "dynamic_effect",
            "processor_type": "direct_value",
            "has_brightness": False,
            "has_color": False,
            "has_color_temp": False,
            "switch_processor": "type_bit_0_switch",
            "commands": {
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "set_effect_on": {"type": CMD_TYPE_SET_RAW_ON},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
                "set_effect_off": {"type": CMD_TYPE_SET_RAW_OFF},
            },
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.4.1 灯光系列 =================
    # PDF v2.32 §2.4.1 幻彩灯带
    "SL_CT_RGBW": {
        "name": "幻彩灯带",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": _rgbw_light_ios(),
            },
        },
    },
    # PDF v2.32 §2.4.1 胶囊灯泡
    "SL_LI_RGBW": {
        "name": "胶囊灯泡",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": _rgbw_light_ios(),
            },
        },
    },
    # PDF v2.32 §2.4.1 幻彩灯带（不带白光）
    "SL_SC_RGB": {
        "name": "幻彩灯带（不带白光）",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "RGB": {
                        "description": "rgb",
                        "data_type": "spot_rgb_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.4.2 量子灯（Quantum） =================
    # PDF v2.32 §2.4.2 量子灯
    "OD_WE_QUAN": {
        "name": "量子灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "power_state",
                        "data_type": "generic",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "range": [0, 100],
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_brightness": {"type": CMD_TYPE_SET_VAL},
                        },
                    },
                    "P2": {
                        "description": "quantum_scene",
                        "data_type": "quantum_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "commands": {
                            "set_scene": {"type": CMD_TYPE_SET_RAW_ON},
                        },
                    },
                },
            },
        },
    },
    # ================= PDF v2.32 §2.4.3 调光调色控制器/白光智能灯泡 =================
    # PDF v2.32 §2.4.3 调光调色控制器/白光智能灯泡（Smart Bulb）
    "SL_LI_WW": {
        "name": "白光智能灯泡",
        "category": "light",
        "version_required": False,
        "version_modes": {
            "V1": {"name": "智能灯泡(冷暖白)"},
            "V2": {"name": "调光调色智控器(0-10V)"},
        },
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": dimmer_brightness_io(),
                    "P2": color_temp_io(),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.4.4 门廊壁灯（Porch Wall Lamp） =================
    # PDF v2.32 §2.4.4 门廊壁灯
    "SL_LI_GD1": {
        "name": "调光壁灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "brightness",
                        "data_type": "brightness_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "range": [0, 255],
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_brightness": {"type": CMD_TYPE_SET_VAL},
                            "set_brightness_off": {"type": CMD_TYPE_SET_CONFIG},
                        },
                    },
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P2": motion_binary_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": illuminance_sensor_io("direct_value"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.4.5 花园地灯（Garden Landscape Light） =================
    # PDF v2.32 §2.4.5 花园地灯
    "SL_LI_UG1": {
        "name": "花园地灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "rgbw",
                        "data_type": "single_io_rgbw_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": illuminance_sensor_io("direct_value"),
                    "P4": battery_sensor_io("battery"),
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P3": {
                        "description": "charging_status",
                        "data_type": "charging_status",
                        "processor_type": "motion_sensor",
                        "device_class": "battery_charging",
                    },
                },
            },
        },
    },
}
