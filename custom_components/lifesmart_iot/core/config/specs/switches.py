"""开关系列设备规格（PDF v2.32 §2.2）。

包含 11 个规格小节共 40 个型号：
- §2.2.1 传统开关系列（17 个型号）
- §2.2.2 恒星/辰星/极星开关系列（6 个型号）
- §2.2.3 开关控制器系列（3 个型号）
- §2.2.4 随心开关（CUBE Clicker）（1 个型号）
- §2.2.5 动态调光开关（Dimmer Motion Controller）（1 个型号）
- §2.2.6 奇点开关模块（CUBE Switch Module）（3 个型号）
- §2.2.7 随心按键（CUBE Clicker2）（1 个型号）
- §2.2.8 星玉开关（Nature Switch）（3 个型号）
- §2.2.11 极星开关（120零火版）（3 个型号）
- §2.2.12 星玉调光开关（0-10V）（1 个型号）
- §2.2.14 星玉情景面板（Nature Switch Scene Panel）（1 个型号）
"""

from typing import Any, Final

from ._builders import (
    battery_sensor_io,
    brightness_indicator_io,
    color_indicator_io,
    color_temp_io,
    dimmer_brightness_io,
    illuminance_sensor_io,
    motion_binary_io,
    switch_io,
)
from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_PRESS,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_INDICATOR_BRIGHTNESS,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
)
from .setting_fields import number_field, select_field

# §2.2.5 SL_SW_DM1：PDF p.17 改 P5、P6 时 type 取该 IO 当前值，nonVolatile=1，
# 否则掉电丢失；p.14、p.23 指示灯亮度 type=223（bit8-15 开灯、bit0-7 关灯）
_DM1_KEEP_TYPE: Final = {"type_from_state": True, "non_volatile": True}
_DM1_INDICATOR: Final = {"type": CMD_TYPE_SET_INDICATOR_BRIGHTNESS}
_DISABLED_ENABLED: Final = {0: "disabled", 1: "enabled"}

# §2.2.14 SL_SW_NS6：PDF p.24 每个按键占 4 bit；0 为 5 秒自复位，1-3 绑定继电器，
# 4-14 延迟关闭 5+(X-3)*15 秒，15 为通用开关
_NS6_KEY_FUNCTIONS: Final = {
    0: "auto_off_5s",
    1: "relay_l1",
    2: "relay_l2",
    3: "relay_l3",
    **{code: f"auto_off_{5 + (code - 3) * 15}s" for code in range(4, 15)},
    15: "no_auto_off",
}


def _gang_switch_ios(
    gangs: int,
    *,
    prefix: str = "L",
    numbered_desc: bool = True,
    desc_prefix: str = "switch",
    conversion: str | None = None,
    press: bool = False,
) -> dict[str, dict[str, Any]]:
    """构造 1..N 路开关 IO 配置字典；每次调用返回全新 dict。"""
    return {
        f"{prefix}{idx}": switch_io(
            f"{desc_prefix}_{idx}" if numbered_desc else desc_prefix,
            conversion=conversion,
            press=press,
        )
        for idx in range(1, gangs + 1)
    }


def _color_indicator_ios(
    gangs: int, *, conversion: str | None = None
) -> dict[str, dict[str, Any]]:
    """构造 1/2/3 键流光/星玉开关的 dark/bright 彩色指示灯 IO。"""
    if gangs == 1:
        return {
            "dark": color_indicator_io(
                "indicator_brightness_off", conversion=conversion
            ),
            "bright": color_indicator_io(
                "indicator_brightness_on", conversion=conversion
            ),
        }
    ios: dict[str, dict[str, Any]] = {}
    for idx in range(1, gangs + 1):
        ios[f"dark{idx}"] = color_indicator_io(
            f"indicator_brightness_{idx}_off", conversion=conversion
        )
    for idx in range(1, gangs + 1):
        ios[f"bright{idx}"] = color_indicator_io(
            f"indicator_brightness_{idx}_on", conversion=conversion
        )
    return ios


def _traditional_color_switch(
    name: str,
    gangs: int,
    *,
    include_conversion: bool = True,
    version_modes: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """构造 L1..LN + dark/bright RGBW 指示灯的传统/星玉开关（§2.2.1 / §2.2.8）。"""
    switch_conv = "type_bit_0" if include_conversion else None
    light_conv = "direct_value" if include_conversion else None
    spec: dict[str, Any] = {
        "name": name,
        "category": "switch",
    }
    if version_modes is not None:
        spec["version_required"] = False
        spec["version_modes"] = {k: dict(v) for k, v in version_modes.items()}
    spec["platforms"] = {
        "switch": {
            "io_configs": _gang_switch_ios(gangs, conversion=switch_conv),
        },
        "light": {
            "io_configs": _color_indicator_ios(gangs, conversion=light_conv),
        },
    }
    return spec


def _traditional_brightness_switch(name: str) -> dict[str, Any]:
    """构造 L1..L3 + dark/bright 亮度（0-1023）指示灯的触摸开关（§2.2.1）。"""
    return {
        "name": name,
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": _gang_switch_ios(3, conversion="type_bit_0"),
            },
            "light": {
                "io_configs": {
                    "dark": brightness_indicator_io(
                        "indicator_brightness_off", conversion="direct_value"
                    ),
                    "bright": brightness_indicator_io(
                        "indicator_brightness_on", conversion="direct_value"
                    ),
                },
            },
        },
    }


def _star_switch(
    name: str,
    gangs: int,
    version_modes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """构造恒星/辰星/极星开关与伴侣（§2.2.2：P1..PN 开关 + P{N+1} 电量）。"""
    return {
        "name": name,
        "category": "switch",
        "version_required": False,
        "version_modes": {k: dict(v) for k, v in version_modes.items()},
        "platforms": {
            "switch": {
                "io_configs": _gang_switch_ios(
                    gangs, prefix="P", numbered_desc=False
                ),
            },
            "sensor": {
                "io_configs": {
                    f"P{gangs + 1}": battery_sensor_io("battery"),
                },
            },
        },
    }


def _dimmable_pwm_light_io() -> dict[str, Any]:
    """SL_SPWM（§2.2.3）与 SL_SW_DM1（§2.2.5）共用的可控硅调光通道 P1。"""
    return {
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
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
            "set_brightness_on": {"type": CMD_TYPE_SET_VAL},
            "set_brightness_off": {"type": CMD_TYPE_SET_CONFIG},
        },
    }


def _dm1_brightness(
    key: str, io: str, command: dict[str, Any], shift: int
) -> dict[str, Any]:
    return number_field(
        io, key, command, shift=shift, mask=0xFF, min_value=0, max_value=255
    )


def _dm1_flag(key: str, io: str, shift: int) -> dict[str, Any]:
    return select_field(
        io, key, _DM1_KEEP_TYPE, _DISABLED_ENABLED, shift=shift, mask=1
    )


def _plain_p_switch(
    name: str, gangs: int, *, numbered_desc: bool
) -> dict[str, Any]:
    """构造纯 P1..PN 开关（§2.2.6 奇点开关模块 / §2.2.11 极星开关 120 零火版）。"""
    return {
        "name": name,
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": _gang_switch_ios(
                    gangs, prefix="P", numbered_desc=numbered_desc
                ),
            },
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.2.1 传统开关系列 =================
    # PDF v2.32 §2.2.1 白玉/墨玉流光开关一键
    "SL_SW_RC1": _traditional_color_switch("白玉/墨玉流光开关一键", 1),
    # PDF v2.32 §2.2.1 白玉/墨玉流光开关二键
    "SL_SW_RC2": _traditional_color_switch("白玉/墨玉流光开关二键", 2),
    # PDF v2.32 §2.2.1 白玉/墨玉流光开关三键
    "SL_SW_RC3": _traditional_color_switch("白玉/墨玉流光开关三键", 3),
    # PDF v2.32 §2.2.1 单火触摸开关/入墙开关
    "SL_SF_RC": _traditional_brightness_switch("单火触摸开关/入墙开关"),
    # PDF v2.32 §2.2.1 触摸开关，极星开关(零火版)
    "SL_SW_RC": _traditional_brightness_switch("触摸开关，极星开关(零火版)"),
    # PDF v2.32 §2.2.1 流光开关三键（含 V2/V3/V4 版本别名）
    "SL_SW_IF3": _traditional_color_switch(
        "流光开关三键",
        3,
        version_modes={
            "V2": {"name": "流光开关PRO三键"},
            "V3": {"name": "小云智能开关三键"},
            "V4": {"name": "铂悦开关三键"},
        },
    ),
    # PDF v2.32 §2.2.1 单火流光开关三键
    "SL_SF_IF3": _traditional_color_switch("单火流光开关三键", 3),
    # PDF v2.32 §2.2.1 橙朴流光开关三键
    "SL_SW_CP3": _traditional_color_switch("橙朴流光开关三键", 3),
    # PDF v2.32 §2.2.1 流光开关二键（含 V2/V3/V4 版本别名）
    "SL_SW_IF2": _traditional_color_switch(
        "流光开关二键",
        2,
        version_modes={
            "V2": {"name": "流光开关PRO二键"},
            "V3": {"name": "小云智能开关二键"},
            "V4": {"name": "铂悦开关二键"},
        },
    ),
    # PDF v2.32 §2.2.1 单火流光开关二键
    "SL_SF_IF2": _traditional_color_switch("单火流光开关二键", 2),
    # PDF v2.32 §2.2.1 橙朴流光开关二键
    "SL_SW_CP2": _traditional_color_switch("橙朴流光开关二键", 2),
    # PDF v2.32 §2.2.1 塞纳/格致开关二键
    "SL_SW_FE2": _traditional_color_switch("塞纳/格致开关二键", 2),
    # PDF v2.32 §2.2.1 流光开关一键（含 V2/V3/V4 版本别名）
    "SL_SW_IF1": _traditional_color_switch(
        "流光开关一键",
        1,
        version_modes={
            "V2": {"name": "流光开关PRO一键"},
            "V3": {"name": "小云智能开关一键"},
            "V4": {"name": "铂悦开关一键"},
        },
    ),
    # PDF v2.32 §2.2.1 单火流光开关一键
    "SL_SF_IF1": _traditional_color_switch("单火流光开关一键", 1),
    # PDF v2.32 §2.2.1 橙朴流光开关一键
    "SL_SW_CP1": _traditional_color_switch("橙朴流光开关一键", 1),
    # PDF v2.32 §2.2.1 塞纳/格致开关一键
    "SL_SW_FE1": _traditional_color_switch("塞纳/格致开关一键", 1),
    # PDF v2.32 §2.2.1 入墙插座
    "SL_OL_W": _traditional_color_switch("入墙插座", 1),
    # ================= PDF v2.32 §2.2.2 恒星/辰星/极星开关系列 =================
    # PDF v2.32 §2.2.2 恒星/辰星开关三键
    "SL_SW_ND3": _star_switch(
        "恒星/辰星开关三键",
        3,
        {
            "V2": {"name": "极星开关三键"},
            "V3": {"name": "流光开关PRO 单火版 三键"},
            "V4": {"name": "小云开关 三键"},
        },
    ),
    # PDF v2.32 §2.2.2 恒星/辰星开关伴侣三键
    "SL_MC_ND3": _star_switch(
        "恒星/辰星开关伴侣三键",
        3,
        {
            "V2": {"name": "极星开关伴侣三键"},
            "V4": {"name": "小云开关伴侣三键"},
        },
    ),
    # PDF v2.32 §2.2.2 恒星/辰星开关二键
    "SL_SW_ND2": _star_switch(
        "恒星/辰星开关二键",
        2,
        {
            "V2": {"name": "极星开关二键"},
            "V3": {"name": "流光开关PRO 单火版 二键"},
            "V4": {"name": "小云开关 二键"},
        },
    ),
    # PDF v2.32 §2.2.2 恒星/辰星开关伴侣二键
    "SL_MC_ND2": _star_switch(
        "恒星/辰星开关伴侣二键",
        2,
        {
            "V2": {"name": "极星开关伴侣二键"},
            "V4": {"name": "小云开关伴侣二键"},
        },
    ),
    # PDF v2.32 §2.2.2 恒星/辰星开关一键
    "SL_SW_ND1": _star_switch(
        "恒星/辰星开关一键",
        1,
        {
            "V2": {"name": "极星开关一键"},
            "V3": {"name": "流光开关PRO 单火版 一键"},
            "V4": {"name": "小云开关 一键"},
        },
    ),
    # PDF v2.32 §2.2.2 恒星/辰星开关伴侣一键
    "SL_MC_ND1": _star_switch(
        "恒星/辰星开关伴侣一键",
        1,
        {
            "V2": {"name": "极星开关伴侣一键"},
            "V4": {"name": "小云开关伴侣一键"},
        },
    ),
    # ================= PDF v2.32 §2.2.3 开关控制器系列 =================
    # PDF v2.32 §2.2.3 开关智控器
    "SL_S": {
        "name": "开关智控器",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P2": switch_io(),
                },
            },
        },
    },
    # PDF v2.32 §2.2.3 可调亮度开关智控器
    "SL_SPWM": {
        "name": "可调亮度开关智控器",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": _dimmable_pwm_light_io(),
                },
            },
        },
    },
    # PDF v2.32 §2.2.3 九路开关控制器（支持开关与点动按钮）
    "SL_P_SW": {
        "name": "九路开关控制器",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": _gang_switch_ios(
                    9, prefix="P", numbered_desc=False, press=True
                ),
            },
            "button": {
                "io_configs": {
                    f"P{idx}": {
                        "description": "button_press",
                        "data_type": "button",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "press": {"type": CMD_TYPE_PRESS, "val": 2},
                        },
                    }
                    for idx in range(1, 10)
                },
            },
        },
    },
    # ================= PDF v2.32 §2.2.4 随心开关（CUBE Clicker） =================
    # PDF v2.32 §2.2.4 随心开关（CUBE Clicker）
    "SL_SC_BB": {
        "name": "随心开关",
        "category": "button",
        "platforms": {
            "event": {
                "io_configs": {
                    "B": {
                        "description": "button_event",
                        "data_type": "button_state",
                        "processor_type": "direct_value",
                        "device_class": "button",
                        "event_types": ["button_press"],
                        "event_value_map": {
                            1: "button_press",
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "V": battery_sensor_io("battery"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.2.5 动态调光开关 =================
    # PDF v2.32 §2.2.5 动态调光开关（Dimmer Motion Controller，p.14-17、p.23、p.78）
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
                            "P3": motion_binary_io(),
                        },
                    },
                    "sensor": {
                        "io_configs": {
                            "P4": illuminance_sensor_io("direct_value"),
                            "P5": {
                                "description": "knob_enable",
                                "data_type": "config_bitmask",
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
                                _DM1_KEEP_TYPE,
                                {0: "auto", 1: "hz_50", 2: "hz_60", 3: "binary"},
                                shift=0,
                                mask=3,
                            ),
                            "P5_dimming_speed": select_field(
                                "P5",
                                "dimming_speed",
                                _DM1_KEEP_TYPE,
                                {0: "x8", 1: "x4", 2: "x2", 3: "x1"},
                                shift=2,
                                mask=3,
                            ),
                            "P5_sensitivity": select_field(
                                "P5",
                                "dimming_sensitivity",
                                _DM1_KEEP_TYPE,
                                {
                                    0: "high",
                                    1: "middle_high",
                                    2: "middle_low",
                                    3: "low",
                                },
                                shift=4,
                                mask=3,
                            ),
                            "P5_keep_default_brightness": _dm1_flag(
                                "keep_default_brightness", "P5", 8
                            ),
                            "P6_motion_turns_on": _dm1_flag(
                                "motion_turns_on", "P6", 24
                            ),
                            "P6_motion_end_turns_off": _dm1_flag(
                                "motion_end_turns_off", "P6", 25
                            ),
                            "P6_motion_keeps_brightness": _dm1_flag(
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
                                _DM1_KEEP_TYPE,
                                shift=9,
                                mask=0x7F,
                                scale=2,
                                min_value=0,
                                max_value=254,
                                step=2,
                            ),
                            "P5_min_brightness": _dm1_brightness(
                                "min_brightness", "P5", _DM1_KEEP_TYPE, 16
                            ),
                            "P5_max_brightness": _dm1_brightness(
                                "max_brightness", "P5", _DM1_KEEP_TYPE, 24
                            ),
                            # 实际秒数 = 码 * 4 + 2；bit8-23、bit27 在 PDF 中已划掉
                            "P6_lock_time": number_field(
                                "P6",
                                "motion_lock_time",
                                _DM1_KEEP_TYPE,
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
                    "P1": _dimmable_pwm_light_io(),
                },
            },
            "switch": {
                "io_configs": {
                    "P2": switch_io(
                        "indicator_switch",
                        entity_category="config",
                    ),
                },
            },
            "number": {
                "io_configs": {
                    "P2_on_brightness": _dm1_brightness(
                        "indicator_brightness_on", "P2", _DM1_INDICATOR, 8
                    ),
                    "P2_off_brightness": _dm1_brightness(
                        "indicator_brightness_off", "P2", _DM1_INDICATOR, 0
                    ),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.2.6 奇点开关模块 =================
    # PDF v2.32 §2.2.6 奇点开关模块三键（CUBE Switch Module）
    "SL_SW_MJ3": _plain_p_switch("奇点开关模块三键", 3, numbered_desc=False),
    # PDF v2.32 §2.2.6 奇点开关模块二键（CUBE Switch Module）
    "SL_SW_MJ2": _plain_p_switch("奇点开关模块二键", 2, numbered_desc=False),
    # PDF v2.32 §2.2.6 奇点开关模块一键（CUBE Switch Module）
    "SL_SW_MJ1": _plain_p_switch("奇点开关模块一键", 1, numbered_desc=False),
    # ================= PDF v2.32 §2.2.7 随心按键（CUBE Clicker2） =================
    # PDF v2.32 §2.2.7 随心按键（CUBE Clicker2）
    "SL_SC_BB_V2": {
        "name": "随心按键",
        "category": "button",
        "platforms": {
            "event": {
                "io_configs": {
                    "P1": {
                        "description": "button_event",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_gated_value",
                        "device_class": "button",
                        "event_types": [
                            "button_press",
                            "button_double_press",
                            "button_long_press",
                        ],
                        "event_value_map": {
                            1: "button_press",
                            2: "button_double_press",
                            255: "button_long_press",
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": battery_sensor_io("battery"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.2.8 星玉开关（Nature Switch） =================
    # PDF v2.32 §2.2.8 视界触摸开关三键/星玉开关/星雾开关
    "SL_SW_NS3": _traditional_color_switch(
        "视界触摸开关三键/星玉开关/星雾开关", 3, include_conversion=False
    ),
    # PDF v2.32 §2.2.8 视界触摸开关二键/星玉开关/星雾开关
    "SL_SW_NS2": _traditional_color_switch(
        "视界触摸开关二键/星玉开关/星雾开关", 2, include_conversion=False
    ),
    # PDF v2.32 §2.2.8 视界触摸开关一键/星玉开关/星雾开关
    "SL_SW_NS1": _traditional_color_switch(
        "视界触摸开关一键/星玉开关/星雾开关", 1, include_conversion=False
    ),
    # ================= PDF v2.32 §2.2.11 极星开关（120零火版） =================
    # PDF v2.32 §2.2.11 极星开关（120零火版）三键
    "SL_SW_BS3": _plain_p_switch("极星开关（120零火版）三键", 3, numbered_desc=True),
    # PDF v2.32 §2.2.11 极星开关（120零火版）二键
    "SL_SW_BS2": _plain_p_switch("极星开关（120零火版）二键", 2, numbered_desc=True),
    # PDF v2.32 §2.2.11 极星开关（120零火版）一键
    "SL_SW_BS1": _plain_p_switch("极星开关（120零火版）一键", 1, numbered_desc=True),
    # ================= PDF v2.32 §2.2.12 星玉调光开关（0-10V） =================
    # PDF v2.32 §2.2.12 星玉调光开关（0-10V）Dimming Light Switch
    "SL_SW_WW": {
        "name": "星玉调光开关(0-10V)",
        "category": "light",
        "version_required": False,
        "version_modes": {
            "V1": {
                "name": "星玉调光开关(0-10V)",
            },
        },
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": dimmer_brightness_io(),
                    "P2": color_temp_io(),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.2.14 星玉情景面板 =================
    # PDF v2.32 §2.2.14 星玉情景面板（Nature Switch Scene Panel，p.24）
    "SL_SW_NS6": {
        "name": "星玉情景面板",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": _gang_switch_ios(
                    6, prefix="P", desc_prefix="scene_switch"
                ),
            },
            "select": {
                "io_configs": {
                    f"P7_key{key}": select_field(
                        "P7",
                        f"panel_key{key}_function",
                        {"type": CMD_TYPE_SET_RAW_ON, "non_volatile": True},
                        _NS6_KEY_FUNCTIONS,
                        shift=(key - 1) * 4,
                        mask=0xF,
                    )
                    for key in range(1, 7)
                },
            },
        },
    },
}
