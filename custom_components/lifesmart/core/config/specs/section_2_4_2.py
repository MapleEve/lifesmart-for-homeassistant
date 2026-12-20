"""2.4.2 量子灯（Quantum）

仓库规格 md「#### 2.4.2 量子灯（Quantum）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "OD_WE_QUAN": {
        "name": "量子灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "power_state",
                        "data_type": "generic",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "range": [0, 100],
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_brightness": {"type": CMD_TYPE_SET_VAL},
                        },
                    },
                    "P2": {
                        "description": "quantum_scene",
                        "data_type": "quantum_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "commands": {
                            "set_scene": {"type": CMD_TYPE_SET_RAW_ON},
                        },
                    },
                },
            },
        },
    },
}
