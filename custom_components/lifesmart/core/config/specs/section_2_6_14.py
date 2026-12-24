"""2.6.14 云防室内警铃（DEFED Indoor Siren）

仓库规格 md「#### 2.6.14 云防室内警铃（DEFED Indoor Siren）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)
from .setting_fields import number_field, select_field

# PDF p.44：0xAABBCCDD，AABB 时长（0.1 秒）、CC 音量（136-255）、DD 音频
_KEEP_TYPE: Final = {"type_from_state": True}
_TONES: Final = {0: "none", 1: "info", 2: "alarm"}

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_DF_SR": {
        "name": "云防室内警铃（DEFED Indoor Siren）",
        "category": "siren",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.44：V 的 type%2==1 为低电报警
                    "V": {
                        "description": "low_battery",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "battery",
                    },
                    "SR": {
                        "description": "siren_playing",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "sound",
                    },
                    "TR": {
                        "description": "tamper",
                        "data_type": "tamper_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "tamper",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "T": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                    "V": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P1_duration": number_field(
                        "P1",
                        "siren_duration",
                        _KEEP_TYPE,
                        shift=16,
                        mask=0xFFFF,
                        scale=0.1,
                        min_value=0,
                        max_value=6553.5,
                        step=0.1,
                        unit="s",
                    ),
                    "P1_volume": number_field(
                        "P1",
                        "siren_volume",
                        _KEEP_TYPE,
                        shift=8,
                        mask=0xFF,
                        min_value=136,
                        max_value=255,
                    ),
                },
            },
            "select": {
                "io_configs": {
                    "P1_tone": select_field(
                        "P1", "siren_tone", _KEEP_TYPE, _TONES, shift=0, mask=0xFF
                    ),
                },
            },
            "siren": {
                "io_configs": {
                    "P1": {
                        "description": "alarm_setting",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "rw": "RW",
                        # siren.turn_on 的参数在当前 val 上改对应位段后用 0xFF 下发
                        # 没给的参数若当前位段低于 audible_min 会无声播放，
                        # 改写为 audible_fallback。PDF p.44 没有写默认值，以下是
                        # 产品侧选定的值：时长 600（60 秒）、音频 2（告警）、
                        # 音量 255
                        "turn_on_params": {
                            "duration": {
                                "bit_shift": 16,
                                "bit_mask": 0xFFFF,
                                "audible_min": 1,
                                "audible_fallback": 600,
                            },
                            "volume_level": {
                                "bit_shift": 8,
                                "bit_mask": 0xFF,
                                "range": (136, 255),
                                "audible_min": 136,
                                "audible_fallback": 255,
                            },
                            "tone": {
                                "bit_shift": 0,
                                "bit_mask": 0xFF,
                                "options": _TONES,
                                "audible_min": 1,
                                "audible_fallback": 2,
                            },
                        },
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_value": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_value_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
}
