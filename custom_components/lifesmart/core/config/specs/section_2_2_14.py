"""2.2.14 星玉情景面板（Nature Switch Scene Panel）

仓库规格 md「#### 2.2.14 星玉情景面板（Nature Switch Scene Panel）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_RAW_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_NS6": {
        "name": "星玉情景面板",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "scene_switch_1",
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
                    "P2": {
                        "description": "scene_switch_2",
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
                    "P3": {
                        "description": "scene_switch_3",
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
                    "P4": {
                        "description": "scene_switch_4",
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
                    "P5": {
                        "description": "scene_switch_5",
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
                    "P6": {
                        "description": "scene_switch_6",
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
            "number": {
                "io_configs": {
                    "P7": {
                        "description": "controller_config",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "min_value": 0,
                        "max_value": 16777215,
                        "step": 1,
                        "mode": "box",
                        "device_value_type": "int",
                        "entity_category": "config",
                        "commands": {
                            "set_config": {
                                "type": CMD_TYPE_SET_RAW_ON,
                                "non_volatile": True,
                            },
                        },
                    },
                },
            },
        },
    },
}
