"""2.1.1 传统插座系列

仓库规格 md「#### 2.1.1 传统插座系列」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_OL": {
        "name": "智慧插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "outlet",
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
    "SL_OL_3C": {
        "name": "智慧插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "outlet",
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
    "SL_OL_DE": {
        "name": "德标插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "outlet",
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
    "SL_OL_UK": {
        "name": "英标插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "outlet",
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
    "SL_OL_UL": {
        "name": "美标插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "outlet",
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
    "OD_WE_OT1": {
        "name": "Wi-Fi插座",
        "category": "switch",
        "manufacturer": "lifesmart",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "outlet",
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
}
