"""2.6.7 环境感应器(TVOC+CO2)（TVOC+CO2 Sensor）

仓库规格 md「#### 2.6.7 环境感应器(TVOC+CO2)（TVOC+CO2 Sensor）」一节的设备规格。
"""

from typing import Any, Final

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_CQ": {
        "name": "环境感应器(CO2+TVOC)",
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
                        "description": "tvoc_concentration",
                        "data_type": "tvoc_concentration",
                        "processor_type": "val_div_1000",
                        "device_class": "volatile_organic_compounds",
                        "unit_of_measurement": "mg/m³",
                        "state_class": "measurement",
                    },
                    # PDF p.40 要求 USB 供电在工作时忽略电量（原文写成 P3，本表电量
                    # 是 P5），没写判定办法；p.42 对同名口写明 val 大于 0 表示供电在
                    # 工作，P6>0 沿用该写法。纯电池供电时 P6 的上报值待真机确认
                    "P5": {
                        "unknown_when_powered": "P6",
                        "description": "energy",
                        "data_type": "battery",
                        "processor_type": "battery_percentage",
                        "device_class": "battery",
                        "unit_of_measurement": "%",
                        "state_class": "measurement",
                    },
                    # PDF p.40：val 是原始电压值，倍数没有给出，不标单位；
                    # 大于 430 为已充满
                    "P6": {
                        "description": "usb_voltage",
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
}
