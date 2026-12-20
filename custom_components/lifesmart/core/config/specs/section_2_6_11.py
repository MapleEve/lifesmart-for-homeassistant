"""2.6.11 人体存在感应器（Radar Motion Sensor）

仓库规格 md「#### 2.6.11 人体存在感应器（Radar Motion Sensor）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_SET_SENSITIVITY

DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_P_RM": {
        "name": "人体存在感应器",
        "category": "sensor",
        "platforms": {
            "binary_sensor": {
                "io_configs": {
                    "P1": {
                        "description": "motion_detection",
                        "data_type": "motion_status",
                        "processor_type": "motion_sensor",
                        "device_class": "motion",
                    },
                },
            },
            "number": {
                "io_configs": {
                    "P2": {
                        "description": "motion_parameter_config",
                        "data_type": "config_bitmask",
                        "processor_type": "direct_value",
                        "min_value": 0,
                        "max_value": 67108863,
                        "step": 1,
                        "mode": "box",
                        "commands": {"set_config": {"type": CMD_TYPE_SET_SENSITIVITY}},
                    },
                },
            },
        },
    },
}
