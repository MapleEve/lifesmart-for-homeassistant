"""2.11 车库门（Garage Door）

仓库规格 md「### 2.11 车库门（Garage Door）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_ETDOOR": {
        "name": "车库门",
        "category": "cover",
        # 规格 PDF 第 69 页：P2 是状态口、P3 是控制口，同一扇门只建 P2 一个实体
        "cover_features": {"position_feedback": True, "status_io": "P2"},
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": {
                        "description": "control",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                        },
                    },
                },
            },
            "cover": {
                "io_configs": {
                    "P2": {
                        "description": "status",
                        "data_type": "garage_door_status",
                        "processor_type": "dooya_cover_position",
                        "device_class": "garage",
                    },
                    "P3": {
                        "description": "control",
                        "data_type": "garage_door_control",
                        "processor_type": "direct_value",
                        "device_class": "garage",
                        "commands": {
                            "open": {"type": CMD_TYPE_SET_VAL, "val": 100},
                            "close": {"type": CMD_TYPE_SET_VAL, "val": 0},
                            "stop": {"type": CMD_TYPE_SET_CONFIG, "val": 128},
                            "set_position": {"type": CMD_TYPE_SET_VAL},
                        },
                    },
                },
            },
        },
    },
}
