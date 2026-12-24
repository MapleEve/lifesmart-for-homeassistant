"""2.6.3 环境感应器（Env Sensor）

仓库规格 md「#### 2.6.3 环境感应器（Env Sensor）」一节的设备规格。
"""

from typing import Any, Final


def _env_platforms() -> dict[str, Any]:
    """SL_SC_THL 与 SL_SC_BE 共用的温湿度/光照/电量；每次返回新对象。"""
    return {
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
                "H": {
                    "description": "humidity",
                    "data_type": "humidity",
                    "processor_type": "val_div_10",
                    "device_class": "humidity",
                    "unit_of_measurement": "%",
                    "state_class": "measurement",
                },
                "Z": {
                    "description": "illuminance",
                    "data_type": "illuminance",
                    "processor_type": "v_field",
                    "device_class": "illuminance",
                    "unit_of_measurement": "lx",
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
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_THL": {
        "name": "环境感应器",
        "category": "sensor",
        "platforms": _env_platforms(),
    },
    "SL_SC_BE": {
        "name": "多功能(CUBE)环境感应器",
        "category": "sensor",
        "platforms": _env_platforms(),
    },
}
