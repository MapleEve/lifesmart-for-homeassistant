"""2.6.1 门禁感应器（Guard Sensor）

仓库规格 md「#### 2.6.1 门禁感应器（Guard Sensor）」一节的设备规格。
"""

from typing import Any, Final


def _guard_state_io() -> dict[str, Any]:
    """SL_SC_G 与 SL_SC_BG 共用的门禁状态 G；每次返回新对象，避免共享。"""
    return {
        "description": "current_state",
        "rw": "R",
        "data_type": "binary_sensor",
        "processor_type": "door_window_sensor",
        "device_class": "door",
    }


def _battery_io() -> dict[str, Any]:
    """val 为原始电压，v 为剩余电量百分比 [0,100]；每次返回新对象。"""
    return {
        "description": "energy",
        "data_type": "battery",
        "processor_type": "battery_percentage",
        "device_class": "battery",
        "unit_of_measurement": "%",
        "state_class": "measurement",
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_G": {
        "name": "门禁感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "G": _guard_state_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "V": _battery_io(),
                },
            },
        },
    },
    "SL_SC_BG": {
        "name": "多功能(CUBE)门禁感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "G": _guard_state_io(),
                    "B": {
                        "description": "button",
                        "data_type": "button",
                        "processor_type": "motion_sensor",
                    },
                    "AXS": {
                        "description": "vibration_status",
                        "data_type": "binary_sensor",
                        "processor_type": "motion_sensor",
                        "device_class": "vibration",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "V": _battery_io(),
                },
            },
        },
    },
    "SL_SC_GS": {
        "name": "门窗感应器",
        "category": "sensor",
        # PDF p.36：P1 门禁状态、P2 震动状态（val 为震动强度）、P3 电量。
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": {
                        "description": "current_state",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "door",
                    },
                    "P2": {
                        "description": "vibration_status",
                        "data_type": "binary_sensor",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "vibration",
                        # PDF p.36：val 为震动强度
                        "attribute_generator": "raw_value_attributes",
                        "attribute_config": {"raw_fields": ["val"]},
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P3": _battery_io(),
                },
            },
        },
    },
}
