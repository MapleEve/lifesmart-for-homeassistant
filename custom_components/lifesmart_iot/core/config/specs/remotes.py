"""超级碗 SPOT / 红外遥控系列设备规格（PDF v2.32 §2.5）。

包含 §2.5 超级碗（SPOT）5 个型号。
"""

from typing import Any, Final

from ._builders import color_temp_io, dimmer_brightness_io
from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
)
from .setting_fields import select_field


def _spot_rgb_io() -> dict[str, Any]:
    """OD_WE_IRCTL 与 SL_SPOT 共用的 RGB；每次返回新对象，避免共享。"""
    return {
        "description": "rgb",
        "data_type": "spot_rgb_light",
        "processor_type": "direct_value",
        "has_brightness": False,
        "has_color": True,
        "has_color_temp": False,
        "switch_processor": "type_bit_0_switch",
        "color_processor": "rgbw_color",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
            "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
            "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.5 超级碗（SPOT） =================
    # PDF v2.32 §2.5 超级碗（基础版，蓝牙版）
    "MSL_IRCTL": {
        "name": "超级碗（基础版，蓝牙版）",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "RGBW": {
                        "description": "rgbw",
                        "data_type": "spot_rgbw_light",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": True,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "color_processor": "rgbw_color",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_color_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_color_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                    "DYN": {
                        "description": "dynamic_effect",
                        "data_type": "dynamic_effect",
                        "processor_type": "direct_value",
                        "has_brightness": False,
                        "has_color": False,
                        "has_color_temp": False,
                        "switch_processor": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "set_effect_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_effect_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
    # PDF v2.32 §2.5 超级碗（闪联版）
    "OD_WE_IRCTL": {
        "name": "超级碗（闪联版）",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "RGB": _spot_rgb_io(),
                },
            },
        },
    },
    # PDF v2.32 §2.5 超级碗（CoSS版）
    "SL_SPOT": {
        "name": "超级碗（CoSS版）",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "RGB": _spot_rgb_io(),
                },
            },
        },
    },
    # PDF v2.32 §2.5 红外吸顶灯（p.35）
    "SL_LI_IR": {
        "name": "红外吸顶灯",
        "category": "light",
        "platforms": {
            "light": {
                "io_configs": {
                    "P1": dimmer_brightness_io(),
                    "P2": color_temp_io(),
                },
            },
            # PDF p.35：夜灯五档，其他读数按区间归档
            "select": {
                "io_configs": {
                    "P3": select_field(
                        "P3",
                        "nightlight_level",
                        {"type": CMD_TYPE_SET_VAL},
                        {
                            0: "off",
                            63: "level_1",
                            127: "level_2",
                            195: "level_3",
                            255: "level_4",
                        },
                        value_ranges=(
                            (0, 1, "off"),
                            (1, 64, "level_1"),
                            (64, 128, "level_2"),
                            (128, 196, "level_3"),
                            (196, None, "level_4"),
                        ),
                    ),
                },
            },
        },
    },
    # PDF v2.33 §2.5 红外模块 / 超级碗（Mini版）（p.35、p.83）
    "SL_P_IR": {
        "name": "红外模块",
        "category": "remote",
        # 规格 2.5 SL_P_IR 的两条 Note：
        # 1. 红外模块/超级碗(Mini版)没有灯光控制，不需要关注 IO 属性，红外功能与
        #    其它超级碗相同，不映射 HA 灯光实体。
        # 2. 922 射频版本的超级碗(Mini版)用 P2 指示配对按钮状态：
        #    P2.type%2==1 按下，P2.type%2==0 松开（PDF 原文 P2 前多印一个波浪号，
        #    为印刷笔误）；仅指示按钮是否按下，不指示当前是否处于配对状态。
        # PDF v2.33 p.83：fullCls 带 V2 的是超级碗（Mini版）
        "version_required": False,
        "version_modes": {"V2": {"name": "超级碗（Mini版）"}},
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P2": {
                        "description": "pairing_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                        "entity_category": "diagnostic",
                        "translation_key": "pairing_button",
                        "only_if_reported": True,
                    },
                },
            },
        },
    },
}
