"""2.3.3 智界窗帘电机智控器

仓库规格 md「#### 2.3.3 智界窗帘电机智控器」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_P_V2": {
        "name": "智界窗帘电机智控器",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P2", "close": "P3", "stop": "P4"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P2": {
                        "description": "open_curtain",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "open": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "P3": {
                        "description": "close_curtain",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "close": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                    "P4": {
                        "description": "stop",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "stop": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P8": {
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
