"""2.2.14 星玉情景面板（Nature Switch Scene Panel）

仓库规格 md「#### 2.2.14 星玉情景面板（Nature Switch Scene Panel）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_RAW_ON
from .setting_fields import select_field

# PDF p.24：每个按键占 4 bit；0 为 5 秒自复位，1-3 绑定继电器，
# 4-14 延迟关闭 5+(X-3)*15 秒，15 为通用开关
_KEY_FUNCTIONS: Final = {
    0: "auto_off_5s",
    1: "relay_l1",
    2: "relay_l2",
    3: "relay_l3",
    **{code: f"auto_off_{5 + (code - 3) * 15}s" for code in range(4, 15)},
    15: "no_auto_off",
}

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SW_NS6": {
        "name": "星玉情景面板",
        "category": "switch",
        "platforms": {
            "switch": {
                "io_configs": {
                    "P1": {
                        "description": "scene_switch_1",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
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
                    "P2": {
                        "description": "scene_switch_2",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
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
                    "P3": {
                        "description": "scene_switch_3",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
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
                    "P4": {
                        "description": "scene_switch_4",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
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
                    "P5": {
                        "description": "scene_switch_5",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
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
                    "P6": {
                        "description": "scene_switch_6",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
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
            "select": {
                "io_configs": {
                    f"P7_key{key}": select_field(
                        "P7",
                        f"panel_key{key}_function",
                        {"type": CMD_TYPE_SET_RAW_ON, "non_volatile": True},
                        _KEY_FUNCTIONS,
                        shift=(key - 1) * 4,
                        mask=0xF,
                    )
                    for key in range(1, 7)
                },
            },
        },
    },
}
