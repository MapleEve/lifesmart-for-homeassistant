"""2.6.4 水浸传感器（Water Flooding Sensor）

仓库规格 md「#### 2.6.4 水浸传感器（Water Flooding Sensor）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_WA": {
        "name": "水浸感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "WA": {
                        "description": "water_leak_detection",
                        "data_type": "binary_sensor",
                        "processor_type": "water_leak_sensor",
                        "attribute_generator": "raw_value_attributes",
                        "attribute_config": {"raw_fields": ["val"]},
                        "device_class": "moisture",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "WA": {
                        "description": "electric",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "unit_of_measurement": "μS/cm",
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
