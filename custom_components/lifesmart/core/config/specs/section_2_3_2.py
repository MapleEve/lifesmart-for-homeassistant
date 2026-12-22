"""2.3.2 DOOYA窗帘电机

仓库规格 md「#### 2.3.2 DOOYA窗帘电机」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_SET_CONFIG, CMD_TYPE_SET_VAL

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_DOOYA": {
        "name": "窗帘电机",
        "category": "cover",
        "version_required": False,
        "version_modes": {
            "V2": {
                "name": "速接窗帘电机",
            },
            "V3": {
                "name": "卷帘电机",
            },
            "V4": {
                "name": "卷帘电机(锂电池)",
            },
            "V5": {
                "name": "智能梦幻窗帘电机",
            },
            "V6": {
                "name": "超静音智能卷帘电机",
            },
            "V7": {
                "name": "窗帘电机(锂电池)，同速接窗帘电机",
            },
            "V8": {
                "name": "卷帘电机",
            },
            "V9": {
                "name": "智能梦幻窗帘电机",
            },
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
                            "open": {
                                "type": CMD_TYPE_SET_VAL,
                                "val": 100,
                            },
                            "close": {
                                "type": CMD_TYPE_SET_VAL,
                                "val": 0,
                            },
                            "stop": {
                                "type": CMD_TYPE_SET_CONFIG,
                                "val": 128,
                            },
                            "set_position": {
                                "type": CMD_TYPE_SET_VAL,
                            },
                        },
                    },
                },
            },
        },
    },
}
