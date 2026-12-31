"""§2.6 Sensor, §2.7 Air purifier, §2.9 Thermostat, §2.12 Alarm and §2.14 Panel factories."""

from typing import Any, Dict

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)
from ..helpers import get_hub_id
from ._base import _device


# 6. SL_SC_THL - 环境传感器 (Sensor平台，多传感器)
def create_environment_sensor() -> Dict[str, Any]:
    """
    创建环境传感器设备 (SL_SC_THL)。
    基于官方文档2.6.3的SL_SC_THL真实规格。
    """
    return {
        "agt": get_hub_id(5),
        "me": "SL_SC_THL",
        "devtype": "SL_SC_THL",
        "name": "Living Room Env",
        "data": {
            "T": {"v": 23.5, "val": 235},  # 温度 23.5°C (原始值*10)
            "H": {"v": 65.2, "val": 652},  # 湿度 65.2% (原始值*10)
            "Z": {"v": 800, "val": 800},  # 光照 800 lux
            "V": {"val": 85},  # 电池电量 85%
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 7. SL_SC_G - 门窗传感器 (Binary Sensor平台，状态检测)
def create_door_sensor() -> Dict[str, Any]:
    """
    创建门窗传感器设备 (SL_SC_G)。
    基于官方文档2.6.1的SL_SC_G真实规格。
    """
    return {
        "agt": get_hub_id(6),
        "me": "SL_SC_G",
        "devtype": "SL_SC_G",
        "name": "Door Sensor",
        "data": {
            "G": {"val": 0, "type": 0},  # 关闭状态 (0:打开, 1:关闭)
            "V": {"val": 92},  # 电池电量
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 9. SL_NATURE - 温控面板 (Climate平台，温度控制)
def create_thermostat_panel() -> Dict[str, Any]:
    """
    创建SL_NATURE超能面板温控设备。
    基于官方文档2.14.1的SL_NATURE真实规格。
    """
    return {
        "agt": get_hub_id(8),
        "me": "climate_nature_thermo",
        "devtype": "SL_NATURE",
        "name": "Nature Panel Thermo",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 1},  # 开关: 开启
            "P4": {"v": 22.5, "val": 225},  # T当前温度 (原始值*10)
            "P5": {"val": 3},  # 设备种类: 3=温控面板
            "P6": {"val": (1 << 6)},  # CFG配置: 1=风机盘管(单阀)模式
            "P7": {"val": 3},  # MODE模式: 3=制冷
            "P8": {"v": 24.0, "val": 240},  # tT目标温度 (原始值*10)
            "P9": {"val": 45},  # tF目标风速: 45=中档
            "P10": {"val": 15},  # F当前风速: 15=低风速
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_sensor_sc_g() -> Dict[str, Any]:
    """创建 SL_SC_G 门禁感应器（规格基线 2.6.1，G 为开关状态，V 为电量）。"""
    return _device(
        "sensor_sc_g",
        "SL_SC_G",
        "Guard Sensor",
        {
            "G": {"val": 0},
            "V": {"type": 0, "val": 3000, "v": 90},
        },
    )


def create_sensor_sc_bg() -> Dict[str, Any]:
    """创建 SL_SC_BG CUBE 门禁感应器（规格基线 2.6.1，G 取关闭、B/AXS 取无动作）。"""
    return _device(
        "sensor_sc_bg",
        "SL_SC_BG",
        "CUBE Guard Sensor",
        {
            "G": {"val": 1},
            "B": {"val": 0},
            "AXS": {"val": 0},
            "V": {"type": 0, "val": 3000, "v": 88},
        },
    )


def create_sensor_sc_gs() -> Dict[str, Any]:
    """创建 SL_SC_GS 门窗感应器（规格基线 2.6.1，P1 门禁、P2 震动、P3 电量）。"""
    return _device(
        "sensor_sc_gs",
        "SL_SC_GS",
        "Door Window Sensor",
        {
            "P1": {"type": 0, "val": 0},
            "P2": {"type": 0, "val": 0},
            "P3": {"type": 0, "val": 3000, "v": 95},
        },
    )


def create_sensor_sc_mhw() -> Dict[str, Any]:
    """创建 SL_SC_MHW 动态感应器（规格基线 2.6.2，M 为移动检测，V 为电量）。"""
    return _device(
        "sensor_sc_mhw",
        "SL_SC_MHW",
        "Motion Sensor",
        {
            "M": {"val": 0},
            "V": {"type": 0, "val": 3000, "v": 85},
        },
    )


def create_sensor_sc_bm() -> Dict[str, Any]:
    """创建 SL_SC_BM CUBE 动态感应器（规格基线 2.6.2，M 取有移动）。"""
    return _device(
        "sensor_sc_bm",
        "SL_SC_BM",
        "CUBE Motion Sensor",
        {
            "M": {"val": 1},
            "V": {"type": 0, "val": 3000, "v": 80},
        },
    )


def create_sensor_sc_cm() -> Dict[str, Any]:
    """创建 SL_SC_CM 动态感应器 7 号电池版（规格基线 2.6.2，P4 为 USB 供电电压）。"""
    return _device(
        "sensor_sc_cm",
        "SL_SC_CM",
        "Motion Sensor AAA",
        {
            "P1": {"val": 0},
            "P3": {"type": 0, "val": 3000, "v": 75},
            "P4": {"val": 420},
        },
    )


def create_sensor_bp_mz() -> Dict[str, Any]:
    """创建 SL_BP_MZ 动态感应器 PRO（规格基线 2.6.2，P2 为环境光照，单位 lux）。"""
    return _device(
        "sensor_bp_mz",
        "SL_BP_MZ",
        "Motion Sensor PRO",
        {
            "P1": {"val": 1},
            "P2": {"type": 0, "val": 320, "v": 320},
            "P3": {"type": 0, "val": 3000, "v": 92},
        },
    )


def _env_sensor_data() -> Dict[str, Any]:
    """SL_SC_THL 与 SL_SC_BE 共用的环境数据；每次返回新对象，避免共享。"""
    return {
        "T": {"val": 235, "v": 23.5},
        "H": {"val": 652, "v": 65.2},
        "Z": {"type": 0, "val": 500, "v": 500},
        "V": {"type": 0, "val": 3000, "v": 86},
    }


def create_sensor_sc_thl() -> Dict[str, Any]:
    """创建 SL_SC_THL 环境感应器（规格基线 2.6.3，温度 23.5、湿度 65.2）。"""
    return _device("sensor_sc_thl", "SL_SC_THL", "Env Sensor", _env_sensor_data())


def create_sensor_sc_be() -> Dict[str, Any]:
    """创建 SL_SC_BE CUBE 环境感应器（规格基线 2.6.3，数据结构同 SL_SC_THL）。"""
    return _device("sensor_sc_be", "SL_SC_BE", "CUBE Env Sensor", _env_sensor_data())


def create_sensor_sc_wa() -> Dict[str, Any]:
    """创建 SL_SC_WA 水浸感应器（规格基线 2.6.4，WA 为导电率，0 表示未检测到水）。"""
    return _device(
        "sensor_sc_wa",
        "SL_SC_WA",
        "Water Sensor",
        {
            "WA": {"val": 0},
            "V": {"type": 0, "val": 3000, "v": 78},
        },
    )


def create_sensor_sc_ch() -> Dict[str, Any]:
    """创建 SL_SC_CH 甲醛感应器（规格基线 2.6.5，P2 取中灵敏门限 100，P3 无警报音）。"""
    return _device(
        "sensor_sc_ch",
        "SL_SC_CH",
        "CH2O Sensor",
        {
            "P1": {"type": 0, "val": 42000, "v": 42.0},
            "P2": {"val": 100},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_sensor_sc_cp() -> Dict[str, Any]:
    """创建 SL_SC_CP 燃气感应器（规格基线 2.6.6，P2 取中灵敏门限 120，P3 无警报音）。"""
    return _device(
        "sensor_sc_cp",
        "SL_SC_CP",
        "Gas Sensor",
        {
            "P1": {"type": 0, "val": 30},
            "P2": {"val": 120},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_sensor_sc_cq() -> Dict[str, Any]:
    """创建 SL_SC_CQ 环境感应器（规格基线 2.6.7，P1-P5 带实际值 v，P6 为 USB 电压）。"""
    return _device(
        "sensor_sc_cq",
        "SL_SC_CQ",
        "TVOC CO2 Sensor",
        {
            "P1": {"val": 235, "v": 23.5},
            "P2": {"val": 605, "v": 60.5},
            "P3": {"type": 0, "val": 620, "v": 620},
            "P4": {"type": 0, "val": 280, "v": 0.28},
            "P5": {"type": 0, "val": 3000, "v": 85},
            "P6": {"val": 420},
        },
    )


def create_sensor_eliq_em() -> Dict[str, Any]:
    """创建 ELIQ_EM 电量计量器（规格基线 2.6.8，EPA 为平均功率）。"""
    return _device(
        "sensor_eliq_em",
        "ELIQ_EM",
        "ELIQ Meter",
        {"EPA": {"val": 350}},
    )


def create_sensor_p_a() -> Dict[str, Any]:
    """创建 SL_P_A 烟雾感应器（规格基线 2.6.9，P1 无烟雾告警，P2 带电量 v）。"""
    return _device(
        "sensor_p_a",
        "SL_P_A",
        "Smoke Sensor",
        {
            "P1": {"val": 0},
            "P2": {"type": 0, "val": 300, "v": 90},
        },
    )


def create_sensor_sc_ca() -> Dict[str, Any]:
    """创建 SL_SC_CA 环境感应器（规格基线 2.6.10，P3 为 CO2，P5 为 USB 电压）。"""
    return _device(
        "sensor_sc_ca",
        "SL_SC_CA",
        "CO2 Sensor",
        {
            "P1": {"val": 220, "v": 22.0},
            "P2": {"val": 500, "v": 50.0},
            "P3": {"type": 0, "val": 800, "v": 800},
            "P4": {"type": 0, "val": 3000, "v": 88},
            "P5": {"val": 500},
        },
    )


def create_sensor_p_rm() -> Dict[str, Any]:
    """创建 SL_P_RM 人体存在感应器（规格基线 2.6.11，P2 取默认配置 4 与 16 的组合）。"""
    return _device(
        "sensor_p_rm",
        "SL_P_RM",
        "Radar Motion Sensor",
        {
            "P1": {"val": 0},
            "P2": {"val": 1040},
        },
    )


def create_sensor_df_gg() -> Dict[str, Any]:
    """创建 SL_DF_GG 云防门窗感应器（规格基线 2.6.12，门窗吸合、无防拆）。"""
    return _device(
        "sensor_df_gg",
        "SL_DF_GG",
        "DEFED Window Door",
        {
            "A": {"type": 0, "val": 0},
            "A2": {"type": 1, "val": 0},
            "TR": {"type": 0, "val": 0},
            "T": {"val": 240, "v": 24.0},
            "V": {"type": 0, "val": 3000, "v": 91},
        },
    )


def create_sensor_df_mm() -> Dict[str, Any]:
    """创建 SL_DF_MM 云防动态感应器（规格基线 2.6.13，无人移动、无防拆）。"""
    return _device(
        "sensor_df_mm",
        "SL_DF_MM",
        "DEFED Motion",
        {
            "M": {"type": 0, "val": 0},
            "TR": {"type": 0, "val": 0},
            "T": {"val": 230, "v": 23.0},
            "V": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_sensor_df_sr() -> Dict[str, Any]:
    """创建 SL_DF_SR 云防室内警铃（规格基线 2.6.14，警铃未播放、无防拆）。"""
    return _device(
        "sensor_df_sr",
        "SL_DF_SR",
        "DEFED Indoor Siren",
        {
            "SR": {"type": 0, "val": 0},
            "TR": {"type": 0, "val": 0},
            "T": {"val": 225, "v": 22.5},
            "V": {"type": 0, "val": 3000, "v": 84},
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_sensor_df_bb() -> Dict[str, Any]:
    """创建 SL_DF_BB 云防遥控器（规格基线 2.6.15，四个按键均松开）。"""
    return _device(
        "sensor_df_bb",
        "SL_DF_BB",
        "DEFED Key Fob",
        {
            "eB1": {"type": 0, "val": 0},
            "eB2": {"type": 0, "val": 0},
            "eB3": {"type": 0, "val": 0},
            "eB4": {"type": 0, "val": 0},
            "V": {"type": 0, "val": 3000, "v": 93},
        },
    )


def create_sensor_sc_cn() -> Dict[str, Any]:
    """创建 SL_SC_CN 噪音感应器（规格基线 2.6.16，P2 取缺省门限 0x140A0646）。"""
    return _device(
        "sensor_sc_cn",
        "SL_SC_CN",
        "Noise Sensor",
        {
            "P1": {"type": 0, "val": 45},
            "P2": {"val": 0x140A0646},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"val": 0},
        },
    )


def create_air_purifier_mfresh() -> Dict[str, Any]:
    """创建 OD_MFRESH_M8088 空气净化器（规格基线 2.7，关机、自动模式）。"""
    return _device(
        "air_purifier_mfresh",
        "OD_MFRESH_M8088",
        "Air Purifier",
        {
            "O": {"type": CMD_TYPE_OFF, "val": 0},
            "RM": {"val": 0},
            "T": {"val": 235, "v": 23.5},
            "H": {"val": 550, "v": 55.0},
            "PM": {"type": 0, "val": 35, "v": 35},
            "FL": {"val": 3200},
            "UV": {"val": 2},
        },
    )


# ============================================================================
# === 2.9 温控器系列（规格基线 B10 命名工厂，每次调用返回全新的 dict） ===
# ============================================================================


def create_thermostat_v_air_p() -> Dict[str, Any]:
    """创建 V_AIR_P 智控器空调面板（规格基线 2.9.1，制冷、中档风、目标 24 度）。"""
    return _device(
        "thermostat_v_air_p",
        "V_AIR_P",
        "Central AIR Board",
        {
            "O": {"type": CMD_TYPE_ON, "val": 1},
            "MODE": {"type": CMD_TYPE_SET_CONFIG, "val": 3},
            "F": {"type": CMD_TYPE_SET_CONFIG, "val": 45},
            "tT": {"type": CMD_TYPE_SET_TEMP_DECIMAL, "val": 240, "v": 24.0},
            "T": {"type": 0x08, "val": 265, "v": 26.5},
        },
    )


def create_thermostat_sl_tr_acipm() -> Dict[str, Any]:
    """创建 SL_TR_ACIPM 新风系统（规格基线 2.9.2，自动模式、2 档风）。"""
    return _device(
        "thermostat_sl_tr_acipm",
        "SL_TR_ACIPM",
        "Fresh Air System",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 1 << 13},
            "P2": {"type": CMD_TYPE_SET_CONFIG, "val": 2},
            "P3": {"type": CMD_TYPE_SET_CONFIG, "val": 100, "v": 10.0},
            "P4": {"type": 0x08, "val": 35, "v": 3.5},
            "P5": {"type": 0, "val": 42, "v": 42},
            "P6": {"type": 0x08, "val": 235, "v": 23.5},
        },
    )


def create_thermostat_sl_cp_dn() -> Dict[str, Any]:
    """创建 SL_CP_DN 地暖温控器（规格基线 2.9.3，自动模式、继电器开）。"""
    return _device(
        "thermostat_sl_cp_dn",
        "SL_CP_DN",
        "Floor Thermostat",
        {
            "P1": {"type": CMD_TYPE_ON, "val": (1 << 31) | 0x05},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_SET_CONFIG, "val": 235, "v": 23.5},
            "P4": {"type": 0x08, "val": 215, "v": 21.5},
            "P5": {"type": 0x08, "val": 245, "v": 24.5},
        },
    )


def create_thermostat_sl_cp_air() -> Dict[str, Any]:
    """创建 SL_CP_AIR 风机盘管（规格基线 2.9.4，制热、低速风、阀门开）。"""
    return _device(
        "thermostat_sl_cp_air",
        "SL_CP_AIR",
        "Fan Coil Unit",
        {
            "P1": {"type": CMD_TYPE_ON, "val": (1 << 15) | (1 << 13) | 0x03},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"val": 1},
            "P4": {"type": CMD_TYPE_SET_CONFIG, "val": 250, "v": 25.0},
            "P5": {"type": 0x08, "val": 225, "v": 22.5},
        },
    )


def create_thermostat_sl_uaccb() -> Dict[str, Any]:
    """创建 SL_UACCB 空调控制面板（规格基线 2.9.5，关机、制冷、目标 24 度）。"""
    return _device(
        "thermostat_sl_uaccb",
        "SL_UACCB",
        "AIR Board",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_SET_CONFIG, "val": 3},
            "P3": {"type": CMD_TYPE_SET_TEMP_DECIMAL, "val": 240, "v": 24.0},
            "P4": {"type": CMD_TYPE_SET_CONFIG, "val": 45},
            "P6": {"type": 0x08, "val": 230, "v": 23.0},
        },
    )


def create_thermostat_sl_cp_vl() -> Dict[str, Any]:
    """创建 SL_CP_VL 温控阀门（规格基线 2.9.6，关机、无告警、剩余电量 85%）。"""
    return _device(
        "thermostat_sl_cp_vl",
        "SL_CP_VL",
        "Thermostat Valve",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_SET_TEMP_DECIMAL, "val": 220, "v": 22.0},
            "P4": {"type": 0x08, "val": 205, "v": 20.5},
            "P5": {"val": 0},
            "P6": {"type": 0x08, "val": 3000, "v": 85},
        },
    )


def create_thermostat_v_fresh_p() -> Dict[str, Any]:
    """创建 V_FRESH_P 艾弗纳 KV11（规格基线 2.9.7，关机、送风 45、排风 15）。"""
    return _device(
        "thermostat_v_fresh_p",
        "V_FRESH_P",
        "EFFNER KV11",
        {
            "O": {"type": CMD_TYPE_OFF, "val": 0},
            "MODE": {"val": 0x05},
            "F1": {"val": 45},
            "F2": {"val": 15},
            "T": {"type": 0x08, "val": 220, "v": 22.0},
        },
    )


def create_thermostat_sl_dn() -> Dict[str, Any]:
    """创建 SL_DN 星玉地暖（规格基线 2.9.8，关机、阀门开、室温 21 度）。"""
    return _device(
        "thermostat_sl_dn",
        "SL_DN",
        "Smart Controller",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_SET_CONFIG, "val": 0x0408},
            "P3": {"type": CMD_TYPE_ON, "val": 1},
            "P4": {"type": 0x08, "val": 210, "v": 21.0},
            "P9": {"type": 0x08, "val": 240, "v": 24.0},
            "P8": {"type": CMD_TYPE_SET_CONFIG, "val": 230, "v": 23.0},
        },
    )


def create_smart_alarm_sl_alm() -> Dict[str, Any]:
    """创建 SL_ALM 智能报警器（规格基线 2.12，未播放、正常模式音量 0x50）。"""
    return _device(
        "smart_alarm_sl_alm",
        "SL_ALM",
        "Smart Alarm",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0x000A5001},
            "P2": {"type": CMD_TYPE_ON, "val": 0x50},
        },
    )


def create_nature_panel_climate_p5_3() -> Dict[str, Any]:
    """创建 SL_NATURE 超级面板PRO(温控)（规格基线 2.14.1，P5 为 3，开机、制冷）。"""
    return _device(
        "nature_panel_2_14_1_p5_3",
        "SL_NATURE",
        "Nature Panel Climate P5 3",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 1},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"v": 24.5, "val": 245},
            "P5": {"val": 3},
            "P6": {"val": 3 << 6},
            "P7": {"val": 3},
            "P8": {"v": 22.0, "val": 220},
            "P9": {"val": 45},
            "P10": {"val": 15},
        },
    )


def create_nature_panel_climate_p5_6() -> Dict[str, Any]:
    """创建 SL_NATURE 超级面板PRO(温控)（规格基线 2.14.1，P5 低字节为 6，关机、制热）。"""
    return _device(
        "nature_panel_2_14_1_p5_6",
        "SL_NATURE",
        "Nature Panel Climate P5 6",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_ON, "val": 1},
            "P4": {"v": 21.0, "val": 210},
            "P5": {"val": 0x0106},
            "P6": {"val": 4 << 6},
            "P7": {"val": 4},
            "P8": {"v": 25.0, "val": 250},
            "P9": {"val": 75},
            "P10": {"val": 75},
        },
    )


def create_nature_panel_switch_p5_1() -> Dict[str, Any]:
    """创建 SL_NATURE 超级面板PRO（规格基线 2.14.2，P5 低字节为 1，一路开两路关）。"""
    return _device(
        "nature_panel_2_14_2_p5_1",
        "SL_NATURE",
        "Nature Panel Switch P5 1",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 1},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_ON, "val": 1},
            "P5": {"val": 0x0201},
        },
    )


def create_fcu_thermostat_sl_fcu() -> Dict[str, Any]:
    """创建 SL_FCU 星玉温控面板（规格基线 2.14.4，开机、制冷、低风速）。"""
    return _device(
        "fcu_thermostat_2_14_4_sl_fcu",
        "SL_FCU",
        "Nature Thermostat",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 1},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": 0x08, "v": 23.5, "val": 235},
            "P6": {"val": 1 << 6},
            "P7": {"val": 3},
            "P8": {"v": 24.0, "val": 240},
            "P9": {"val": 45},
            "P10": {"val": 15},
        },
    )
