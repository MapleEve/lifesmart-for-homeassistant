"""2.2.3 开关控制器系列

仓库规格 md「#### 2.2.3 开关控制器系列」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_PRESS,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_S": {
        "name": "开关智控器",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P2": {
                        "description": "switch",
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
        },
    },
    "SL_SPWM": {
        "name": "可调亮度开关智控器",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "dimmable_light",
                        "data_type": "brightness_light",
                        "processor_type": "type_bit_0_switch",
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
                            "set_brightness_on": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                            "set_brightness_off": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
        },
    },
    "SL_P_SW": {
        "name": "九路开关控制器",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P2": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P3": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P4": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P5": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P6": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P7": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P8": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P9": {
                        "description": "switch",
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
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                },
            },
            "button": {
                "io_configs": {
                    "P1": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P2": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P3": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P4": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P5": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P6": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P7": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P8": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                    "P9": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {
                                "type": CMD_TYPE_PRESS,
                                "val": 2,
                            },
                        },
                    },
                },
            },
        },
    },
}
