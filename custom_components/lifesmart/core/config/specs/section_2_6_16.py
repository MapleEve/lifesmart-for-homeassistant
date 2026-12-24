"""2.6.16 噪音感应器（Noise Sensor）

仓库规格 md「#### 2.6.16 噪音感应器（Noise Sensor）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_RAW_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_VAL,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_CN": {
        "name": "噪音感应器(Noise Sensor)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.45：P1 的 type%2==1 为噪音超过告警门限
                    "P1": {
                        "description": "noise_alarm",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "noise_level",
                        "data_type": "noise_level",
                        "processor_type": "direct_value",
                        "device_class": "sound_pressure",
                        "unit_of_measurement": "dB",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "noise_threshold_setting",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min": 0,
                        "max": 4294967295,
                        "step": 1,
                        "mode": "box",
                        "commands": {"set_value": {"type": CMD_TYPE_SET_RAW_ON}},
                    },
                    "P4": {
                        "description": "noise_calibration",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min": -128,
                        "max": 127,
                        "step": 1,
                        "mode": "box",
                        "unit_of_measurement": "dB",
                        "commands": {"set_value": {"type": CMD_TYPE_SET_VAL}},
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P3": {
                        "description": "alarm_setting",
                        "data_type": "alarm_playback",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                            "set_config_on": {"type": CMD_TYPE_SET_RAW_ON},
                            "set_config_off": {"type": CMD_TYPE_SET_RAW_OFF},
                        },
                    },
                },
            },
        },
    },
}
