"""2.2.8 星玉开关（Nature Switch）

仓库规格 md「#### 2.2.8 星玉开关（Nature Switch）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_NS3": {
        "name": "视界触摸开关三键/星玉开关/星雾开关",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                    "L2": {
                        "description": "switch_2",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                    "L3": {
                        "description": "switch_3",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                },
            },
            "light": {
                "io_configs": {
                    "dark1": {
                        "description": "indicator_brightness_1_off",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "dark2": {
                        "description": "indicator_brightness_2_off",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "dark3": {
                        "description": "indicator_brightness_3_off",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "bright1": {
                        "description": "indicator_brightness_1_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "bright2": {
                        "description": "indicator_brightness_2_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "bright3": {
                        "description": "indicator_brightness_3_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
    "SL_SW_NS2": {
        "name": "视界触摸开关二键/星玉开关/星雾开关",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                    "L2": {
                        "description": "switch_2",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                        },
                    },
                },
            },
            "light": {
                "io_configs": {
                    "dark1": {
                        "description": "indicator_brightness_1_off",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "dark2": {
                        "description": "indicator_brightness_2_off",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "bright1": {
                        "description": "indicator_brightness_1_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "bright2": {
                        "description": "indicator_brightness_2_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
    "SL_SW_NS1": {
        "name": "视界触摸开关一键/星玉开关/星雾开关",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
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
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
                    "bright": {
                        "description": "indicator_brightness_on",
                        "data_type": "indicator_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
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
}
