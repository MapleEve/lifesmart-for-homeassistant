"""2.6.8 ELIQ电量计量器（ELIQ）

仓库规格 md「#### 2.6.8 ELIQ电量计量器（ELIQ）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "ELIQ_EM": {
        "name": "ELIQ电量计量器",
        "category": "sensor",
        "platforms": {
            "sensor": {
                "io_configs": {
                    "EPA": {
                        "description": "average_power",
                        "data_type": "power",
                        "processor_type": "direct_value",
                        "device_class": "power",
                        "unit_of_measurement": "W",
                        "state_class": "measurement",
                    },
                },
            },
        },
    },
}
