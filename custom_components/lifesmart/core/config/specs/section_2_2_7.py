"""2.2.7 随心按键（CUBE Clicker2）

仓库规格 md「#### 2.2.7 随心按键（CUBE Clicker2）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_BB_V2": {
        "name": "随心按键",
        "category": "button",
        "platforms": {
            "event": {
                "io_configs": {
                    "P1": {
                        "description": "button_event",
                        "data_type": "button_state",
                        "processor_type": "type_bit_0_gated_value",
                        "device_class": "button",
                        "event_types": [
                            "button_press",
                            "button_double_press",
                            "button_long_press",
                        ],
                        "event_value_map": {
                            1: "button_press",
                            2: "button_double_press",
                            255: "button_long_press",
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "battery",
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
