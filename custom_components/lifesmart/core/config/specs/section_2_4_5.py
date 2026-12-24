"""2.4.5 花园地灯（Garden Landscape Light）

仓库规格 md「#### 2.4.5 花园地灯（Garden Landscape Light）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_LI_UG1": {
        "name": "花园地灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "rgbw",
                        "data_type": "single_io_rgbw_light",
                        "processor_type": "direct_value",
                        "has_brightness": True,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "brightness_processor": "direct_value",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "illuminance",
                        "data_type": "illuminance",
                        "processor_type": "direct_value",
                        "device_class": "illuminance",
                        "unit_of_measurement": "lx",
                        "state_class": "measurement",
                    },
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
            "binary_sensor": {
                "io_configs": {
                    "P3": {
                        "description": "charging_status",
                        "data_type": "charging_status",
                        "processor_type": "motion_sensor",
                        "device_class": "battery_charging",
                    },
                },
            },
        },
    },
}
