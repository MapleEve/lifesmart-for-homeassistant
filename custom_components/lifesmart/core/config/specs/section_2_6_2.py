"""2.6.2 动态感应器（Motion Sensor）

仓库规格 md「#### 2.6.2 动态感应器（Motion Sensor）」一节的设备规格。
"""

from typing import Any, Final


def _motion_io() -> dict[str, Any]:
    """移动检测 binary_sensor 配置；每次返回新对象，避免共享。"""
    return {
        "description": "motion",
        "data_type": "motion_status",
        "processor_type": "motion_sensor",
        "device_class": "motion",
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


def _motion_battery_platforms() -> dict[str, Any]:
    """SL_SC_MHW 与 SL_SC_BM 共用的 M 移动检测与 V 电量。"""
    return {
        "binary_sensor": {"io_configs": {"M": _motion_io()}},
        "sensor": {"io_configs": {"V": _battery_io()}},
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_MHW": {
        "name": "动态感应器",
        "category": "sensor",
        "platforms": _motion_battery_platforms(),
    },
    "SL_SC_BM": {
        "name": "多功能(CUBE)动态感应器",
        "category": "sensor",
        "platforms": _motion_battery_platforms(),
    },
    "SL_SC_CM": {
        "name": "动态感应器（7号电池版）",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": _motion_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    # PDF p.37 要求 USB 供电在工作时忽略 P3，没写判定办法；p.42 对
                    # 同名口写明 val 大于 0 表示供电在工作，P4>0 沿用该写法。
                    # 纯电池供电时 P4 的上报值待真机确认
                    "P3": {**_battery_io(), "unknown_when_powered": "P4"},
                    # PDF p.37：val 是原始电压值，倍数没有给出，不标单位；
                    # 大于 430 为已充满
                    "P4": {
                        "description": "electric",
                        "data_type": "voltage",
                        "processor_type": "direct_value",
                        "state_class": "measurement",
                        "attribute_generator": "val_above_attributes",
                        "attribute_config": {
                            "attribute": "fully_charged",
                            "threshold": 430,
                        },
                    },
                },
            },
        },
    },
    "SL_BP_MZ": {
        "name": "动态感应器PRO",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": _motion_io(),
                },
            },
            "sensor": {
                "io_configs": {
                    "P2": {
                        "description": "illuminance",
                        "data_type": "illuminance",
                        "processor_type": "v_field",
                        "device_class": "illuminance",
                        "unit_of_measurement": "lx",
                        "state_class": "measurement",
                    },
                    "P3": _battery_io(),
                },
            },
        },
    },
}
