"""2.6.15 云防遥控器（DEFED Key Fob）

仓库规格 md「#### 2.6.15 云防遥控器（DEFED Key Fob）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_DF_BB": {
        "name": "云防遥控器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "eB1": {
                        "description": "arm_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                    "eB2": {
                        "description": "disarm_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                    "eB3": {
                        "description": "warning_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                    "eB4": {
                        "description": "home_button",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_switch",
                    },
                },
            },
            "sensor": {
                "io_configs": {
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
        },
    },
}
