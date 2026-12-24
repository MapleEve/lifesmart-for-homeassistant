"""2.6.10 环境感应器(CO2)（CO2 Sensor）

仓库规格 md「#### 2.6.10 环境感应器(CO2)（CO2 Sensor）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_CA": {
        "name": "环境感应器(CO2)",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "temperature",
                        "data_type": "temperature",
                        "processor_type": "val_div_10",
                        "device_class": "temperature",
                        "unit_of_measurement": "°C",
                        "state_class": "measurement",
                    },
                    "P2": {
                        "description": "humidity",
                        "data_type": "humidity",
                        "processor_type": "val_div_10",
                        "device_class": "humidity",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                    "P3": {
                        "description": "co2_concentration",
                        "data_type": "co2_concentration",
                        "processor_type": "v_field",
                        "device_class": "carbon_dioxide",
                        "unit_of_measurement": "ppm",
                        "state_class": "measurement",
                    },
                    "P4": {
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                    "P5": {
                        "description": "usb_voltage",
                        "data_type": "voltage",
                        "processor_type": "direct_value",
                        "device_class": "voltage",
                        "unit_of_measurement": "V",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
