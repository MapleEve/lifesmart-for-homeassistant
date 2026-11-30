"""2.2.1 传统开关系列

仓库规格 md「#### 2.2.1 传统开关系列」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_RC1": {
        "name": "白玉/墨玉流光开关一键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_RC2": {
        "name": "白玉/墨玉流光开关二键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_RC3": {
        "name": "白玉/墨玉流光开关三键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SF_RC": {
        "name": "单火触摸开关/入墙开关",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_RC": {
        "name": "触摸开关，极星开关(零火版)",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_IF3": {
        "name": "流光开关三键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "流光开关PRO三键",
            },
            "V3": {
                "name": "小云智能开关三键",
            },
            "V4": {
                "name": "铂悦开关三键",
            },
        },
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SF_IF3": {
        "name": "单火流光开关三键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_CP3": {
        "name": "橙朴流光开关三键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_IF2": {
        "name": "流光开关二键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "流光开关PRO二键",
            },
            "V3": {
                "name": "小云智能开关二键",
            },
            "V4": {
                "name": "铂悦开关二键",
            },
        },
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SF_IF2": {
        "name": "单火流光开关二键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                }
            },
            "light": {
                "io_configs": {
                    "dark1": {
                        "description": "indicator_brightness_1_off",
                        "data_type": "indicator_light",
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                }
            },
        },
    },
    "SL_SW_CP2": {
        "name": "橙朴流光开关二键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                }
            },
            "light": {
                "io_configs": {
                    "dark1": {
                        "description": "indicator_brightness_1_off",
                        "data_type": "indicator_light",
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                }
            },
        },
    },
    "SL_SW_FE2": {
        "name": "塞纳/格致开关二键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "type_bit_0",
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
                }
            },
            "light": {
                "io_configs": {
                    "dark1": {
                        "description": "indicator_brightness_1_off",
                        "data_type": "indicator_light",
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
                }
            },
        },
    },
    "SL_SW_IF1": {
        "name": "流光开关一键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "流光开关PRO一键",
            },
            "V3": {
                "name": "小云智能开关一键",
            },
            "V4": {
                "name": "铂悦开关一键",
            },
        },
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SF_IF1": {
        "name": "单火流光开关一键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_CP1": {
        "name": "橙朴流光开关一键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_SW_FE1": {
        "name": "塞纳/格致开关一键",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
    "SL_OL_W": {
        "name": "入墙插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "L1": {
                        "description": "switch_1",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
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
                        "conversion": "direct_value",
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
                        "conversion": "direct_value",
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
