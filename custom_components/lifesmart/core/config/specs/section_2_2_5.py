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
from .setting_fields import number_field, select_field

# PDF p.17：改 P5、P6 时 type 取该 IO 当前值，nonVolatile=1，否则掉电丢失
_KEEP_TYPE: Final = {"type_from_state": True, "non_volatile": True}
# PDF p.14、p.23：type=223，bit8-15 开灯时、bit0-7 关灯时的指示灯亮度
_INDICATOR: Final = {"type": CMD_TYPE_SET_INDICATOR_BRIGHTNESS}
_DISABLED_ENABLED: Final = {0: "disabled", 1: "enabled"}


def _brightness(key: str, io: str, command: dict[str, Any], shift: int):
    return number_field(
        io, key, command, shift=shift, mask=0xFF, min_value=0, max_value=255
    )


def _flag(key: str, io: str, shift: int):
    return select_field(io, key, _KEEP_TYPE, _DISABLED_ENABLED, shift=shift, mask=1)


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
                            "P5": {
                                "description": "knob_enable",
                                "data_type": "config_bitfield",
                                "processor_type": "direct_value",
                                "bit_shift": 6,
                                "bit_mask": 3,
                                "device_class": "enum",
                                "value_map": {
                                    0: "enabled",
                                    1: "disabled",
                                    2: "disabled",
                                    3: "disabled",
                                },
                                "entity_category": "diagnostic",
                                "translation_key": "knob_enable",
                            },
                        },
                    },
                    # PDF p.15-16：P5 调光设置
                    "select": {
                        "io_configs": {
                            "P5_dimming_type": select_field(
                                "P5",
                                "dimming_type",
                                _KEEP_TYPE,
                                {0: "auto", 1: "hz_50", 2: "hz_60", 3: "binary"},
                                shift=0,
                                mask=3,
                            ),
                            "P5_dimming_speed": select_field(
                                "P5",
                                "dimming_speed",
                                _KEEP_TYPE,
                                {0: "x8", 1: "x4", 2: "x2", 3: "x1"},
                                shift=2,
                                mask=3,
                            ),
                            "P5_sensitivity": select_field(
                                "P5",
                                "dimming_sensitivity",
                                _KEEP_TYPE,
                                {
                                    0: "high",
                                    1: "middle_high",
                                    2: "middle_low",
                                    3: "low",
                                },
                                shift=4,
                                mask=3,
                            ),
                            "P5_keep_default_brightness": _flag(
                                "keep_default_brightness", "P5", 8
                            ),
                            "P6_motion_turns_on": _flag("motion_turns_on", "P6", 24),
                            "P6_motion_end_turns_off": _flag(
                                "motion_end_turns_off", "P6", 25
                            ),
                            "P6_motion_keeps_brightness": _flag(
                                "motion_keeps_brightness", "P6", 26
                            ),
                        },
                    },
                    "number": {
                        "io_configs": {
                            # bit8 是独立的「保持默认亮度」，亮度只写 bit9-15
                            "P5_default_brightness": number_field(
                                "P5",
                                "default_brightness",
                                _KEEP_TYPE,
                                shift=9,
                                mask=0x7F,
                                scale=2,
                                min_value=0,
                                max_value=254,
                                step=2,
                            ),
                            "P5_min_brightness": _brightness(
                                "min_brightness", "P5", _KEEP_TYPE, 16
                            ),
                            "P5_max_brightness": _brightness(
                                "max_brightness", "P5", _KEEP_TYPE, 24
                            ),
                            # 实际秒数 = 码 * 4 + 2；bit8-23、bit27 在 PDF 中已划掉
                            "P6_lock_time": number_field(
                                "P6",
                                "motion_lock_time",
                                _KEEP_TYPE,
                                shift=0,
                                mask=0xFF,
                                scale=4,
                                offset=2,
                                min_value=2,
                                max_value=1022,
                                step=4,
                                unit="s",
                            ),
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
                    "P2_on_brightness": _brightness(
                        "indicator_brightness_on", "P2", _INDICATOR, 8
                    ),
                    "P2_off_brightness": _brightness(
                        "indicator_brightness_off", "P2", _INDICATOR, 0
                    ),
                },
            },
        },
    },
}
