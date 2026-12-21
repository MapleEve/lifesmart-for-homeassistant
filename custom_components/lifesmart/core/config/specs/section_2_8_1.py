"""2.8.1 智能门锁（Smart Door Lock）

仓库规格 md「#### 2.8.1 智能门锁（Smart Door Lock）」一节的设备规格。

附录 3.1 的门锁 SL_LK_SWIFTE、OD_JIUWANLI_LOCK1、SL_P_BDLK、V_DUNJIA_P（PDF v2.32
第 82 页）无独立 IO 表，按 PM 2026-12-21 裁定沿用本节门锁规格，排在 DEVICES 末尾。
"""

from typing import Any, Final


def build_lock_features() -> dict[str, Any]:
    """门锁 ALM 位掩码与 EVTLO 数据的虚拟实体定义；每次调用返回全新的 dict。"""
    return {
        "virtual_entities": {
            "alm_bitmask": {
                "bit_definitions": {
                    0: {
                        "name": "error_alarm",
                        "description": "error_alarm",
                        "device_class": "problem",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "错误报警",
                    },
                    1: {
                        "name": "hijack_alarm",
                        "description": "hijack_alarm",
                        "device_class": "safety",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "劫持报警",
                    },
                    2: {
                        "name": "tamper_alarm",
                        "description": "tamper_alarm",
                        "device_class": "tamper",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "防撬报警",
                    },
                    3: {
                        "name": "key_alarm",
                        "description": "mechanical_key_alarm",
                        "device_class": "lock",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "机械钥匙报警",
                    },
                    4: {
                        "name": "low_battery",
                        "description": "low_voltage_alarm",
                        "device_class": "battery",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "低电量报警",
                    },
                    5: {
                        "name": "motion_alarm",
                        "description": "motion_alarm",
                        "device_class": "motion",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "异动告警",
                    },
                    6: {
                        "name": "doorbell",
                        "description": "doorbell",
                        "device_class": "sound",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "门铃",
                    },
                    7: {
                        "name": "fire_alarm",
                        "description": "fire_alarm",
                        "device_class": "smoke",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "火警",
                    },
                    8: {
                        "name": "intrusion_alarm",
                        "description": "intrusion_alarm",
                        "device_class": "safety",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "入侵告警",
                    },
                    11: {
                        "name": "factory_reset",
                        "description": "factory_reset_alarm",
                        "device_class": "problem",
                        "platform": "binary_sensor",
                        "extraction_logic": "bit_extract",
                        "friendly_name": "恢复出厂告警",
                    },
                },
            },
            "evtlo_data": {
                "data_definitions": {
                    "lock_status": {
                        "name": "门锁状态",
                        "description": "door_lock_switch_status",
                        "platform": "lock",
                        "extraction_logic": "type_bit_0",
                        "extraction_params": {},
                        "friendly_name": "门锁",
                    },
                    "user_id": {
                        "name": "用户编号",
                        "description": "unlock_user_id",
                        "platform": "sensor",
                        "extraction_logic": "bit_range",
                        "extraction_params": {"start_bit": 0, "end_bit": 11},
                        "friendly_name": "用户编号",
                    },
                    "unlock_method": {
                        "name": "开锁方式",
                        "description": "unlock_method",
                        "platform": "sensor",
                        "extraction_logic": "bit_range_mapped",
                        "extraction_params": {
                            "start_bit": 12,
                            "end_bit": 15,
                            "mapping": {
                                0: "未定义",
                                1: "密码",
                                2: "指纹",
                                3: "NFC",
                                4: "机械钥匙",
                                5: "远程开锁",
                                6: "一键开启(12V开锁信号开锁)",
                                7: "APP开启",
                                8: "蓝牙开锁",
                                9: "手动开锁",
                                15: "出错",
                            },
                        },
                        "friendly_name": "开锁方式",
                    },
                    "dual_unlock": {
                        "name": "双开模式",
                        "description": "double_open_mode",
                        "platform": "binary_sensor",
                        "device_class": "lock",
                        "extraction_logic": "dual_unlock_detection",
                        "extraction_params": {},
                        "friendly_name": "双开模式",
                    },
                },
            },
        },
    }


def _lock_sensor_ios() -> dict[str, dict[str, Any]]:
    """门锁 sensor 平台的 IO 配置；每次调用返回全新的 dict。"""
    return {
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
        },
        "EVTOP": {
            "description": "operation_record",
            "data_type": "operation_record",
            "processor_type": "direct_value",
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    "SL_LK_LS": {
        "name": "思锁智能门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {
            "lock": {
                "io_configs": {
                    "EVTLO": {
                        "description": "door_lock_status",
                        "data_type": "door_lock",
                        "processor_type": "type_bit_0_switch",
                    },
                },
            },
            "binary_sensor": {
                "io_configs": {
                    "ALM": {
                        "description": "status",
                        "data_type": "alarm_status",
                        "processor_type": "security_alarm",
                        "attribute_generator": "raw_value_attributes",
                        "attribute_config": {"raw_fields": ["val"]},
                        "device_class": "problem",
                    },
                },
            },
            "sensor": {"io_configs": _lock_sensor_ios()},
        },
    },
    "SL_LK_GTM": {
        "name": "盖特曼智能门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "SL_LK_AG": {
        "name": "Aqara智能门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "SL_LK_SG": {
        "name": "思哥智能门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "SL_LK_YL": {
        "name": "Yale智能门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "SL_LK_SWIFTE": {
        "name": "SWIFTE门锁模块",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "OD_JIUWANLI_LOCK1": {
        "name": "九万里门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "SL_P_BDLK": {
        "name": "必达门锁模块",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
    "V_DUNJIA_P": {
        "name": "X100人脸识别可视门锁",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": {"sensor": {"io_configs": _lock_sensor_ios()}},
    },
}
