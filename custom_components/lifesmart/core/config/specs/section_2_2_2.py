"""2.2.2 恒星/辰星/极星开关系列

仓库规格 md「#### 2.2.2 恒星/辰星/极星开关系列」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_ND3": {
        "name": "恒星/辰星开关三键",
        "category": "switch",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "极星开关三键",
            },
            "V3": {
                "name": "流光开关PRO 单火版 三键",
            },
            "V4": {
                "name": "小云开关 三键",
            },
        },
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
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    "SL_MC_ND3": {
        "name": "恒星/辰星开关伴侣三键",
        "category": "switch",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "极星开关伴侣三键",
            },
            "V4": {
                "name": "小云开关伴侣三键",
            },
        },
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
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    "SL_SW_ND2": {
        "name": "恒星/辰星开关二键",
        "category": "switch",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "极星开关二键",
            },
            "V3": {
                "name": "流光开关PRO 单火版 二键",
            },
            "V4": {
                "name": "小云开关 二键",
            },
        },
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
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    "SL_MC_ND2": {
        "name": "恒星/辰星开关伴侣二键",
        "category": "switch",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "极星开关伴侣二键",
            },
            "V4": {
                "name": "小云开关伴侣二键",
            },
        },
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
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    "SL_SW_ND1": {
        "name": "恒星/辰星开关一键",
        "category": "switch",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "极星开关一键",
            },
            "V3": {
                "name": "流光开关PRO 单火版 一键",
            },
            "V4": {
                "name": "小云开关 一键",
            },
        },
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
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
    "SL_MC_ND1": {
        "name": "恒星/辰星开关伴侣一键",
        "category": "switch",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "极星开关伴侣一键",
            },
            "V4": {
                "name": "小云开关伴侣一键",
            },
        },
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
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "battery",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
