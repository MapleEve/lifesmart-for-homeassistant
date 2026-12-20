"""2.4.4 门廊壁灯（Porch Wall Lamp）

仓库规格 md「#### 2.4.4 门廊壁灯（Porch Wall Lamp）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_LI_GD1": {
        "name": "调光壁灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "brightness",
                        "data_type": "brightness_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "range": [0, 255],
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_brightness": {"type": CMD_TYPE_SET_VAL},
                            "set_brightness_off": {"type": CMD_TYPE_SET_CONFIG},
                        },
                    },
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P2": {
                        "description": "motion",
                        "data_type": "motion_status",
                        "processor_type": "motion_sensor",
                        "device_class": "motion",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": {
                        "description": "illuminance",
                        "data_type": "illuminance",
                        "processor_type": "direct_value",
                        "device_class": "illuminance",
                        "unit_of_measurement": "lx",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
