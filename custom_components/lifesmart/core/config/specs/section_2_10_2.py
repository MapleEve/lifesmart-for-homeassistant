"""2.10.2 通用控制器(HA)（HA Interface Adapter）

仓库规格 md「#### 2.10.2 通用控制器(HA)（HA Interface Adapter）」一节的设备规格。

PDF v2.32 第 63-65 页：P1 位定义与 2.10.1 相同，bit31 对本型号一直为 1，工作模式
总是可写。P8~P10 是独立的 HA 开关，不受工作模式影响。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
)
from .section_2_10_1 import mode_platforms, root_platforms


def _status_io() -> dict[str, Any]:
    """P5/P6/P7 状态触发 IO；每次调用返回全新的 dict。"""
    return {
        "description": "status",
        "data_type": "status_input",
        "processor_type": "type_bit_0_switch",
    }


def _curtain_io(action: str) -> dict[str, Any]:
    """窗帘模式下的 P2/P3/P4 IO；每次调用返回全新的 dict。"""
    return {
        "description": "curtain",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {action: {"type": CMD_TYPE_ON, "val": 1}},
    }


def _switch_io() -> dict[str, Any]:
    """P2/P3/P4 三路开关与 P8/P9/P10 HA 开关 IO；每次调用返回全新的 dict。"""
    return {
        "description": "switch",
        "data_type": "binary_switch",
        "processor_type": "type_bit_0_switch",
        "commands": {
            "on": {"type": CMD_TYPE_ON, "val": 1},
            "off": {"type": CMD_TYPE_OFF, "val": 0},
        },
    }


def _ha_switches() -> dict[str, dict[str, Any]]:
    """P8~P10 HA 开关。"""
    return {"P8": _switch_io(), "P9": _switch_io(), "P10": _switch_io()}


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_JEMA": {
        "name": "通用控制器(HA)",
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
                    **mode_platforms(
                        None,
                        binary_sensor={
                            "P5": _status_io(),
                            "P6": _status_io(),
                            "P7": _status_io(),
                        },
                        # PDF p.63-64：P2~P4 为 Ctrl1~Ctrl3，RW，没有工作模式限制
                        switch={
                            "P2": _switch_io(),
                            "P3": _switch_io(),
                            "P4": _switch_io(),
                            **_ha_switches(),
                        },
                    ),
                },
                "cover_mode": {
                    "condition": "(P1>>24)&0xe in [2,4,6]",
                    **mode_platforms(
                        None,
                        cover={
                            "P2": _curtain_io("open"),
                            "P3": _curtain_io("close"),
                            "P4": _curtain_io("stop"),
                        },
                        switch=_ha_switches(),
                    ),
                },
                "switch_mode": {
                    "condition": "(P1>>24)&0xe in [8,10]",
                    **mode_platforms(
                        None,
                        switch={
                            "P2": _switch_io(),
                            "P3": _switch_io(),
                            "P4": _switch_io(),
                            **_ha_switches(),
                        },
                    ),
                },
                # PDF 没有定义 12、14：只保留配置实体与 HA 开关
                "reserved_mode": {
                    "condition": "(P1>>24)&0xe in [12,14]",
                    **mode_platforms(None, switch=_ha_switches()),
                },
            },
        },
        "platforms": root_platforms(
            None,
            cover={
                "P2": _curtain_io("open"),
                "P3": _curtain_io("close"),
                "P4": _curtain_io("stop"),
            },
            switch={
                "P2": _switch_io(),
                "P3": _switch_io(),
                "P4": _switch_io(),
                **_ha_switches(),
            },
            binary_sensor={
                "P5": _status_io(),
                "P6": _status_io(),
                "P7": _status_io(),
            },
        ),
    },
}
