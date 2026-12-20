"""2.10.3 DLT电量计量

仓库规格 md「#### 2.10.3 DLT电量计量」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "V_DLT645_P": {
        "name": "DLT电量计量器",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "EE": {
                        "description": "energy",
                        "data_type": "energy_consumption",
                        "processor_type": "ieee754_or_friendly",
                        "unit_of_measurement": "kWh",
                        "device_class": "energy",
                        "state_class": "total_increasing",
                    },
                    "EP": {
                        "description": "power",
                        "data_type": "power",
                        "processor_type": "ieee754_or_friendly",
                        "unit_of_measurement": "W",
                        "device_class": "power",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
