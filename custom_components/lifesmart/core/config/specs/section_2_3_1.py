"""2.3.1 窗帘控制开关

仓库规格 md「#### 2.3.1 窗帘控制开关」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_WIN": {
        "name": "窗帘控制器",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "OP", "close": "CL", "stop": "ST"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "OP": {
                        "description": "open_curtain",
                        "data_type": "cover_control",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "open": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "CL": {
                        "description": "close_curtain",
                        "data_type": "cover_control",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "close": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "ST": {
                        "description": "stop",
                        "data_type": "cover_control",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "stop": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                },
            },
            "light": {
                "io_configs": {
                    "dark": {
                        "description": "indicator_brightness_off",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "range": [0, 1023],
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_brightness_on": {
                                "type": CMD_TYPE_SET_RAW_ON,
                            },
                            "set_brightness_off": {
                                "type": CMD_TYPE_SET_RAW_OFF,
                            },
                        },
                    },
                    "bright": {
                        "description": "indicator_brightness_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "range": [0, 1023],
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_brightness_on": {
                                "type": CMD_TYPE_SET_RAW_ON,
                            },
                            "set_brightness_off": {
                                "type": CMD_TYPE_SET_RAW_OFF,
                            },
                        },
                    },
                },
            },
        },
    },
    "SL_CN_IF": {
        "name": "流光窗帘控制器",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P1", "close": "P3", "stop": "P2"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P1": {
                        "description": "open_curtain",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "open": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "P2": {
                        "description": "stop",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "stop": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "P3": {
                        "description": "close_curtain",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "close": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                },
            },
            "light": {
                "io_configs": {
                    "P4": {
                        "description": "open_panel_indicator_color",
                        "data_type": "single_io_rgbw_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_color_on": {
                                "type": CMD_TYPE_SET_RAW_ON,
                            },
                            "set_color_off": {
                                "type": CMD_TYPE_SET_RAW_OFF,
                            },
                        },
                    },
                    "P5": {
                        "description": "stop_indicator_color",
                        "data_type": "single_io_rgbw_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_color_on": {
                                "type": CMD_TYPE_SET_RAW_ON,
                            },
                            "set_color_off": {
                                "type": CMD_TYPE_SET_RAW_OFF,
                            },
                        },
                    },
                    "P6": {
                        "description": "close_panel_indicator_color",
                        "data_type": "single_io_rgbw_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_color_on": {
                                "type": CMD_TYPE_SET_RAW_ON,
                            },
                            "set_color_off": {
                                "type": CMD_TYPE_SET_RAW_OFF,
                            },
                        },
                    },
                },
            },
        },
    },
    "SL_CN_FE": {
        "name": "格致/塞纳三键窗帘",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P1", "close": "P3", "stop": "P2"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P1": {
                        "description": "open_curtain",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "open": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "P2": {
                        "description": "stop",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "stop": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "P3": {
                        "description": "close_curtain",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "close": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                },
            },
        },
    },
}
