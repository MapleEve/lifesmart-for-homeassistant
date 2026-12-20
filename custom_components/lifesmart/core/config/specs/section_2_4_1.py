"""2.4.1 灯光系列

仓库规格 md「#### 2.4.1 灯光系列」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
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
    "SL_CT_RGBW": {
        "name": "幻彩灯带",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": _rgbw_light_ios(),
            },
        },
    },
    "SL_LI_RGBW": {
        "name": "胶囊灯泡",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": _rgbw_light_ios(),
            },
        },
    },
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
}
