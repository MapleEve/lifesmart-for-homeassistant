"""2.6.16 噪音感应器（Noise Sensor）

仓库规格 md「#### 2.6.16 噪音感应器（Noise Sensor）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
)
from .setting_fields import number_field, select_field

# PDF p.46：P2 修改用 type=255；p.47：P3 只改设置时 type 保持当前值
_THRESHOLD: Final = {"type": CMD_TYPE_SET_RAW_ON}
_KEEP_TYPE: Final = {"type_from_state": True}
# DD 为 0x80-0xFF 是自定义模式；当前不是自定义时选它下发 0xE0（p.47 示例：一直响）
_TONE_MODES: Final = {
    0: "none",
    1: "indicator",
    2: "alarm",
    127: "test",
    0xE0: "custom",
    **{code: "custom" for code in range(0x80, 0x100)},
}


def _threshold_byte(key: str, shift: int, unit: str | None = None):
    return number_field(
        "P2",
        key,
        _THRESHOLD,
        shift=shift,
        mask=0xFF,
        min_value=0,
        max_value=255,
        unit=unit,
    )


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_CN": {
        "name": "噪音感应器(Noise Sensor)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.45：P1 的 type%2==1 为噪音超过告警门限
                    "P1": {
                        "description": "noise_alarm",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "noise_level",
                        "data_type": "noise_level",
                        "processor_type": "direct_value",
                        "device_class": "sound_pressure",
                        "unit_of_measurement": "dB",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    # PDF p.46：0xAABBCCDD，DD 门限、CC 超限次数、BB 采样次数、
                    # AA 持续时间（0.5 秒）
                    "P2_threshold": _threshold_byte("noise_threshold", 0, "dB"),
                    "P2_over_count": _threshold_byte("noise_over_count", 8),
                    "P2_sample_count": _threshold_byte("noise_sample_count", 16),
                    "P2_alarm_duration": number_field(
                        "P2",
                        "noise_alarm_duration",
                        _THRESHOLD,
                        shift=24,
                        mask=0xFF,
                        scale=0.5,
                        min_value=0,
                        max_value=127.5,
                        step=0.5,
                        unit="s",
                    ),
                    # PDF p.47：0xAABBCCDD，AABB 时长（0.1 秒，65535 一直持续）、
                    # CC 音量（0 无声）、DD 音频模式
                    "P3_duration": number_field(
                        "P3",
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
                    "P3_volume": number_field(
                        "P3",
                        "siren_volume",
                        _KEEP_TYPE,
                        shift=8,
                        mask=0xFF,
                        min_value=0,
                        max_value=255,
                    ),
                    "P4": {
                        "description": "noise_calibration",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min": -128,
                        "max": 127,
                        "step": 1,
                        "mode": "box",
                        "unit_of_measurement": "dB",
                        "commands": {"set_value": {"type": CMD_TYPE_SET_VAL}},
                    },
                },
            },
            "select": {
                "io_configs": {
                    "P3_tone": select_field(
                        "P3",
                        "noise_tone_mode",
                        _KEEP_TYPE,
                        _TONE_MODES,
                        shift=0,
                        mask=0xFF,
                    ),
                },
            },
            "switch": {
                "io_configs": {
                    "P3": {
                        "description": "alarm_setting",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_config_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
}
