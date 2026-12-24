"""2.8.2 C100/C200门锁（Smart Door Lock C100/C200）

仓库规格 md「#### 2.8.2 C100/C200门锁（Smart Door Lock C100/C200）」一节的设备规格。
"""

from typing import Any, Final

from .section_2_8_1 import build_lock_binary_ios, build_lock_features


def _c_series_platforms() -> dict[str, dict[str, Any]]:
    """C100/C200 的 platforms；每次调用返回全新的 dict。"""
    return {
        "binary_sensor": {
            "io_configs": {
                **build_lock_binary_ios(),
                "EVTBELL": {
                    "description": "doorbell_message",
                    "data_type": "doorbell_message",
                    "processor_type": "type_bit_0_switch",
                    "device_class": "sound",
                },
            },
        },
        "sensor": {
            "io_configs": {
                "BAT": {
                    "description": "energy",
                    "data_type": "battery",
                    "processor_type": "direct_value",
                    "device_class": "battery",
                    "unit_of_measurement": "%",
                    "state_class": "measurement",
                },
                "ALM": {
                    "description": "alarm",
                    "data_type": "alarm_status",
                    "processor_type": "direct_value",
                },
                "EVTLO": {
                    "description": "real_time_unlock",
                    "data_type": "lock_event",
                    "processor_type": "direct_value",
                },
                "HISLK": {
                    "description": "last_unlock_info",
                    "data_type": "recent_unlock",
                    "processor_type": "direct_value",
                    "attribute_generator": "door_lock_history_attributes",
                },
            },
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_LK_TY": {
        "name": "智能门锁C100",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": _c_series_platforms(),
    },
    # 附录（p.82）另列 SL_LK_DJ_V1（C210）与 SL_LK_DJ_V2（C200），没有各自的规格表，
    # 两个版本共用这一张；没有版本信息时按基础型号解析。
    "SL_LK_DJ": {
        "name": "智能门锁C200",
        "category": "lock",
        "version_required": False,
        "version_modes": {
            "V1": {"name": "智能门锁C210"},
            "V2": {"name": "智能门锁C200"},
        },
        "lock_features": build_lock_features(),
        "platforms": _c_series_platforms(),
    },
}
