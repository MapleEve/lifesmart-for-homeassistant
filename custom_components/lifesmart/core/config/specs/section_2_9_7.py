"""2.9.7 艾弗纳 KV11（Controlador EFFNER KV11）

仓库规格 md「#### 2.9.7 艾弗纳 KV11（Controlador EFFNER KV11）」一节的设备规格。

PDF v2.32 第 59-60 页：MODE 的 0-1 位与 2-3 位各是一个两位字段，页上写的 0x01、0x10
是字段的二进制写法（01 为 1，10 为 2）。两位字段最大为 3，按十六进制读 0x10 是 16，
既不在 0-1 位也不在 2-3 位；两个字段写的是同一组 01、10，其余的 00、11 对应同页的
「其它值则为未知」。MODE、F1、F2 下发时 type 保持当前值，PDF 没有给出数值，未知时不
下发。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "V_FRESH_P": {
        "name": "艾弗纳KV11新风控制器",
        "category": "climate",
        "climate_config": {
            "template": "fresh_air",
            "power_mode": "fan_only",
            "preset_modes": {
                "io_field": "MODE",
                "bit_shift": 0,
                "bit_mask": 0b11,
                "modes": {
                    0b01: "manual",
                    0b10: "timer",
                },
            },
            "fan_modes": {
                "io_field": "F1",
                "modes": {0: "off", 15: "low", 45: "medium", 75: "high"},
            },
            "temperature": {"current_io": "T"},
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
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_mode": {"type_from_state": True},
                        },
                    },
                    "F1": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_fan_speed": {
                                "type_from_state": True,
                                "fan_modes": {
                                    "off": 0,
                                    "low": 15,
                                    "medium": 45,
                                    "high": 75,
                                },
                            },
                        },
                    },
                },
            },
            "select": {
                "io_configs": {
                    "F2": {
                        "description": "exhaust_fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "options": {0: "off", 15: "low", 45: "medium", 75: "high"},
                        "value_ranges": [
                            (0, 1, "off"),
                            (1, 30, "low"),
                            (30, 65, "medium"),
                            (65, None, "high"),
                        ],
                        "translation_key": "exhaust_fan_speed",
                        "commands": {"set_fan_speed": {"type_from_state": True}},
                    },
                    "MODE_function": {
                        "description": "mode_function",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "io": "MODE",
                        "bit_shift": 2,
                        "bit_mask": 0b11,
                        "options": {0b01: "heat_exchange", 0b10: "anti_frost"},
                        "translation_key": "mode_function",
                        "commands": {"set_mode": {"type_from_state": True}},
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "T": {
                        "description": "ambient_temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
