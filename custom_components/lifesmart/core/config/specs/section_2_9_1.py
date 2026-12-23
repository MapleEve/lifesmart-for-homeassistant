"""2.9.1 智控器空调面板（Central AIR Board）

仓库规格 md「#### 2.9.1 智控器空调面板（Central AIR Board）」一节的设备规格。

PDF v2.32 第 54 页：MODE、F、tT 下发时 type 保持原样，当前 type 未知时用同页写明的
0xCE、0xCE、0x88。PDF 没有给目标温度范围，沿用 main 的 10 至 35。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "V_AIR_P": {
        "name": "智控器空调面板",
        "category": "climate",
        "climate_config": {
            "template": "standard_hvac",
            "hvac_modes": {
                "io_field": "MODE",
                "modes": {
                    1: "auto",
                    2: "fan_only",
                    3: "cool",
                    4: "heat",
                    5: "dry",
                },
            },
            "temperature": {
                "target_io": "tT",
                "current_io": "T",
                "range": [10, 35],
                "precision": 0.1,
            },
            "fan_modes": {
                "io_field": "F",
                "modes": {15: "low", 45: "medium", 75: "high"},
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "O": {
                        "description": "switch",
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
                    "MODE": {
                        "description": "mode",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_mode": {
                                "type_from_state": True,
                                "fallback_type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                    "F": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_fan_speed": {
                                "type_from_state": True,
                                "fallback_type": CMD_TYPE_SET_CONFIG,
                                "fan_modes": {"low": 15, "medium": 45, "high": 75},
                            },
                        },
                    },
                    "tT": {
                        "description": "target_temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "unit_of_measurement": "°C",
                        "commands": {
                            "set_temperature": {
                                "type_from_state": True,
                                "fallback_type": CMD_TYPE_SET_TEMP_DECIMAL,
                            },
                        },
                    },
                    "T": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "v_field",
                        "unit_of_measurement": "°C",
                    },
                },
            },
        },
    },
}
