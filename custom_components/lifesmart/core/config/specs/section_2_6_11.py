"""2.6.11 人体存在感应器（Radar Motion Sensor）

仓库规格 md「#### 2.6.11 人体存在感应器（Radar Motion Sensor）」一节的设备规格。
"""

from typing import Any, Final

from .command_types import CMD_TYPE_SET_SENSITIVITY
from .setting_fields import number_field

_SET: Final = {"type": CMD_TYPE_SET_SENSITIVITY}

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
            # PDF p.42：bit0-7 锁定时间（*4 秒），bit8 起灵敏度（越小越灵敏）。
            # 灵敏度写作 bit8-25 而范围是 1-255，只写 8 位，其余位保留
            "number": {
                "io_configs": {
                    "P2_lock_time": number_field(
                        "P2",
                        "motion_lock_time",
                        _SET,
                        shift=0,
                        mask=0xFF,
                        scale=4,
                        min_value=4,
                        max_value=1020,
                        step=4,
                        unit="s",
                    ),
                    "P2_sensitivity": number_field(
                        "P2",
                        "motion_sensitivity",
                        _SET,
                        shift=8,
                        mask=0xFF,
                        min_value=1,
                        max_value=255,
                    ),
                },
            },
        },
    },
}
