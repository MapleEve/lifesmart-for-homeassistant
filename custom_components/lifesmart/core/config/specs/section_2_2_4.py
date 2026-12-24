"""2.2.4 随心开关（CUBE Clicker）

仓库规格 md「#### 2.2.4 随心开关（CUBE Clicker）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_BB": {
        "name": "随心开关",
        "category": "button",
        "platforms": {
            "event": {
                "io_configs": {
                    "B": {
                        "description": "button_event",
                        "data_type": "button_state",
                        "processor_type": "direct_value",
                        "device_class": "button",
                        "event_types": ["button_press"],
                        "event_value_map": {
                            1: "button_press",
                        },
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "V": {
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
