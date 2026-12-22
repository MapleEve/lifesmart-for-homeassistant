"""2.4.3 调光调色控制器/白光智能灯泡（Smart Bulb）

仓库规格 md「#### 2.4.3 调光调色控制器/白光智能灯泡（Smart Bulb）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_VAL

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_LI_WW": {
        "name": "白光智能灯泡",
        "category": "light",
        "version_required": False,
        "version_modes": {
            "V1": {
                "name": "智能灯泡(冷暖白)",
            },
            "V2": {
                "name": "调光调色智控器(0-10V)",
            },
        },
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "brightness",
                        "data_type": "dimmer_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "range": [0, 255],
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_brightness": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                        },
                    },
                    "P2": {
                        "description": "color_temp",
                        "data_type": "color_temperature",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": True,
                        "switch_processor": "type_bit_0_switch",
                        "temp_processor": "direct_value",
                        "range": [0, 255],
                        "commands": {
                            "set_color_temp": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                        },
                    },
                },
            },
        },
    },
}
