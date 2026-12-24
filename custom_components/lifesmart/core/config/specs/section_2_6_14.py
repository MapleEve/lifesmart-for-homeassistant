"""2.6.14 云防室内警铃（DEFED Indoor Siren）

仓库规格 md「#### 2.6.14 云防室内警铃（DEFED Indoor Siren）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_DF_SR": {
        "name": "云防室内警铃（DEFED Indoor Siren）",
        "category": "siren",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.44：V 的 type%2==1 为低电报警
                    "V": {
                        "description": "low_battery",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "battery",
                    },
                    "SR": {
                        "description": "siren_playing",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "sound",
                    },
                    "TR": {
                        "description": "tamper",
                        "data_type": "tamper_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "tamper",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "T": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                    "V": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                },
            },
            "siren": {
                "io_configs": {
                    "P1": {
                        "description": "alarm_setting",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "rw": "RW",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_value": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_value_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
}
