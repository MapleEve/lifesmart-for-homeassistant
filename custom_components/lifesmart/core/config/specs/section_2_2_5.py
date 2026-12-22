"""2.2.5 动态调光开关（Dimmer Motion Controller）

仓库规格 md「#### 2.2.5 动态调光开关（Dimmer Motion Controller）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_INDICATOR_BRIGHTNESS,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_DM1": {
        "name": "动态调光开关",
        "category": "light",
        "version_required": False,
        # PDF p.14、p.78：不带版本的 SL_SW_DM1 名称与 IO 表都是动态调光开关（即 V1）
        "default_version": "V1",
        "version_modes": {
            "V1": {
                "name": "动态调光开关",
                "platforms": {
                    "binary_sensor": {
                        "io_configs": {
                            "P3": {
                                "description": "motion",
                                "data_type": "motion_status",
                                "processor_type": "motion_sensor",
                                "device_class": "motion",
                            },
                        },
                    },
                    "sensor": {
                        "io_configs": {
                            "P4": {
                                "description": "illuminance",
                                "data_type": "illuminance",
                                "processor_type": "direct_value",
                                "device_class": "illuminance",
                                "unit_of_measurement": "lx",
                                "state_class": "measurement",
                            },
                        },
                    },
                    "number": {
                        "io_configs": {
                            "P5": {
                                "description": "dimming_control",
                                "data_type": "dimming_config",
                                "processor_type": "direct_value",
                                "min_value": 0,
                                "max_value": 4294967295,
                                "step": 1,
                                "mode": "box",
                                "device_value_type": "int",
                                "entity_category": "config",
                                "commands": {
                                    "set_config": {
                                        "type_from_state": True,
                                        "non_volatile": True,
                                    },
                                },
                            },
                            "P6": {
                                "description": "dynamic_control",
                                "data_type": "dynamic_config",
                                "processor_type": "direct_value",
                                "min_value": 0,
                                "max_value": 4294967295,
                                "step": 1,
                                "mode": "box",
                                "device_value_type": "int",
                                "entity_category": "config",
                                "commands": {
                                    "set_config": {
                                        "type_from_state": True,
                                        "non_volatile": True,
                                    },
                                },
                            },
                        },
                    },
                },
            },
            "V2": {
                "name": "星玉调光开关(可控硅)",
            },
        },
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
            "switch": {
                "io_configs": {
                    "P2": {
                        "description": "indicator_switch",
                        "data_type": "binary_switch",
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
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "indicator_brightness",
                        "data_type": "indicator_brightness",
                        "processor_type": "direct_value",
                        "min_value": 0,
                        "max_value": 65535,
                        "step": 1,
                        "device_value_type": "int",
                        "entity_category": "config",
                        "commands": {
                            "set_brightness": {
                                "type": CMD_TYPE_SET_INDICATOR_BRIGHTNESS,
                            },
                        },
                    },
                },
            },
        },
    },
}
