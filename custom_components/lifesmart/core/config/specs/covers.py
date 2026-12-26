"""窗帘与车库门系列设备规格（PDF v2.32 §2.3、§2.11）。

包含 4 个规格小节共 6 个型号：
- §2.3.1 窗帘控制开关（3 个型号）
- §2.3.2 DOOYA 窗帘电机（1 个型号）
- §2.3.3 智界窗帘电机智控器（1 个型号）
- §2.11 车库门（Garage Door）（1 个型号）
"""

from typing import Any, Final

from ._builders import (
    battery_sensor_io,
    brightness_indicator_io,
    color_indicator_io,
)
from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
)


def _cover_action_io(
    description: str,
    action: str,
    *,
    data_type: str = "binary_switch",
) -> dict[str, Any]:
    """构造无位置反馈窗帘动作 IO（open/close/stop）；每次返回新 dict。"""
    return {
        "description": description,
        "data_type": data_type,
        "processor_type": "type_bit_0_switch",
        "commands": {
            action: {"type": CMD_TYPE_ON, "val": 1},
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.3.1 窗帘控制开关 =================
    # PDF v2.32 §2.3.1 窗帘控制器
    "SL_SW_WIN": {
        "name": "窗帘控制器",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "OP", "close": "CL", "stop": "ST"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "OP": _cover_action_io(
                        "open_curtain", "open", data_type="cover_control"
                    ),
                    "CL": _cover_action_io(
                        "close_curtain", "close", data_type="cover_control"
                    ),
                    "ST": _cover_action_io(
                        "stop", "stop", data_type="cover_control"
                    ),
                },
            },
            "light": {
                "io_configs": {
                    "dark": brightness_indicator_io("indicator_brightness_off"),
                    "bright": brightness_indicator_io("indicator_brightness_on"),
                },
            },
        },
    },
    # PDF v2.32 §2.3.1 流光窗帘控制器
    "SL_CN_IF": {
        "name": "流光窗帘控制器",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P1", "close": "P3", "stop": "P2"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P1": _cover_action_io("open_curtain", "open"),
                    "P2": _cover_action_io("stop", "stop"),
                    "P3": _cover_action_io("close_curtain", "close"),
                },
            },
            "light": {
                "io_configs": {
                    "P4": color_indicator_io(
                        "open_panel_indicator_color", has_brightness=True
                    ),
                    "P5": color_indicator_io(
                        "stop_indicator_color", has_brightness=True
                    ),
                    "P6": color_indicator_io(
                        "close_panel_indicator_color", has_brightness=True
                    ),
                },
            },
        },
    },
    # PDF v2.32 §2.3.1 格致/塞纳三键窗帘
    "SL_CN_FE": {
        "name": "格致/塞纳三键窗帘",
        "category": "cover",
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P1", "close": "P3", "stop": "P2"},
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P1": _cover_action_io("open_curtain", "open"),
                    "P2": _cover_action_io("stop", "stop"),
                    "P3": _cover_action_io("close_curtain", "close"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.3.2 DOOYA窗帘电机 =================
    # PDF v2.32 §2.3.2 DOOYA窗帘电机（p.27）
    "SL_DOOYA": {
        "name": "窗帘电机",
        "category": "cover",
        "version_required": False,
        "version_modes": {
            "V2": {"name": "速接窗帘电机"},
            "V3": {"name": "卷帘电机"},
            "V4": {"name": "卷帘电机(锂电池)"},
            "V5": {"name": "智能梦幻窗帘电机"},
            "V6": {"name": "超静音智能卷帘电机"},
            "V7": {"name": "窗帘电机(锂电池)，同速接窗帘电机"},
            "V8": {"name": "卷帘电机"},
            "V9": {"name": "智能梦幻窗帘电机"},
        },
        "cover_features": {
            "position_feedback": True,
            # 规格 PDF 第 27 页：P1 是状态口、P2 是控制口，同一台电机只建 P1 一个实体
            "status_io": "P1",
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P1": {
                        "description": "curtain_status",
                        "data_type": "position_status",
                        "processor_type": "dooya_cover_position",
                    },
                    "P2": {
                        "description": "position_control",
                        "data_type": "position_control",
                        "processor_type": "direct_value",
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
    # ================= PDF v2.32 §2.3.3 智界窗帘电机智控器 =================
    # PDF v2.32 §2.3.3 智界窗帘电机智控器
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
                    "P2": _cover_action_io("open_curtain", "open"),
                    "P3": _cover_action_io("close_curtain", "close"),
                    "P4": _cover_action_io("stop", "stop"),
                },
            },
            "sensor": {
                "io_configs": {
                    "P8": battery_sensor_io("battery"),
                },
            },
        },
    },
    # ================= PDF v2.32 §2.11 车库门（Garage Door） =================
    # PDF v2.32 §2.11 车库门（p.69）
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
