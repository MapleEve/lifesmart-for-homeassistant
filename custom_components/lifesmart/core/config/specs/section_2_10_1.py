"""2.10.1 通用控制器（General Controller）

仓库规格 md「#### 2.10.1 通用控制器（General Controller）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
)


def _status_io() -> dict[str, Any]:
    """P5/P6/P7 状态触发 IO；每次调用返回全新的 dict。"""
    return {
        "description": "status",
        "data_type": "status_input",
        "processor_type": "type_bit_0_switch",
        "device_class": "moving",
    }


def _curtain_io(description: str, action: str) -> dict[str, Any]:
    """窗帘模式下的 P2/P3/P4 IO；每次调用返回全新的 dict。"""
    return {
        "description": description,
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {action: {"type": CMD_TYPE_ON, "val": 1}},
    }


def _switch_io() -> dict[str, Any]:
    """自由模式与三路开关模式下的 P2/P3/P4 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _control_config_io() -> dict[str, Any]:
    """P1 控制参数 IO；每次调用返回全新的 dict。"""
    return {
        "description": "control",
        "data_type": "control_config",
        "processor_type": "direct_value",
        "commands": {"set_config": {"type": CMD_TYPE_SET_CONFIG}},
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_P": {
        "name": "通用控制器",
        "category": "cover",
        "dynamic": True,
        "cover_features": {
            "position_feedback": False,
            "optimistic_mode": True,
            "control_mapping": {"open": "P2", "close": "P3", "stop": "P4"},
            "control_modes": {
                "free_mode": {
                    "condition": "(P1>>24)&0xe == 0",
                    # PDF 未定义 P1 缺失；按自由模式解析，保住老用户已有的 P5~P7
                    "default_when_missing": True,
                    "binary_sensor": {
                        "P5": _status_io(),
                        "P6": _status_io(),
                        "P7": _status_io(),
                    },
                    # PDF p.62：P2~P4 为 Ctrl1~Ctrl3，RW，没有工作模式限制
                    "switch": {
                        "P2": _switch_io(),
                        "P3": _switch_io(),
                        "P4": _switch_io(),
                    },
                },
                "cover_mode": {
                    "condition": "(P1>>24)&0xe in [2,4,6]",
                    "cover": {
                        "P2": _curtain_io("open_curtain", "open"),
                        "P3": _curtain_io("close_curtain", "close"),
                        "P4": _curtain_io("curtain", "stop"),
                    },
                },
                "switch_mode": {
                    "condition": "(P1>>24)&0xe in [8,10]",
                    "switch": {
                        "P2": _switch_io(),
                        "P3": _switch_io(),
                        "P4": _switch_io(),
                    },
                },
            },
        },
        "platforms": {
            "cover": {
                "io_configs": {
                    "P2": _curtain_io("open_curtain", "open"),
                    "P3": _curtain_io("close_curtain", "close"),
                    "P4": _curtain_io("curtain", "stop"),
                },
            },
            "switch": {
                "io_configs": {
                    "P2": _switch_io(),
                    "P3": _switch_io(),
                    "P4": _switch_io(),
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "P5": _status_io(),
                    "P6": _status_io(),
                    "P7": _status_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": _control_config_io(),
                },
            },
        },
    },
}
