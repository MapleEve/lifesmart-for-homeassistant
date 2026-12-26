"""智能门锁系列设备规格（PDF v2.32 §2.8、附录 §3.1）。

包含 2 个规格小节共 11 个型号：
- §2.8.1 智能门锁（Smart Door Lock）（5 个正表型号 + 附录 §3.1 4 个型号，共 9 个）
- §2.8.2 C100/C200 门锁（Smart Door Lock C100/C200）（2 个型号）

附录 3.1 的门锁 SL_LK_SWIFTE、OD_JIUWANLI_LOCK1、SL_P_BDLK、V_DUNJIA_P（PDF v2.32
第 82 页）无独立 IO 表，按 PM 2026-12-21 裁定沿用 §2.8.1 门锁规格，排在
``DOOR_LOCK_2_8_1_DEVTYPES`` 末尾。
"""

from typing import Any, Final

# PDF v2.32 §2.8.1（5 款）+ 附录 §3.1（4 款，排在末尾）
DOOR_LOCK_2_8_1_DEVTYPES: Final[tuple[str, ...]] = (
    "SL_LK_LS",
    "SL_LK_GTM",
    "SL_LK_AG",
    "SL_LK_SG",
    "SL_LK_YL",
    "SL_LK_SWIFTE",
    "OD_JIUWANLI_LOCK1",
    "SL_P_BDLK",
    "V_DUNJIA_P",
)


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
                        "device_class": "problem",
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
                        "extraction_logic": "dual_unlock_detection",
                        "extraction_params": {},
                        "friendly_name": "双开模式",
                    },
                },
            },
        },
    }


def build_lock_binary_ios() -> dict[str, dict[str, Any]]:
    """门锁二元实体 EVTLO、ALM（PDF 第 50-52 页）；每次调用返回全新的 dict。

    EVTLO 由 lock_event 判定：type 最低位为 1 且开锁信息有效为 on；实机 SL_LK_YL
    的复位包 {"type": 1, "val": 0} 为 off。ALM 的 val 大于 0 为 on，实机无告警时
    上报 type=0x1E，照常按 val 判定。各告警位与开锁方式、用户编号以状态属性给出。
    """
    return {
        "EVTLO": {
            "description": "real_time_unlock",
            "data_type": "door_lock",
            "processor_type": "lock_event",
            "attribute_generator": "door_lock_attributes",
            "device_class": "lock",
        },
        "ALM": {
            "description": "alarm",
            "data_type": "alarm_status",
            "processor_type": "security_alarm",
            "attribute_generator": "door_lock_alarm_attributes",
            "device_class": "problem",
        },
    }


def _base_lock_sensor_ios() -> dict[str, dict[str, Any]]:
    """门锁 sensor 公共 IO（BAT、ALM、EVTLO、HISLK）；每次调用返回全新的 dict。"""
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
            "processor_type": "bitmask_alarm_value",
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
    }


def _lock_2_8_1_platforms() -> dict[str, dict[str, Any]]:
    """§2.8.1 门锁的 platforms；每次调用返回全新的 dict。"""
    sensors = _base_lock_sensor_ios()
    sensors["EVTOP"] = {
        "description": "operation_record",
        "data_type": "operation_record",
        "processor_type": "direct_value",
        "attribute_generator": "door_lock_record_attributes",
    }
    return {
        "binary_sensor": {"io_configs": build_lock_binary_ios()},
        "sensor": {"io_configs": sensors},
    }


def _lock_2_8_1(name: str) -> dict[str, Any]:
    """构造 §2.8.1 智能门锁设备规格；每次调用返回全新的 dict。"""
    return {
        "name": name,
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": _lock_2_8_1_platforms(),
    }


def _c_series_platforms() -> dict[str, dict[str, Any]]:
    """§2.8.2 C100/C200 的 platforms；每次调用返回全新的 dict。"""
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
            "io_configs": _base_lock_sensor_ios(),
        },
    }


DEVICES: Final[dict[str, dict[str, Any]]] = {
    # ================= PDF v2.32 §2.8.1 智能门锁（Smart Door Lock） =================
    # PDF v2.32 §2.8.1 智能门锁
    "SL_LK_LS": _lock_2_8_1("智能门锁"),
    # PDF v2.32 §2.8.1 智能门锁 耶鲁门锁
    "SL_LK_GTM": _lock_2_8_1("智能门锁 耶鲁门锁"),
    # PDF v2.32 §2.8.1 智能门锁 西勒奇锁模块
    "SL_LK_AG": _lock_2_8_1("智能门锁 西勒奇锁模块"),
    # PDF v2.32 §2.8.1 思哥智能门锁
    "SL_LK_SG": _lock_2_8_1("思哥智能门锁"),
    # PDF v2.32 §2.8.1 Yale/Gateman门锁模块
    "SL_LK_YL": _lock_2_8_1("Yale/Gateman门锁模块"),
    # PDF v2.32 §2.8.1 / 附录 §3.1（p.82）SWIFTE门锁模块
    "SL_LK_SWIFTE": _lock_2_8_1("SWIFTE门锁模块"),
    # PDF v2.32 §2.8.1 / 附录 §3.1（p.82）九万里门锁
    "OD_JIUWANLI_LOCK1": _lock_2_8_1("九万里门锁"),
    # PDF v2.32 §2.8.1 / 附录 §3.1（p.82）必达门锁模块
    "SL_P_BDLK": _lock_2_8_1("必达门锁模块"),
    # PDF v2.32 §2.8.1 / 附录 §3.1（p.82）X100人脸识别可视门锁
    "V_DUNJIA_P": _lock_2_8_1("X100人脸识别可视门锁"),
    # ================= PDF v2.32 §2.8.2 C100/C200门锁 =================
    # PDF v2.32 §2.8.2 智能门锁C100
    "SL_LK_TY": {
        "name": "智能门锁C100",
        "category": "lock",
        "lock_features": build_lock_features(),
        "platforms": _c_series_platforms(),
    },
    # PDF v2.32 §2.8.2 智能门锁C200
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
