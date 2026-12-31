"""§2.8 Smart lock, §2.10 General controller/meter and Appendix 3.1/3.6 factories."""

from typing import Any, Dict

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_SET_CONFIG,
)
from ..helpers import get_hub_id
from ._base import _device


# ============================================================================
# === 2.8 智能门锁（规格基线 B9 命名工厂，每次调用返回全新的 dict） ===
# ============================================================================


def _lock_2_8_1_data(bat: int, alm: int) -> Dict[str, Any]:
    """2.8.1 门锁 5 个 IO 的数据（BAT、ALM、EVTLO、HISLK、EVTOP）。"""
    return {
        "BAT": {"val": bat},
        "ALM": {"val": alm},
        "EVTLO": {"type": 0, "val": 4121},
        "HISLK": {"type": 1, "val": 4101},
        "EVTOP": {"type": 0x4E, "val": 0x01000203},
    }


def create_lock_sl_lk_ls() -> Dict[str, Any]:
    """创建 SL_LK_LS 智能门锁（规格基线 2.8.1，电量 88，无告警，EVTLO 为已上锁）。"""
    return _device(
        "lock_sl_lk_ls", "SL_LK_LS", "Smart Lock LS", _lock_2_8_1_data(88, 0)
    )


def create_lock_sl_lk_gtm() -> Dict[str, Any]:
    """创建 SL_LK_GTM 智能门锁（规格基线 2.8.1，电量 82，告警值 2）。"""
    return _device(
        "lock_sl_lk_gtm", "SL_LK_GTM", "Smart Lock GTM", _lock_2_8_1_data(82, 2)
    )


def create_lock_sl_lk_ag() -> Dict[str, Any]:
    """创建 SL_LK_AG 智能门锁（规格基线 2.8.1，电量 76，无告警）。"""
    return _device(
        "lock_sl_lk_ag", "SL_LK_AG", "Smart Lock AG", _lock_2_8_1_data(76, 0)
    )


def create_lock_sl_lk_sg() -> Dict[str, Any]:
    """创建 SL_LK_SG 智能门锁（规格基线 2.8.1，电量 90，无告警）。"""
    return _device(
        "lock_sl_lk_sg", "SL_LK_SG", "Smart Lock SG", _lock_2_8_1_data(90, 0)
    )


def create_lock_sl_lk_yl() -> Dict[str, Any]:
    """创建 SL_LK_YL 智能门锁（规格基线 2.8.1，电量 64，无告警）。"""
    return _device(
        "lock_sl_lk_yl", "SL_LK_YL", "Smart Lock YL", _lock_2_8_1_data(64, 0)
    )


def create_lock_sl_lk_ty() -> Dict[str, Any]:
    """创建 SL_LK_TY 智能门锁 C100（规格基线 2.8.2，EVTLO 为已解锁，无门铃消息）。"""
    return _device(
        "lock_sl_lk_ty",
        "SL_LK_TY",
        "Smart Lock C100",
        {
            "BAT": {"val": 92},
            "ALM": {"val": 0},
            "EVTLO": {"type": 1, "val": 8234},
            "EVTBELL": {"type": 0, "val": 0},
            "HISLK": {"type": 0, "val": 4101},
        },
    )


def create_lock_sl_lk_dj() -> Dict[str, Any]:
    """创建 SL_LK_DJ 智能门锁 C200（规格基线 2.8.2，EVTLO 为已上锁，有门铃消息）。"""
    return _device(
        "lock_sl_lk_dj",
        "SL_LK_DJ",
        "Smart Lock C200",
        {
            "BAT": {"val": 85},
            "ALM": {"val": 0},
            "EVTLO": {"type": 0, "val": 4121},
            "EVTBELL": {"type": 1, "val": 0},
            "HISLK": {"type": 1, "val": 4101},
        },
    )


# 10. SL_LK_LS - 智能门锁 (Lock平台，安全设备)
def create_smart_lock() -> Dict[str, Any]:
    """
    创建智能门锁设备 (SL_LK_LS)。
    基于官方文档2.8.1的SL_LK_LS真实规格。
    """
    return {
        "agt": get_hub_id(6),
        "me": "SL_LK_LS",
        "devtype": "SL_LK_LS",
        "name": "Main Lock",
        "data": {
            "EVTLO": {"val": 4121, "type": 1},  # 实时开锁信息
            "ALM": {"val": 2},  # 告警信息
            "BAT": {"val": 88},  # 电池电量
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# ============================================================================
# === 2.10–2.12 控制器、电量计量、车库门与报警器（规格基线 B11 命名工厂） ===
# ============================================================================


def create_general_controller_sl_p_free() -> Dict[str, Any]:
    """创建 SL_P 通用控制器（规格基线 2.10.1，自由模式，P2、P4 打开，P6 触发）。"""
    return _device(
        "controller_sl_p_free",
        "SL_P",
        "General Controller",
        {
            "P1": {"type": CMD_TYPE_SET_CONFIG, "val": 0},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 1},
            "P5": {"type": CMD_TYPE_OFF, "val": 0},
            "P6": {"type": CMD_TYPE_ON, "val": 1},
            "P7": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_general_controller_sl_p_cover() -> Dict[str, Any]:
    """创建 SL_P 通用控制器（规格基线 2.10.1，二线窗帘模式，窗帘 IO 全部停止）。"""
    return _device(
        "controller_sl_p_cover",
        "SL_P",
        "General Controller",
        {
            "P1": {"type": CMD_TYPE_SET_CONFIG, "val": 2 << 24},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_general_controller_sl_p_switch() -> Dict[str, Any]:
    """创建 SL_P 通用控制器（规格基线 2.10.1，三路开关模式，第 1、3 路打开）。"""
    return _device(
        "controller_sl_p_switch",
        "SL_P",
        "General Controller",
        {
            "P1": {"type": CMD_TYPE_SET_CONFIG, "val": 8 << 24},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 1},
        },
    )


def create_general_controller_sl_jema_free() -> Dict[str, Any]:
    """创建 SL_JEMA 通用控制器(HA)（规格基线 2.10.2，自由模式，P2、P4、P8、P10 打开）。"""
    return _device(
        "controller_sl_jema_free",
        "SL_JEMA",
        "HA Interface Adapter",
        {
            "P1": {"type": CMD_TYPE_SET_CONFIG, "val": 1 << 31},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 1},
            "P5": {"type": CMD_TYPE_OFF, "val": 0},
            "P6": {"type": CMD_TYPE_ON, "val": 1},
            "P7": {"type": CMD_TYPE_OFF, "val": 0},
            "P8": {"type": CMD_TYPE_ON, "val": 1},
            "P9": {"type": CMD_TYPE_OFF, "val": 0},
            "P10": {"type": CMD_TYPE_ON, "val": 1},
        },
    )


def create_general_controller_sl_jema_cover() -> Dict[str, Any]:
    """创建 SL_JEMA 通用控制器(HA)（规格基线 2.10.2，二线窗帘模式）。"""
    return _device(
        "controller_sl_jema_cover",
        "SL_JEMA",
        "HA Interface Adapter",
        {
            "P1": {"type": CMD_TYPE_SET_CONFIG, "val": (1 << 31) | (2 << 24)},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_OFF, "val": 0},
            "P8": {"type": CMD_TYPE_ON, "val": 1},
            "P9": {"type": CMD_TYPE_OFF, "val": 0},
            "P10": {"type": CMD_TYPE_ON, "val": 1},
        },
    )


def create_general_controller_sl_jema_switch() -> Dict[str, Any]:
    """创建 SL_JEMA 通用控制器(HA)（规格基线 2.10.2，三路开关模式）。"""
    return _device(
        "controller_sl_jema_switch",
        "SL_JEMA",
        "HA Interface Adapter",
        {
            "P1": {"type": CMD_TYPE_SET_CONFIG, "val": (1 << 31) | (8 << 24)},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 1},
            "P8": {"type": CMD_TYPE_ON, "val": 1},
            "P9": {"type": CMD_TYPE_OFF, "val": 0},
            "P10": {"type": CMD_TYPE_ON, "val": 1},
        },
    )


def create_meter_v_dlt645_p() -> Dict[str, Any]:
    """创建 V_DLT645_P DLT电量计量器（规格基线 2.10.3，累计电量与功率）。"""
    return _device(
        "meter_v_dlt645_p",
        "V_DLT645_P",
        "DLT Meter",
        {
            # PDF p65 与附录 3.4 的 IEEE754 例值：1024913643 对应 0.03685085
            "EE": {"val": 1024913643, "v": 0.03685085},
            "EP": {"val": 1120403456, "v": 100.0},
        },
    )


def create_controller_v_485_p() -> Dict[str, Any]:
    """创建 V_485_P 485控制器（规格基线 2.10.4，开关、浮点与实际值 IO 各一份）。"""
    return _device(
        "controller_v_485_p",
        "V_485_P",
        "485 Controller",
        {
            "O": {"type": CMD_TYPE_ON, "val": 1},
            "L1": {"type": CMD_TYPE_OFF, "val": 0},
            "P1": {"val": 1095237632, "v": 12.5},
            "EE": {"val": 1024913643, "v": 0.03685085},
            "EE1": {"val": 1103626240, "v": 25.0},
            "EP": {"val": 1120403456, "v": 100.0},
            "EP1": {"val": 1117782016, "v": 80.0},
            "EPF": {"v": 0.95},
            "EPF1": {"v": 0.92},
            "EF": {"v": 50.0},
            "EF1": {"v": 50.1},
            "EI": {"v": 2.5},
            "EI1": {"v": 1.8},
            "EV": {"v": 220.5},
            "EV1": {"v": 221.0},
            "T": {"v": 24.5},
            "H": {"v": 55.0},
            "PM": {"v": 35},
            "PMx": {"v": 48},
            "COPPM": {"v": 2},
            "CO2PPM": {"v": 650},
            "CH2OPPM": {"v": 0.04},
            "O2VOL": {"v": 20.9},
            "NH3PPM": {"v": 1.2},
            "H2SPPM": {"v": 0.5},
            "TVOC": {"v": 0.15},
            "PHM": {"v": 42.5},
            "SMOKE": {"v": 0},
        },
    )


# ============================================================================
# === 附录 3.1 门锁与 3.6 第三方温控（规格基线 C3 命名工厂，不登记进 GEN2） ===
# ============================================================================


def _appendix_lock(
    me: str, devtype: str, name: str, bat: int, alm: int
) -> Dict[str, Any]:
    """附录门锁沿用 2.8.1 的 5 个 IO，EVTOP 取 32 位 type（0x7E）。"""
    data = _lock_2_8_1_data(bat, alm)
    data["EVTOP"] = {"type": 0x7E, "val": 0x01000203}
    return _device(me, devtype, name, data)


def create_lock_sl_lk_swifte() -> Dict[str, Any]:
    """创建 SL_LK_SWIFTE SWIFTE 门锁模块（附录 3.1，电量 84，无告警）。"""
    return _appendix_lock(
        "lock_sl_lk_swifte", "SL_LK_SWIFTE", "SWIFTE Lock Module", 84, 0
    )


def create_lock_od_jiuwanli() -> Dict[str, Any]:
    """创建 OD_JIUWANLI_LOCK1 九万里门锁（附录 3.1，电量 78，告警值 4）。"""
    return _appendix_lock(
        "lock_od_jiuwanli_lock1", "OD_JIUWANLI_LOCK1", "Jiuwanli Lock", 78, 4
    )


def create_lock_sl_p_bdlk() -> Dict[str, Any]:
    """创建 SL_P_BDLK 必达门锁模块（附录 3.1，电量 91，无告警）。"""
    return _appendix_lock("lock_sl_p_bdlk", "SL_P_BDLK", "Bida Lock Module", 91, 0)


def create_lock_v_dunjia_p() -> Dict[str, Any]:
    """创建 V_DUNJIA_P X100 人脸识别可视门锁（附录 3.1，电量 72，无告警）。"""
    return _appendix_lock("lock_v_dunjia_p", "V_DUNJIA_P", "X100 Face Lock", 72, 0)


def create_thermostat_v_szjsxr_p() -> Dict[str, Any]:
    """创建 V_SZJSXR_P SZJSXR 新风（附录 3.6，ver 0.0.0.4，制冷、中档风）。"""
    device = _device(
        "thermostat_v_szjsxr_p",
        "V_SZJSXR_P",
        "SZJSXR Fresh Air",
        {
            "O": {"type": CMD_TYPE_ON, "val": 1},
            "MODE": {"type": CMD_TYPE_SET_CONFIG, "val": 3},
            "F": {"type": CMD_TYPE_SET_CONFIG, "val": 45},
            "tT": {"v": 24.0, "val": 240, "type": 0x88},
            "T": {"v": 26.5, "val": 265, "type": 0x08},
        },
    )
    device["ver"] = "0.0.0.4"
    return device


def create_thermostat_v_t8600_p() -> Dict[str, Any]:
    """创建 V_T8600_P YORK 温控器 T8600（附录 3.6，ver 0.0.0.5，制热、低档风）。"""
    device = _device(
        "thermostat_v_t8600_p",
        "V_T8600_P",
        "YORK Thermostat T8600",
        {
            "O": {"type": CMD_TYPE_ON, "val": 1},
            "MODE": {"type": CMD_TYPE_SET_CONFIG, "val": 4},
            "F": {"type": CMD_TYPE_SET_CONFIG, "val": 15},
            "tT": {"v": 22.0, "val": 220, "type": 0x88},
            "T": {"v": 19.5, "val": 195, "type": 0x08},
        },
    )
    device["ver"] = "0.0.0.5"
    return device
