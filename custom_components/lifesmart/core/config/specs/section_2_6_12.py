"""2.6.12 云防门窗感应器（DEFED Window/Door）

仓库规格 md「#### 2.6.12 云防门窗感应器（DEFED Window/Door）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_DF_GG": {
        "name": "云防门窗感应器（DEFED Window/Door）",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "A": {
                        "description": "current_state",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "door",
                    },
                    "A2": {
                        "description": "external_sensor_state",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "door",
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
        },
    },
}
