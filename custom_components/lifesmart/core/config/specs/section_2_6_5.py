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
            "sensor": {
                "io_configs": {
                    "P1": {
                        "description": "formaldehyde_concentration",
                        "data_type": "formaldehyde_concentration",
                        "processor_type": "v_field",
                        "device_class": "volatile_organic_compounds",
                        "unit_of_measurement": "μg/m³",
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
