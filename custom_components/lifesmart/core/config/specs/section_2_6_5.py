"""2.6.5 气体感应器(甲醛)（CH2O Sensor）

仓库规格 md「#### 2.6.5 气体感应器(甲醛)（CH2O Sensor）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_SENSITIVITY_CH2O,
)

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_SC_CH": {
        "name": "气体感应器(甲醛)",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    # PDF p.38：P1 的 type%2==1 为甲醛超过告警门限
                    "P1": {
                        "description": "formaldehyde_alarm",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "device_class": "problem",
                    },
                },
            },
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "formaldehyde_concentration",
                        "data_type": "formaldehyde_concentration",
                        "processor_type": "val_div_1000",
                        "device_class": "volatile_organic_compounds",
                        # 规格书第 38 页写除以 1000 后单位是 ug/m3，但同一栏的安全
                        # 区间 [0,0.086]mg/m3 即 [0,86]ug/m3，除以 1000 后只能是 mg/m³
                        "unit_of_measurement": "mg/m³",
                        "state_class": "measurement",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "formaldehyde_threshold",
                        "data_type": "generic_value",
                        "processor_type": "direct_value",
                        "min_value": 80,
                        "max_value": 5000,
                        "step": 1,
                        "mode": "box",
                        "unit_of_measurement": "μg/m³",
                        "commands": {
                            "set_sensitivity": {
                                "type": CMD_TYPE_SET_SENSITIVITY_CH2O,
                            },
                        },
                    },
                },
            },
            "switch": {
                "io_configs": {
                    "P3": {
                        "description": "alarm_sound",
                        "data_type": "alarm_status",
                        "processor_type": "type_bit_0_switch",
                        "commands": {
                            "on": {"type": CMD_TYPE_ON, "val": 1},
                            "off": {"type": CMD_TYPE_OFF, "val": 0},
                        },
                    },
                },
            },
        },
    },
}
