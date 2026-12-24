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
from .setting_fields import number_field, select_field

# PDF p.70：只改设置时 type 保持当前值
_KEEP_TYPE: Final = {"type_from_state": True}

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_ALM": {
        "name": "智能报警器(CoSS版)",
        "category": "switch",
        "platforms": {
            # PDF p.70：P1 为 0xAABBCCDD，AABB 最高位 1 表示次数、否则秒数；
            # CC 音量只用高 4 位（0 表示用 P2 的音量）；DD 音频序号。
            # P2 音量有效位是 0xF0
            "select": {
                "io_configs": {
                    "P1_duration_mode": select_field(
                        "P1",
                        "alarm_duration_mode",
                        _KEEP_TYPE,
                        {0: "time", 1: "count"},
                        shift=31,
                        mask=1,
                    ),
                },
            },
            "number": {
                "io_configs": {
                    "P1_duration": number_field(
                        "P1",
                        "alarm_duration_value",
                        _KEEP_TYPE,
                        shift=16,
                        mask=0x7FFF,
                        min_value=0,
                        max_value=32767,
                    ),
                    "P1_volume": number_field(
                        "P1",
                        "alarm_playback_volume",
                        _KEEP_TYPE,
                        shift=12,
                        mask=0xF,
                        min_value=0,
                        max_value=15,
                    ),
                    "P1_tone": number_field(
                        "P1",
                        "alarm_tone_number",
                        _KEEP_TYPE,
                        shift=0,
                        mask=0xFF,
                        min_value=0,
                        max_value=255,
                    ),
                    "P2_volume": number_field(
                        "P2",
                        "alarm_volume",
                        _KEEP_TYPE,
                        shift=4,
                        mask=0xF,
                        min_value=0,
                        max_value=15,
                    ),
                },
            },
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
