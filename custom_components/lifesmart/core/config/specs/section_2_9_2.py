"""2.9.2 新风系统（Fresh Air System）

仓库规格 md「#### 2.9.2 新风系统（Fresh Air System）」一节的设备规格。

PDF v2.32 第 54-55 页：P1 的 bit13-14 是工作模式（自动、手动、定时），开关机看 type
最低位；风速只在手动模式下设置有效。P1、P2 下发配置时 type 保持当前值，P3 没有写明
type，同样取当前值。P3 的取值范围 PDF 没有给出，上限取附录 3.5 的 16 位有符号数。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_TR_ACIPM": {
        "name": "新风系统",
        "category": "climate",
        "climate_config": {
            "template": "fan_hvac",
            "power_mode": "fan_only",
            "preset_modes": {
                "io_field": "P1",
                "bit_shift": 13,
                "bit_mask": 3,
                "modes": {
                    1: "auto",
                    2: "manual",
                    3: "timer",
                },
            },
            "fan_modes": {
                "io_field": "P2",
                "modes": {
                    0: "off",
                    1: "low",
                    2: "medium",
                    3: "high",
                },
                "requires_preset": "manual",
            },
        },
        "platforms": {
            "climate": {
                "io_configs": {
                    "P1": {
                        "description": "sl_tr_acipm",
                        "data_type": "hvac_mode",
                        "processor_type": "direct_value",
                        "commands": {
                            "on": {
                                "type": CMD_TYPE_ON,
                                "val": 1,
                            },
                            "off": {
                                "type": CMD_TYPE_OFF,
                                "val": 0,
                            },
                            "set_mode": {"type_from_state": True},
                        },
                    },
                    "P2": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type_from_state": True,
                                "fan_modes": {
                                    "off": 0,
                                    "low": 1,
                                    "medium": 2,
                                    "high": 3,
                                },
                            },
                        },
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P3": {
                        "description": "set_VOC",
                        "data_type": "voc_concentration",
                        "processor_type": "val_div_10",
                        "device_class": "volatile_organic_compounds_parts",
                        "unit_of_measurement": "ppm",
                        "scale": 0.1,
                        "min": 0,
                        "max": 3276.7,
                        "step": 0.1,
                        "mode": "box",
                        "entity_category": "config",
                        "translation_key": "voc_setpoint",
                        "commands": {"set_value": {"type_from_state": True}},
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P4": {
                        "description": "VOC",
                        "data_type": "voc_concentration",
                        "processor_type": "val_div_10",
                        "device_class": "volatile_organic_compounds_parts",
                        "unit_of_measurement": "ppm",
                        "state_class": "measurement",
                    },
                    "P5": {
                        "description": "PM2.5",
                        "data_type": "pm25",
                        "processor_type": "v_field",
                        "device_class": "pm25",
                        "unit_of_measurement": "μg/m³",
                        "state_class": "measurement",
                    },
                    "P6": {
                        "description": "temperature",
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
