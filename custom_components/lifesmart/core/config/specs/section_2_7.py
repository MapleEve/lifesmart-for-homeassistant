"""2.7 空气净化器（AIR Purifier）

仓库规格 md「### 2.7 空气净化器（AIR Purifier）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_VAL
from .setting_fields import select_field

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "OD_MFRESH_M8088": {
        "name": "空气净化器",
        "category": "fan",
        "platforms": {
            "switch": {
                "io_configs": {
                    "O": {
                        "description": "switch",
                        "data_type": "binary_switch",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                        },
                    },
                },
            },
            # PDF p.49：RM 六个模式；命令栏为空，沿用 0xCF
            "select": {
                "io_configs": {
                    "RM": select_field(
                        "RM",
                        "purifier_mode",
                        {"type": CMD_TYPE_SET_VAL},
                        {
                            0: "auto",
                            1: "fan_1",
                            2: "fan_2",
                            3: "fan_3",
                            4: "fan_max",
                            5: "sleep",
                        },
                    ),
                },
            },
            "sensor": {
                "io_configs": {
                    "T": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "°C",
                        "device_class": "temperature",
                        "state_class": "measurement",
                    },
                    "H": {
                        "description": "humidity",
                        "data_type": "humidity",
                        "processor_type": "val_div_10",
                        "unit_of_measurement": "%",
                        "device_class": "humidity",
                        "state_class": "measurement",
                    },
                    "PM": {
                        "description": "PM2.5",
                        "data_type": "pm25",
                        "processor_type": "v_field",
                        "unit_of_measurement": "μg/m³",
                        "device_class": "pm25",
                        "state_class": "measurement",
                    },
                    "FL": {
                        "description": "filter_life",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "h",
                        "state_class": "measurement",
                    },
                    "UV": {
                        "description": "uv_index",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                    },
                },
            },
        },
    },
}
