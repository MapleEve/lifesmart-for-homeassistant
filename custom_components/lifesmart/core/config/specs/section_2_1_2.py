"""2.1.2 计量插座系列

仓库规格 md「#### 2.1.2 计量插座系列」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_OE_3C": {
        "name": "计量插座",
        "category": "switch",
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
                    "P4": {
                        "description": "power_threshold_enable",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "entity_category": "config",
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
                        "description": "energy",
                        "data_type": "energy",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "energy",
                        "unit_of_measurement": "kWh",
                        "state_class": "total_increasing",
                    },
                    "P3": {
                        "description": "power",
                        "data_type": "power",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "state_class": "measurement",
                    },
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "W",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "min": 0,  # 非规格来源，PM 裁定
                        "max": 3500,  # 非规格来源，PM 裁定
                        "step": 1,  # 非规格来源，PM 裁定
                        "device_value_type": "int",
                        "set_command_by_state": {
                            "state_processor_type": "type_bit_0_switch",
                            "on": "enable_and_set",
                            "off": "disable_and_set",
                        },
                        "commands": {
                            "enable_and_set": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                            "disable_and_set": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
        },
    },
    "SL_OE_DE": {
        "name": "计量插座德标",
        "category": "switch",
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
                    "P4": {
                        "description": "power_threshold_enable",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "entity_category": "config",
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
                        "description": "energy",
                        "data_type": "energy",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "energy",
                        "unit_of_measurement": "kWh",
                        "state_class": "total_increasing",
                    },
                    "P3": {
                        "description": "power",
                        "data_type": "power",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "state_class": "measurement",
                    },
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "W",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "min": 0,  # 非规格来源，PM 裁定
                        "max": 3500,  # 非规格来源，PM 裁定
                        "step": 1,  # 非规格来源，PM 裁定
                        "device_value_type": "int",
                        "set_command_by_state": {
                            "state_processor_type": "type_bit_0_switch",
                            "on": "enable_and_set",
                            "off": "disable_and_set",
                        },
                        "commands": {
                            "enable_and_set": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                            "disable_and_set": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
        },
    },
    "SL_OE_W": {
        "name": "计量插座",
        "category": "switch",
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
                    "P4": {
                        "description": "power_threshold_enable",
                        "data_type": "binary_switch",
                        "conversion": "type_bit_0",
                        "processor_type": "type_bit_0_switch",
                        "entity_category": "config",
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
                        "description": "energy",
                        "data_type": "energy",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "energy",
                        "unit_of_measurement": "kWh",
                        "state_class": "total_increasing",
                    },
                    "P3": {
                        "description": "power",
                        "data_type": "power",
                        "conversion": "ieee754_or_friendly",
                        "processor_type": "ieee754_or_friendly",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "state_class": "measurement",
                    },
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "W",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P4": {
                        "description": "power_threshold",
                        "data_type": "power_threshold",
                        "conversion": "direct_value",
                        "processor_type": "direct_value",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "min": 0,  # 非规格来源，PM 裁定
                        "max": 3500,  # 非规格来源，PM 裁定
                        "step": 1,  # 非规格来源，PM 裁定
                        "device_value_type": "int",
                        "set_command_by_state": {
                            "state_processor_type": "type_bit_0_switch",
                            "on": "enable_and_set",
                            "off": "disable_and_set",
                        },
                        "commands": {
                            "enable_and_set": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                            "disable_and_set": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                },
            },
        },
    },
}
