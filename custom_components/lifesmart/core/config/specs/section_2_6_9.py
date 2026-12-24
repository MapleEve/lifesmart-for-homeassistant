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
                        # PDF p.41：9V 电池的实际电压是 (val/100)*3；外接 12V
                        # 供电时该值无效，PDF 没有给出判断办法，所以默认停用
                        "extra_sensors": {
                            "battery_voltage": {
                                "description": "battery_voltage",
                                "data_type": "voltage",
                                "processor_type": "direct_value",
                                "scale": 0.03,
                                "device_class": "voltage",
                                "unit_of_measurement": "V",
                                "state_class": "measurement",
                                "entity_category": "diagnostic",
                                "entity_registry_enabled_default": False,
                                "translation_key": "battery_voltage",
                            },
                        },
                    },
                },
            },
        },
    },
}
