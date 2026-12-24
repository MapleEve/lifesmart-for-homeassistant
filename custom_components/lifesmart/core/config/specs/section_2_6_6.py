"""2.6.6 气体感应器(燃气)（Gas Sensor）

仓库规格 md「#### 2.6.6 气体感应器(燃气)（Gas Sensor）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_OFF, CMD_TYPE_ON, CMD_TYPE_SET_SENSITIVITY

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_CP": {
        "name": "气体感应器(燃气)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.39：P1 的 type%2==1 为燃气超过告警门限
                    "P1": {
                        "description": "gas_alarm",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "gas",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "gas_concentration",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "gas_threshold",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min_value": 90,
                        "max_value": 150,
                        "step": 1,
                        "mode": "box",
                        "commands": {
                            "set_sensitivity": {"type": CMD_TYPE_SET_SENSITIVITY},
                        },
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P3": {
                        "description": "alarm_sound",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                        },
                    },
                },
            },
        },
    },
}
