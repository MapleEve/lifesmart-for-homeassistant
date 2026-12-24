"""2.6.9 烟雾感应器（Smoke Sensor）

仓库规格 md「#### 2.6.9 烟雾感应器（Smoke Sensor）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_P_A": {
        "name": "烟雾感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": {
                        "description": "smoke_alarm",
                        "data_type": "alarm_status",
                        "processor_type": "motion_sensor",
                        "device_class": "smoke",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "voltage",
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
