"""2.12 智能报警器(CoSS版)（Smart Alarm(CoSS)）

仓库规格 md「### 2.12 智能报警器(CoSS版)（Smart Alarm(CoSS)）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_ALM": {
        "name": "智能报警器(CoSS版)",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "control",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_config_off": {"type": CMD_TYPE_SET_RAW_OFF},
                            "set_config_keep": {"type_from_state": True},
                        },
                    },
                    "P2": {
                        "description": "control",
                        "data_type": "volume_control",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "unmute": {"type": CMD_TYPE_ON, "val": 1},
                            "mute": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_volume": {"type_from_state": True},
                        },
                    },
                },
            },
        },
    },
}
