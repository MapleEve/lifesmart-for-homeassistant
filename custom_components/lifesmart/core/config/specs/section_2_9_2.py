"""2.9.2 新风系统（Fresh Air System）

仓库规格 md「#### 2.9.2 新风系统（Fresh Air System）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_CONFIG

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_TR_ACIPM": {
        "name": "新风系统",
        "category": "climate",
        "climate_config": {
            "template": "fan_hvac",
            "hvac_modes": {
                "io_field": "P1",
                "bit_shift": 13,
                "bit_mask": 3,
                "modes": {
                    1: "auto",
                    2: "fan_only",
                },
            },
            "fan_modes": {
                "io_field": "P2",
                "modes": {
                    1: "low",
                    2: "medium",
                    3: "high",
                },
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
                            "set_mode": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
                    },
                    "P2": {
                        "description": "fan_speed",
                        "data_type": "fan_speed",
                        "processor_type": "direct_value",
                        "commands": {
                            "set_config": {
                                "type": CMD_TYPE_SET_CONFIG,
                                "fan_modes": {
                                    "low": 1,
                                    "medium": 2,
                                    "high": 3,
                                },
                            },
                        },
                    },
                    "P3": {
                        "description": "set_VOC",
                        "data_type": "voc_concentration",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "ppm",
                        "commands": {
                            "set_voc": {
                                "type": CMD_TYPE_SET_CONFIG,
                            },
                        },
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
