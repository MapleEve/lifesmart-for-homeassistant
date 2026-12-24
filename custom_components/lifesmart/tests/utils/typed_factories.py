"""Gen2-only LifeSmart test device dictionary factories.

All helpers in this module return current Gen2 device dictionaries directly.
The factory layer intentionally has no category wrappers and no object conversion
path.
"""

from copy import deepcopy
from typing import List, Dict, Any

from custom_components.lifesmart.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_SET_RAW_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_TEMP_DECIMAL,
)
from .helpers import get_hub_id


# ============================================================================
# === 10个核心设备类型的字典工厂函数 (简化版本) ===
# ============================================================================


# 1. SL_OL - 智慧插座 (Switch平台，简单开关)
def create_smart_plug() -> Dict[str, Any]:
    """
    创建智慧插座设备 (SL_OL)。
    基于官方文档2.1.1的SL_OL真实规格。
    """
    return {
        "agt": get_hub_id(0),
        "me": "sw_ol",
        "devtype": "SL_OL",
        "name": "Smart Outlet",
        "data": {"O": {"type": CMD_TYPE_ON, "val": 1}},  # 开启状态，符合文档规范
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2. SL_OE_3C - 计量插座 (Sensor平台，功率监测)
def create_power_meter_plug() -> Dict[str, Any]:
    """
    创建计量插座设备 (SL_OE_3C)。
    基于官方文档2.1.2的SL_OE_3C真实规格。
    """
    return {
        "agt": get_hub_id(1),
        "me": "sensor_power_plug",
        "devtype": "SL_OE_3C",
        "name": "Washing Machine Plug",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 1},  # 开关状态
            # P2/P3 的 type 3 不是该 IO 行所列字段，取附录 3.4.1 浮点类型例值（推论）
            "P2": {"type": 3, "v": 1.5, "val": 1069547520},  # 累计用电量 IEEE754
            "P3": {"type": 3, "v": 1200.0, "val": 1150681088},  # 当前功率 IEEE754
            "P4": {"type": CMD_TYPE_OFF, "val": 3000},  # 功率门限
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 3. SL_SW_IF3 - 三联开关 (Switch平台，多路控制)
def create_switch_if3() -> Dict[str, Any]:
    """
    创建三联开关设备 (SL_SW_IF3)。
    基于官方文档2.2.1的SL_SW_IF3真实规格。
    dark1–3、bright1–3 依据规格基线 2.2.1 子表 B，只写 type、val。
    """
    return {
        "agt": get_hub_id(1),
        "me": "SL_SW_IF3",
        "devtype": "SL_SW_IF3",
        "fullCls": "SL_SW_IF3_V2",  # 指定版本信息
        "name": "smart Switch",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1, "name": "Living", "v": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0, "name": "study", "v": 0},
            "L3": {"type": CMD_TYPE_ON, "val": 1, "name": "Kid", "v": 1},
            # 关状态指示灯：静态蓝（W=0，bit0~7 Blue）
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark3": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            # 开状态指示灯：附录 3.2 动态值「青草」（W>0 为动态模式）
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright3": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 4. SL_LI_WW - 调光灯泡 (Light平台，亮度+色温)
def create_dimmer_light() -> Dict[str, Any]:
    """
    创建调光调色灯设备 (SL_LI_WW)。
    基于官方文档2.4.3的SL_LI_WW真实规格。
    """
    return {
        "agt": get_hub_id(3),
        "me": "light_dimmer",
        "devtype": "SL_LI_WW",
        "fullCls": "SL_LI_WW_V1",  # 指定V1版本
        "name": "Smart Bulb Cool Warm",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 100},  # 亮度100%
            "P2": {"val": 27},  # 色温
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 5. SL_CT_RGBW - RGBW灯带 (Light平台，颜色+效果)
def create_rgbw_light() -> Dict[str, Any]:
    """
    创建RGBW灯带设备 (SL_CT_RGBW)。
    基于官方文档2.4.1的SL_CT_RGBW真实规格。
    """
    return {
        "agt": get_hub_id(4),
        "me": "5b9a",
        "devtype": "SL_CT_RGBW",
        "name": "RGBW Light Strip",
        "data": {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0000},  # 绿色
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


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


# 8. SL_DOOYA - 窗帘电机 (Cover平台，位置控制)
def create_curtain_motor() -> Dict[str, Any]:
    """
    创建DOOYA窗帘电机设备 (SL_DOOYA)。
    基于官方文档2.3.2的SL_DOOYA真实规格。
    """
    return {
        "agt": get_hub_id(7),
        "me": "SL_DOOYA",
        "devtype": "SL_DOOYA",
        "name": "DOOYA Curtain Motor",
        "data": {
            "P1": {
                "val": 100,
                "type": CMD_TYPE_OFF,
            },  # 窗帘状态: 位置100%, 没有运行 (完全打开状态)
            "P2": {"type": CMD_TYPE_OFF, "val": 0},  # 窗帘控制口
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


def create_nature_switch_panel() -> Dict[str, Any]:
    """Create an SL_NATURE fixture in its current Gen2 switch-panel mode."""
    return {
        "agt": get_hub_id(8),
        "me": "nature_switch_panel",
        "devtype": "SL_NATURE",
        "name": "Nature Panel Switch",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 1},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_ON, "val": 1},
            "P4": {"v": 22.5, "val": 225},
            "P5": {"val": 1},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_dimmer_motion_controller_v1() -> Dict[str, Any]:
    """
    创建 SL_SW_DM1 V1 动态调光开关（Dimmer Motion Controller）。
    取值依据规格基线 PDF p14-16；P4 在 PDF 中无示例值，仅取定义域内的 0 lux。
    未登记进 GEN2_DEVICE_FACTORIES。
    """
    return {
        "agt": get_hub_id(9),
        "me": "dm1_v1",
        "devtype": "SL_SW_DM1",
        "fullCls": "SL_SW_DM1_V1",
        "name": "Dimmer Motion Controller",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 255},  # p14: 打开状态、255 最亮
            "P2": {"type": CMD_TYPE_ON, "val": 12825},  # p14: 开 50、关 25
            "P3": {"val": 1},  # p14: 1 有检测到移动
            "P4": {"val": 0},  # p14: 仅给单位 lux，无示例值
            "P5": {"val": (150 << 24) | (50 << 16)},  # p15-16: 最大 150、最小 50
            "P6": {"val": 60},  # p16: bit0-7 动态锁定时间 60
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# ============================================================================
# === 2.2.2–2.2.7 开关系列工厂（B3，不登记进 GEN2_DEVICE_FACTORIES） ===
#
# 取值依据规格基线 PDF p11-17：开关口按 type%2 判开关并忽略 val，故 P1/P3 取
# 0x81+val 0、P2 取 0x80+val 1；电量口取附录 3.5.1 例值（type 0、val 原始电压、
# v 为剩余电量百分比）。agt 沿用 _device，me 各不相同。
# ============================================================================


def create_switch_nd3() -> Dict[str, Any]:
    """创建 SL_SW_ND3 恒星/辰星开关三键（规格基线 2.2.2，P1-P3 开关、P4 电量）。"""
    return _device(
        "sw_nd3",
        "SL_SW_ND3",
        "Star Switch 3",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": CMD_TYPE_ON, "val": 0},
            "P4": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_switch_nd2() -> Dict[str, Any]:
    """创建 SL_SW_ND2 恒星/辰星开关二键（规格基线 2.2.2，P1-P2 开关、P3 电量）。"""
    return _device(
        "sw_nd2",
        "SL_SW_ND2",
        "Star Switch 2",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_switch_nd1() -> Dict[str, Any]:
    """创建 SL_SW_ND1 恒星/辰星开关一键（规格基线 2.2.2，P1 开关、P2 电量）。"""
    return _device(
        "sw_nd1",
        "SL_SW_ND1",
        "Star Switch 1",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_switch_mc_nd3() -> Dict[str, Any]:
    """创建 SL_MC_ND3 恒星/辰星开关伴侣三键（规格基线 2.2.2）。"""
    return _device(
        "mc_nd3",
        "SL_MC_ND3",
        "Star Companion 3",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": CMD_TYPE_ON, "val": 0},
            "P4": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_switch_mc_nd2() -> Dict[str, Any]:
    """创建 SL_MC_ND2 恒星/辰星开关伴侣二键（规格基线 2.2.2）。"""
    return _device(
        "mc_nd2",
        "SL_MC_ND2",
        "Star Companion 2",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_switch_mc_nd1() -> Dict[str, Any]:
    """创建 SL_MC_ND1 恒星/辰星开关伴侣一键（规格基线 2.2.2）。"""
    return _device(
        "mc_nd1",
        "SL_MC_ND1",
        "Star Companion 1",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": 0, "val": 3000, "v": 87},
        },
    )


def create_switch_s() -> Dict[str, Any]:
    """创建 SL_S 开关智控器（规格基线 2.2.3，P2 开关）。"""
    return _device(
        "sl_s",
        "SL_S",
        "Switch Controller",
        {"P2": {"type": CMD_TYPE_ON, "val": 0}},
    )


def create_switch_spwm() -> Dict[str, Any]:
    """创建 SL_SPWM 可调亮度开关智控器（规格基线 2.2.3，P1 val 为亮度 0-255）。"""
    return _device(
        "sl_spwm",
        "SL_SPWM",
        "Dimmable Switch Controller",
        {"P1": {"type": CMD_TYPE_ON, "val": 128}},
    )


def create_switch_dm1_v1() -> Dict[str, Any]:
    """
    创建 SL_SW_DM1 V1 动态调光开关（规格基线 2.2.5，B3 验收用）。

    P1 亮度取中间值 128；P2 取 p14 示例 12825（开 50、关 25）；P3 有移动；
    P4 取 300 lux（PDF 无示例值，取定义域内值，推论）；P5/P6 的 type 取 0xCE。
    """
    return {
        "agt": get_hub_id(9),
        "me": "b3_dm1_v1",
        "devtype": "SL_SW_DM1",
        "fullCls": "SL_SW_DM1_V1",
        "name": "Dimmer Motion Controller B3",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 128},
            "P2": {"type": CMD_TYPE_ON, "val": 12825},
            "P3": {"val": 1},
            "P4": {"val": 300},
            "P5": {"type": 0xCE, "val": (150 << 24) | (50 << 16)},
            "P6": {"type": 0xCE, "val": 60},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_switch_mj3() -> Dict[str, Any]:
    """创建 SL_SW_MJ3 奇点开关模块三键（规格基线 2.2.6，P1-P3 开关）。"""
    return _device(
        "sw_mj3",
        "SL_SW_MJ3",
        "Cube Switch Module 3",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": CMD_TYPE_ON, "val": 0},
        },
    )


def create_switch_mj2() -> Dict[str, Any]:
    """创建 SL_SW_MJ2 奇点开关模块二键（规格基线 2.2.6，P1-P2 开关）。"""
    return _device(
        "sw_mj2",
        "SL_SW_MJ2",
        "Cube Switch Module 2",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
        },
    )


def create_switch_mj1() -> Dict[str, Any]:
    """创建 SL_SW_MJ1 奇点开关模块一键（规格基线 2.2.6，P1 开关）。"""
    return _device(
        "sw_mj1",
        "SL_SW_MJ1",
        "Cube Switch Module 1",
        {"P1": {"type": CMD_TYPE_ON, "val": 0}},
    )


def create_switch_sc_bb_v2() -> Dict[str, Any]:
    """创建 SL_SC_BB_V2 随心按键（规格基线 2.2.7，P1 按键事件、P2 电量）。"""
    return _device(
        "sc_bb_v2",
        "SL_SC_BB_V2",
        "Cube Clicker2",
        {
            "P1": {"type": 1, "val": 1},
            "P2": {"type": 0, "val": 3000, "v": 90},
        },
    )


# ============================================================================
# === 2.2.8–2.2.14 开关系列工厂（B4，不登记进 GEN2_DEVICE_FACTORIES） ===
#
# 取值依据规格基线 PDF p18-24：开关口按 type%2 判开关并忽略 val，故奇数口取
# 0x81+val 0、偶数口取 0x80+val 1；指示灯 dark*/bright* 取 W=0 的静态 RGB 值
# （dark 为蓝、bright 为绿，type 分别取偶数、奇数）。agt 沿用 _device，me 各不相同。
# ============================================================================


def create_switch_ns3() -> Dict[str, Any]:
    """创建 SL_SW_NS3 星玉开关三键（规格基线 2.2.8，L1-L3 开关、6 个指示灯）。"""
    return _device(
        "sw_ns3",
        "SL_SW_NS3",
        "Nature Switch 3",
        {
            "L1": {"type": CMD_TYPE_ON, "val": 0},
            "L2": {"type": CMD_TYPE_OFF, "val": 1},
            "L3": {"type": CMD_TYPE_ON, "val": 0},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark3": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x0000FF00},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x0000FF00},
            "bright3": {"type": CMD_TYPE_ON, "val": 0x0000FF00},
        },
    )


def create_switch_ns2() -> Dict[str, Any]:
    """创建 SL_SW_NS2 星玉开关二键（规格基线 2.2.8，L1-L2 开关、4 个指示灯）。"""
    return _device(
        "sw_ns2",
        "SL_SW_NS2",
        "Nature Switch 2",
        {
            "L1": {"type": CMD_TYPE_ON, "val": 0},
            "L2": {"type": CMD_TYPE_OFF, "val": 1},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x0000FF00},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x0000FF00},
        },
    )


def create_switch_ns1() -> Dict[str, Any]:
    """创建 SL_SW_NS1 星玉开关一键（规格基线 2.2.8，L1 开关、2 个指示灯）。"""
    return _device(
        "sw_ns1",
        "SL_SW_NS1",
        "Nature Switch 1",
        {
            "L1": {"type": CMD_TYPE_ON, "val": 0},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x0000FF00},
        },
    )


def create_switch_bs3() -> Dict[str, Any]:
    """创建 SL_SW_BS3 极星开关（120零火版）三键（规格基线 2.2.11，P1-P3 开关）。"""
    return _device(
        "sw_bs3",
        "SL_SW_BS3",
        "Star Switch 120 3",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": CMD_TYPE_ON, "val": 0},
        },
    )


def create_switch_bs2() -> Dict[str, Any]:
    """创建 SL_SW_BS2 极星开关（120零火版）二键（规格基线 2.2.11，P1-P2 开关）。"""
    return _device(
        "sw_bs2",
        "SL_SW_BS2",
        "Star Switch 120 2",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
        },
    )


def create_switch_bs1() -> Dict[str, Any]:
    """创建 SL_SW_BS1 极星开关（120零火版）一键（规格基线 2.2.11，P1 开关）。"""
    return _device(
        "sw_bs1",
        "SL_SW_BS1",
        "Star Switch 120 1",
        {"P1": {"type": CMD_TYPE_ON, "val": 0}},
    )


def create_switch_ww() -> Dict[str, Any]:
    """
    创建 SL_SW_WW 星玉调光开关（0-10V，规格基线 2.2.12）。

    基础码不带 fullCls；P1 亮度取中间值 128，P2 色温取中间值 128（PDF 无示例值，
    取 [0,255] 定义域内值，推论）。
    """
    return _device(
        "sw_ww",
        "SL_SW_WW",
        "Dimmer Switch 0-10V",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 128},
            "P2": {"type": CMD_TYPE_ON, "val": 128},
        },
    )


def create_switch_ns6() -> Dict[str, Any]:
    """
    创建 SL_SW_NS6 星玉情景面板（规格基线 2.2.14，P1-P6 开关、P7 按键功能配置）。

    P7 取 0x00F43210：P1-P6 的 4 位配置依次为 0、1、2、3、4、15，覆盖自复位 5s、
    绑定继电器 L1-L3、自定义延迟关与通用开关（p24，推论）。
    """
    return _device(
        "sw_ns6",
        "SL_SW_NS6",
        "Nature Scene Panel",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 1},
            "P3": {"type": CMD_TYPE_ON, "val": 0},
            "P4": {"type": CMD_TYPE_OFF, "val": 1},
            "P5": {"type": CMD_TYPE_ON, "val": 0},
            "P6": {"type": CMD_TYPE_OFF, "val": 1},
            "P7": {"type": CMD_TYPE_SET_RAW_ON, "val": 0x00F43210},
        },
    )


def create_curtain_sw_win() -> Dict[str, Any]:
    """
    创建 SL_SW_WIN 窗帘控制开关（规格基线 2.3.1，OP/CL/ST 三个开窗帘 IO 加
    dark/bright 指示灯亮度）。

    cover IO 全部为停止状态；dark 取 val=512、bright 取 val=1023（PDF 无示例值，
    取 [0,1023] 定义域内值，推论）。
    """
    return _device(
        "curtain_sw_win",
        "SL_SW_WIN",
        "Curtain Switch",
        {
            "OP": {"type": CMD_TYPE_OFF, "val": 0},
            "CL": {"type": CMD_TYPE_OFF, "val": 0},
            "ST": {"type": CMD_TYPE_OFF, "val": 0},
            "dark": {"type": CMD_TYPE_OFF, "val": 512},
            "bright": {"type": CMD_TYPE_ON, "val": 1023},
        },
    )


def create_curtain_cn_if() -> Dict[str, Any]:
    """
    创建 SL_CN_IF 流光窗帘控制器（规格基线 2.3.1，P1-P3 开关窗帘 IO、P4-P6 指示灯
    颜色 IO）。

    cover IO 全部为停止状态；P4-P6 取 White=0 的静态 RGB（PDF 无示例值，推论）：
    P4 红色开、P5 绿色关、P6 蓝色开。
    """
    return _device(
        "curtain_cn_if",
        "SL_CN_IF",
        "Flow Curtain Controller",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
            "P5": {"type": CMD_TYPE_OFF, "val": 0x0000FF00},
            "P6": {"type": CMD_TYPE_ON, "val": 0x000000FF},
        },
    )


def create_curtain_cn_fe() -> Dict[str, Any]:
    """创建 SL_CN_FE 格致/塞纳三键窗帘（规格基线 2.3.1，P1-P3 开关窗帘 IO）。"""
    return _device(
        "curtain_cn_fe",
        "SL_CN_FE",
        "Three Key Curtain",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_curtain_dooya() -> Dict[str, Any]:
    """
    创建 SL_DOOYA 窗帘电机（规格基线 2.3.2，P1 窗帘状态、P2 窗帘控制）。

    基础码不带 fullCls；P1 取静止、位置 60%（PDF 无示例值，推论），P2 为控制口。
    """
    return _device(
        "curtain_dooya",
        "SL_DOOYA",
        "Curtain Motor",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 60},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_curtain_p_v2() -> Dict[str, Any]:
    """
    创建 SL_P_V2 智界窗帘电机智控器（规格基线 2.3.3，P2-P4 开/关/停 IO、P8 电量）。

    cover IO 全部为停止状态；P8 的 val 为原始电压 3000、v 为剩余电量 85%。
    """
    return _device(
        "curtain_p_v2",
        "SL_P_V2",
        "Curtain Smart Controller",
        {
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_OFF, "val": 0},
            "P8": {"type": 0, "val": 3000, "v": 85},
        },
    )


# ----------------------------------------------------------------------------
# B6 规格基线 2.4 灯光系列与 2.5 超级碗系列命名工厂（不加入 GEN2_DEVICE_FACTORIES）
# ----------------------------------------------------------------------------


def create_light_ct_rgbw() -> Dict[str, Any]:
    """
    创建 SL_CT_RGBW 幻彩灯带（规格基线 2.4.1，RGBW 颜色值加 DYN 动态颜色值）。

    RGBW 取红色开（0x00FF0000），DYN 取关闭、val 为 0（PDF 无示例值，推论）。
    """
    return _device(
        "light_ct_rgbw",
        "SL_CT_RGBW",
        "RGBW Light Strip",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_light_li_rgbw() -> Dict[str, Any]:
    """创建 SL_LI_RGBW 胶囊灯泡（规格基线 2.4.1，与 SL_CT_RGBW 同 IO）。"""
    return _device(
        "light_li_rgbw",
        "SL_LI_RGBW",
        "Capsule RGBW Bulb",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_light_sc_rgb() -> Dict[str, Any]:
    """
    创建 SL_SC_RGB 幻彩灯带（不带白光）（规格基线 2.4.1，RGB 颜色值）。

    RGB 取绿色开（0x0000FF00），White 为 0 即静态颜色（PDF 无示例值，推论）。
    """
    return _device(
        "light_sc_rgb",
        "SL_SC_RGB",
        "RGB Light Strip",
        {"RGB": {"type": CMD_TYPE_ON, "val": 0x0000FF00}},
    )


def create_light_quantum() -> Dict[str, Any]:
    """
    创建 OD_WE_QUAN 量子灯（规格基线 2.4.2，P1 亮度 [0,100]、P2 颜色或动态值）。

    P1 取开、亮度 80；P2 取红色静态值（0x00FF0000，White 为 0）。
    """
    return _device(
        "light_quantum",
        "OD_WE_QUAN",
        "Quantum Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 80},
            "P2": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
        },
    )


def create_light_li_ww() -> Dict[str, Any]:
    """
    创建 SL_LI_WW 白光智能灯泡（规格基线 2.4.3，P1 亮度、P2 色温，均为 [0,255]）。

    工厂取 V1（fullCls 为 SL_LI_WW_V1）；P1 取开、亮度 128，
    P2 取色温 128（PDF 无示例值，推论）。
    """
    device = _device(
        "light_li_ww",
        "SL_LI_WW",
        "Smart Bulb WW",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 128},
            "P2": {"type": 0, "val": 128},
        },
    )
    device["fullCls"] = "SL_LI_WW_V1"
    return device


def create_light_li_gd1() -> Dict[str, Any]:
    """
    创建 SL_LI_GD1 调光壁灯（规格基线 2.4.4，P1 开关加亮度、P2 移动检测、P3 光照）。

    P1 取开、亮度 120；P2 取无移动（0）；P3 取 250 lx（PDF 无示例值，推论）。
    """
    return _device(
        "light_li_gd1",
        "SL_LI_GD1",
        "Porch Wall Lamp",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 120},
            "P2": {"val": 0},
            "P3": {"val": 250},
        },
    )


def create_light_li_ug1() -> Dict[str, Any]:
    """
    创建 SL_LI_UG1 花园地灯（规格基线 2.4.5，P1 开关加颜色、P2 光照、P3 充电、
    P4 电量）。

    P1 取开、纯白光亮度 80（White=80、RGB 全 0）；P2 取 150 lx；P3 取未充电（0）；
    P4 的 val 为锂电原始电压 4100、v 为剩余电量 85%（PDF 无示例值，推论）。
    """
    return _device(
        "light_li_ug1",
        "SL_LI_UG1",
        "Garden Landscape Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 80 << 24},
            "P2": {"val": 150},
            "P3": {"val": 0},
            "P4": {"type": 0, "val": 4100, "v": 85},
        },
    )


def create_spot_msl_irctl() -> Dict[str, Any]:
    """创建 MSL_IRCTL 超级碗（基础版，蓝牙版）（规格基线 2.5，RGBW 加 DYN）。"""
    return _device(
        "spot_msl_irctl",
        "MSL_IRCTL",
        "SPOT Basic RGBW",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    )


def create_spot_od_we_irctl() -> Dict[str, Any]:
    """创建 OD_WE_IRCTL 超级碗（闪联版）（规格基线 2.5，RGB 取红色静态值）。"""
    return _device(
        "spot_od_we_irctl",
        "OD_WE_IRCTL",
        "SPOT OLink RGB",
        {"RGB": {"type": CMD_TYPE_ON, "val": 0x00FF0000}},
    )


def create_spot_sl_spot() -> Dict[str, Any]:
    """创建 SL_SPOT 超级碗（CoSS版）（规格基线 2.5，RGB 取蓝色静态值）。"""
    return _device(
        "spot_sl_spot",
        "SL_SPOT",
        "SPOT CoSS RGB",
        {"RGB": {"type": CMD_TYPE_ON, "val": 0x000000FF}},
    )


def create_spot_sl_li_ir() -> Dict[str, Any]:
    """
    创建 SL_LI_IR 红外吸顶灯（规格基线 2.5，P1 亮度、P2 色温、P3 夜灯亮度）。

    P1 取开、亮度 200；P2 取色温 100；P3 取夜灯第三档 127（PDF 无示例值，推论）。
    """
    return _device(
        "spot_sl_li_ir",
        "SL_LI_IR",
        "IR Ceiling Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 200},
            "P2": {"type": 0, "val": 100},
            "P3": {"type": 0, "val": 127},
        },
    )


def create_spot_sl_p_ir() -> Dict[str, Any]:
    """创建 SL_P_IR 红外模块（规格基线 2.5，无灯光控制，不映射 HA 实体）。"""
    return _device("spot_sl_p_ir", "SL_P_IR", "IR Module", {})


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


def create_garage_door_sl_etdoor() -> Dict[str, Any]:
    """创建 SL_ETDOOR 车库门（规格基线 2.11，灯关、车库门静止在位置 0）。"""
    return _device(
        "garage_door_sl_etdoor",
        "SL_ETDOOR",
        "Garage Door",
        {
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_SET_CONFIG, "val": 0},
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
# === 2.1 插座系列其余型号（按规格基线章节顺序） ===
#
# IO 字段依据规格基线 2.1.1/2.1.2（经仓库规格 md）：
# - O / P1 开关、P4 功率门限只写 type、val；
# - P2 用电量、P3 功率写 type、val、v，其中 type 3 取附录 3.4.1 浮点类型例值（推论）。
# 设备层字段沿用既有工厂（agt、me、devtype、name、data、stat、ver），不写 fullCls。
# agt、me、name 为测试身份。
# ============================================================================


# 2.1.1 SL_OL_3C - 智慧插座
def create_smart_plug_3c() -> Dict[str, Any]:
    """创建智慧插座设备 (SL_OL_3C)，依据规格基线 2.1.1。"""
    return {
        "agt": get_hub_id(0),
        "me": "sw_ol_3c",
        "devtype": "SL_OL_3C",
        "name": "Smart Outlet 3C",
        "data": {"O": {"type": CMD_TYPE_ON, "val": 1}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.1.1 SL_OL_DE - 智慧插座
def create_smart_plug_de() -> Dict[str, Any]:
    """创建智慧插座设备 (SL_OL_DE)，依据规格基线 2.1.1。"""
    return {
        "agt": get_hub_id(0),
        "me": "sw_ol_de",
        "devtype": "SL_OL_DE",
        "name": "Smart Outlet DE",
        "data": {"O": {"type": CMD_TYPE_ON, "val": 1}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.1.1 SL_OL_UK - 智慧插座
def create_smart_plug_uk() -> Dict[str, Any]:
    """创建智慧插座设备 (SL_OL_UK)，依据规格基线 2.1.1。"""
    return {
        "agt": get_hub_id(0),
        "me": "sw_ol_uk",
        "devtype": "SL_OL_UK",
        "name": "Smart Outlet UK",
        "data": {"O": {"type": CMD_TYPE_ON, "val": 1}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.1.1 SL_OL_UL - 智慧插座
def create_smart_plug_ul() -> Dict[str, Any]:
    """创建智慧插座设备 (SL_OL_UL)，依据规格基线 2.1.1。"""
    return {
        "agt": get_hub_id(0),
        "me": "sw_ol_ul",
        "devtype": "SL_OL_UL",
        "name": "Smart Outlet UL",
        "data": {"O": {"type": CMD_TYPE_ON, "val": 1}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.1.1 OD_WE_OT1 - 智慧插座
def create_outdoor_plug_ot1() -> Dict[str, Any]:
    """创建智慧插座设备 (OD_WE_OT1)，依据规格基线 2.1.1。"""
    return {
        "agt": get_hub_id(0),
        "me": "od_we_ot1",
        "devtype": "OD_WE_OT1",
        "name": "Outdoor Outlet OT1",
        "data": {"P1": {"type": CMD_TYPE_ON, "val": 1}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.1.2 SL_OE_DE - 计量插座
def create_power_meter_plug_de() -> Dict[str, Any]:
    """创建计量插座设备 (SL_OE_DE)，依据规格基线 2.1.2。"""
    return {
        "agt": get_hub_id(1),
        "me": "oe_de",
        "devtype": "SL_OE_DE",
        "name": "Power Meter Plug DE",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 1},  # 开关状态
            "P2": {"type": 3, "v": 1.5, "val": 1069547520},  # 累计用电量 IEEE754
            "P3": {"type": 3, "v": 1200.0, "val": 1150681088},  # 当前功率 IEEE754
            "P4": {"type": CMD_TYPE_OFF, "val": 3000},  # 功率门限
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.1.2 SL_OE_W - 计量插座
def create_power_meter_plug_w() -> Dict[str, Any]:
    """创建计量插座设备 (SL_OE_W)，依据规格基线 2.1.2。"""
    return {
        "agt": get_hub_id(1),
        "me": "oe_w",
        "devtype": "SL_OE_W",
        "name": "Power Meter Plug W",
        "data": {
            "P1": {"type": CMD_TYPE_ON, "val": 1},  # 开关状态
            "P2": {"type": 3, "v": 1.5, "val": 1069547520},  # 累计用电量 IEEE754
            "P3": {"type": 3, "v": 1200.0, "val": 1150681088},  # 当前功率 IEEE754
            "P4": {"type": CMD_TYPE_OFF, "val": 3000},  # 功率门限
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# ============================================================================
# === 2.2.1 传统开关系列（按规格基线表内顺序） ===
#
# IO 字段依据规格基线 2.2.1（经仓库规格 md），每个 IO 只写 type、val：
# - L1/L2/L3 开关：type%2==1 打开、type%2==0 关闭，val 忽略；
# - 子表 A（SL_SF_RC、SL_SW_RC）dark/bright：val 为指示灯亮度 0～1023；
# - 子表 B/C/D dark*/bright*：val 位域 bit0~7 Blue、bit8~15 Green、
#   bit16~23 Red、bit24~31 White，White>0 为动态模式（动态值见附录 3.2）。
# dark* 取静态蓝 0x000000FF，bright* 取附录 3.2「青草」0x8218CC80。
# 设备层字段同 2.1（agt、me、devtype、name、data、stat、ver），不写 fullCls；
# 版本变体（SL_SW_IF1/2/3 的基础码与 V2/V3/V4）在 conftest fixture 中深拷贝设置。
# SL_SW_IF3 沿用既有工厂 create_switch_if3。agt、me、name 为测试身份。
# ============================================================================


# 2.2.1 子表 A SL_SF_RC
def create_switch_sf_rc() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SF_RC)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sf_rc",
        "devtype": "SL_SF_RC",
        "name": "Switch SF RC",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "L3": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 341},  # 关状态指示灯亮度
            "bright": {"type": CMD_TYPE_ON, "val": 1023},  # 开状态指示灯亮度
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 A SL_SW_RC
def create_switch_sw_rc() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_RC)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_rc",
        "devtype": "SL_SW_RC",
        "name": "Switch SW RC",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "L3": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 341},  # 关状态指示灯亮度
            "bright": {"type": CMD_TYPE_ON, "val": 1023},  # 开状态指示灯亮度
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 B SL_SF_IF3
def create_switch_sf_if3() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SF_IF3)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sf_if3",
        "devtype": "SL_SF_IF3",
        "name": "Switch SF IF3",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "L3": {"type": CMD_TYPE_ON, "val": 1},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark3": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright3": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 B SL_SW_CP3
def create_switch_cp3() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_CP3)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_cp3",
        "devtype": "SL_SW_CP3",
        "name": "Switch SW CP3",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "L3": {"type": CMD_TYPE_ON, "val": 1},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark3": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright3": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 B SL_SW_RC3
def create_switch_rc3() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_RC3)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_rc3",
        "devtype": "SL_SW_RC3",
        "name": "Switch SW RC3",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "L3": {"type": CMD_TYPE_ON, "val": 1},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark3": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright3": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 C SL_SW_IF2
def create_switch_if2() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_IF2)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_if2",
        "devtype": "SL_SW_IF2",
        "name": "Switch SW IF2",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 C SL_SF_IF2
def create_switch_sf_if2() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SF_IF2)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sf_if2",
        "devtype": "SL_SF_IF2",
        "name": "Switch SF IF2",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 C SL_SW_CP2
def create_switch_cp2() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_CP2)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_cp2",
        "devtype": "SL_SW_CP2",
        "name": "Switch SW CP2",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 C SL_SW_FE2
def create_switch_fe2() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_FE2)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_fe2",
        "devtype": "SL_SW_FE2",
        "name": "Switch SW FE2",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 C SL_SW_RC2
def create_switch_rc2() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_RC2)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_rc2",
        "devtype": "SL_SW_RC2",
        "name": "Switch SW RC2",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "L2": {"type": CMD_TYPE_OFF, "val": 0},
            "dark1": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "dark2": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright1": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
            "bright2": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 D SL_SW_IF1
def create_switch_if1() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_IF1)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_if1",
        "devtype": "SL_SW_IF1",
        "name": "Switch SW IF1",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 D SL_SF_IF1
def create_switch_sf_if1() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SF_IF1)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sf_if1",
        "devtype": "SL_SF_IF1",
        "name": "Switch SF IF1",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 D SL_SW_CP1
def create_switch_cp1() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_CP1)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_cp1",
        "devtype": "SL_SW_CP1",
        "name": "Switch SW CP1",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 D SL_SW_FE1
def create_switch_fe1() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_FE1)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_fe1",
        "devtype": "SL_SW_FE1",
        "name": "Switch SW FE1",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 D SL_OL_W（PM「当开关」：L1 为开关）
def create_switch_ol_w() -> Dict[str, Any]:
    """创建传统开关设备 (SL_OL_W)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_ol_w",
        "devtype": "SL_OL_W",
        "name": "Switch OL W",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# 2.2.1 子表 D SL_SW_RC1
def create_switch_rc1() -> Dict[str, Any]:
    """创建传统开关设备 (SL_SW_RC1)，依据规格基线 2.2.1。"""
    return {
        "agt": get_hub_id(1),
        "me": "sl_sw_rc1",
        "devtype": "SL_SW_RC1",
        "name": "Switch SW RC1",
        "data": {
            "L1": {"type": CMD_TYPE_ON, "val": 1},
            "dark": {"type": CMD_TYPE_OFF, "val": 0x000000FF},
            "bright": {"type": CMD_TYPE_ON, "val": 0x8218CC80},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# ============================================================================
# === 组合工厂函数 ===
# ============================================================================


def create_core_devices() -> List[Dict[str, Any]]:
    """
    创建所有10个核心设备类型的设备实例。

    Returns:
        包含10个核心设备类型的设备列表
    """
    return [
        create_smart_plug(),
        create_power_meter_plug(),
        create_switch_if3(),
        create_dimmer_light(),
        create_rgbw_light(),
        create_environment_sensor(),
        create_door_sensor(),
        create_curtain_motor(),
        create_thermostat_panel(),
        create_smart_lock(),
    ]


# ============================================================================
# === 主要工厂函数 - 替代原有的create_mock_lifesmart_devices ===
# ============================================================================


def create_mock_lifesmart_devices() -> List[Dict[str, Any]]:
    """
    创建一个全面的模拟设备列表，覆盖所有平台的测试需求。
    这是原有复杂工厂系统的直接替代函数。

    Returns:
        list: 包含各种设备类型的完整设备列表
    """
    # 核心设备
    devices = create_core_devices()

    # 添加额外的测试设备
    devices.extend(create_additional_test_devices())

    return devices


def create_additional_test_devices() -> List[Dict[str, Any]]:
    """
    创建额外的测试设备以匹配原有覆盖范围。
    """
    additional_devices = []

    # 额外的开关设备 (用于特定测试)
    additional_devices.append(
        {
            "agt": get_hub_id(1),
            "me": "if3b2",  # test_helpers.py中的特定测试设备
            "devtype": "SL_SW_IF3",
            "fullCls": "SL_SW_IF3_V2",
            "name": "Test Switch IF3B2",
            "data": {
                "L1": {"type": CMD_TYPE_ON, "val": 1, "name": "TestL1", "v": 1},
                "L2": {"type": CMD_TYPE_OFF, "val": 0, "name": "TestL2", "v": 0},
                "L3": {"type": CMD_TYPE_ON, "val": 1, "name": "TestL3", "v": 1},
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    # 门锁电池传感器 (用于传感器测试)
    additional_devices.append(
        {
            "agt": get_hub_id(6),
            "me": "sensor_lock_battery",
            "devtype": "SL_LK_LS",
            "name": "Lock Battery Sensor",
            "data": {
                "EVTLO": {"val": 0},
                "ALM": {"val": 0},
                "BAT": {"val": 65, "v": 65},  # 电量65% - 主要的传感器数据
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    # 移动传感器
    additional_devices.append(
        {
            "agt": get_hub_id(6),
            "me": "SL_SC_MHW",
            "devtype": "SL_SC_MHW",
            "name": "Motion Sensor",
            "data": {
                "M": {"val": 1, "type": 0},  # 检测到运动
                "V": {"val": 82},  # 电池电量
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    # 水浸传感器
    additional_devices.append(
        {
            "agt": get_hub_id(6),
            "me": "SL_SC_WA",
            "devtype": "SL_SC_WA",
            "name": "Water Leak Sensor",
            "data": {
                "WA": {"val": 1, "type": 0},  # 检测到水
                "V": {"val": 78},  # 电池电量
            },
            "stat": 1,
            "ver": "0.0.0.7",
        }
    )

    return additional_devices


# ============================================================================
# === 保留的特殊设备工厂函数 (从原文件直接提取) ===
# ============================================================================


def create_mock_device_single_io_rgb_light() -> Dict[str, Any]:
    """
    提供一个标准的单路I/O RGB灯控设备的模拟数据。
    """
    from .constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["single_io_rgb_light"]
    return {
        "agt": device_ids["agt"],
        "me": device_ids["me"],
        "devtype": "SL_SC_RGB",
        "name": "Single IO RGB Single Test",
        "data": {"RGB": {"type": CMD_TYPE_ON, "val": 0x64010203}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_mock_device_spot_rgb_light() -> Dict[str, Any]:
    """
    提供一个标准的RGB射灯设备的模拟数据。
    """
    from .constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["spot_rgb_light"]
    return {
        "agt": device_ids["agt"],
        "me": device_ids["me"],
        "devtype": "SL_SPOT",
        "name": "Spot RGB Single Test",
        "data": {"RGB": {"type": CMD_TYPE_ON, "val": 0xFF8040}},
        "stat": 1,
        "ver": "0.0.0.7",
    }


def create_mock_device_dual_io_rgbw_light() -> Dict[str, Any]:
    """
    提供一个标准的双路I/O RGBW灯控设备的模拟数据。
    """
    from .constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["dual_io_rgbw_light"]
    return {
        "agt": device_ids["agt"],
        "me": device_ids["me"],
        "devtype": "SL_CT_RGBW",
        "name": "Dual IO RGBW Single Test",
        "data": {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0080},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
        "stat": 1,
        "ver": "0.0.0.7",
    }


# ============================================================================
# === Mock object factory helpers ===
# ============================================================================


def create_mock_oapi_client(*, spec=None):
    """
    创建正确配置的OAPI客户端mock，区分同步和异步方法。
    """
    from unittest.mock import AsyncMock, MagicMock
    from .constants import DEFAULT_TEST_VALUES

    # 创建带有spec的mock客户端
    mock_client = MagicMock(spec=spec) if spec else MagicMock()

    # 异步方法使用AsyncMock
    mock_client.async_refresh_token = AsyncMock()
    mock_client.async_get_all_devices = AsyncMock()
    mock_client.login_async = AsyncMock()
    mock_client.async_get_scene_list = AsyncMock(return_value=[])

    # 同步方法使用普通Mock（返回值）
    mock_client.get_wss_url = MagicMock(return_value=DEFAULT_TEST_VALUES["wss_url"])
    mock_client.generate_wss_auth = MagicMock(
        return_value=DEFAULT_TEST_VALUES["wss_auth"]
    )

    # 设置默认的成功响应
    mock_client.async_refresh_token.return_value = {
        "usertoken": DEFAULT_TEST_VALUES["usertoken"],
        "expiredtime": 9999999999,
    }
    mock_client.async_get_all_devices.return_value = []
    mock_client.login_async.return_value = {
        "usertoken": DEFAULT_TEST_VALUES["usertoken"],
        "userid": DEFAULT_TEST_VALUES["userid"],
        "region": DEFAULT_TEST_VALUES["region"],
    }

    # 为测试兼容性添加_mock_*属性别名
    mock_client._mock_get_all_devices = mock_client.async_get_all_devices
    mock_client._mock_refresh_token = mock_client.async_refresh_token

    return mock_client


def create_mock_config_data() -> Dict[str, Any]:
    """
    创建标准的模拟配置数据。
    """
    from homeassistant import config_entries
    from homeassistant.const import CONF_REGION, CONF_TYPE
    from custom_components.lifesmart.core.const import (
        CONF_LIFESMART_APPKEY,
        CONF_LIFESMART_APPTOKEN,
        CONF_LIFESMART_USERID,
        CONF_LIFESMART_USERTOKEN,
    )
    from .constants import DEFAULT_TEST_VALUES

    return {
        CONF_TYPE: config_entries.CONN_CLASS_CLOUD_PUSH,
        CONF_LIFESMART_APPKEY: DEFAULT_TEST_VALUES["appkey"],
        CONF_LIFESMART_APPTOKEN: DEFAULT_TEST_VALUES["apptoken"],
        CONF_LIFESMART_USERID: DEFAULT_TEST_VALUES["userid"],
        CONF_LIFESMART_USERTOKEN: DEFAULT_TEST_VALUES["usertoken"],
        CONF_REGION: DEFAULT_TEST_VALUES["region"],
    }


def create_mock_oapi_client_with_devices(devices_list: List[Dict[str, Any]] = None):
    """
    创建带有预配置设备列表的OAPI客户端mock。
    """
    mock_client = create_mock_oapi_client()

    if devices_list is None:
        devices_list = []

    mock_client.async_get_all_devices.return_value = devices_list
    return mock_client


def create_mock_failed_oapi_client():
    """
    创建模拟失败场景的OAPI客户端mock。
    """
    mock_client = create_mock_oapi_client()

    # 设置失败响应
    mock_client.async_refresh_token.return_value = False
    mock_client.login_async.return_value = False
    mock_client.async_get_all_devices.side_effect = Exception("Connection failed")

    return mock_client


# ============================================================================
# === Gen2-only explicit test device helpers ===
# ============================================================================


def _device(me: str, devtype: str, name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Create a deterministic Gen2 test device payload."""
    return {
        "agt": get_hub_id(0),
        "me": me,
        "devtype": devtype,
        "name": name,
        "data": data,
        "stat": 1,
        "ver": "0.0.0.7",
    }


GEN2_DEVICE_FACTORIES = {
    "SL_OL": create_smart_plug,
    "SL_OL_3C": create_smart_plug_3c,
    "SL_OL_DE": create_smart_plug_de,
    "SL_OL_UK": create_smart_plug_uk,
    "SL_OL_UL": create_smart_plug_ul,
    "OD_WE_OT1": create_outdoor_plug_ot1,
    "SL_OE_3C": create_power_meter_plug,
    "SL_OE_DE": create_power_meter_plug_de,
    "SL_OE_W": create_power_meter_plug_w,
    "SL_SF_RC": create_switch_sf_rc,
    "SL_SW_RC": create_switch_sw_rc,
    "SL_SW_IF3": create_switch_if3,
    "SL_SF_IF3": create_switch_sf_if3,
    "SL_SW_CP3": create_switch_cp3,
    "SL_SW_RC3": create_switch_rc3,
    "SL_SW_IF2": create_switch_if2,
    "SL_SF_IF2": create_switch_sf_if2,
    "SL_SW_CP2": create_switch_cp2,
    "SL_SW_FE2": create_switch_fe2,
    "SL_SW_RC2": create_switch_rc2,
    "SL_SW_IF1": create_switch_if1,
    "SL_SF_IF1": create_switch_sf_if1,
    "SL_SW_CP1": create_switch_cp1,
    "SL_SW_FE1": create_switch_fe1,
    "SL_OL_W": create_switch_ol_w,
    "SL_SW_RC1": create_switch_rc1,
    "SL_LI_WW": create_dimmer_light,
    "SL_CT_RGBW": create_rgbw_light,
    "SL_LI_RGBW": lambda: _device(
        "single_io_rgbw_single_test",
        "SL_LI_RGBW",
        "Single IO RGBW Single Test",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0080},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    ),
    "SL_SC_RGB": create_mock_device_single_io_rgb_light,
    "SL_SPOT": create_mock_device_spot_rgb_light,
    "OD_WE_QUAN": lambda: _device(
        "quantum_light",
        "OD_WE_QUAN",
        "Quantum Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 100},
            "P2": {"type": CMD_TYPE_ON, "val": 0x00FF0000},
        },
    ),
    "SL_LI_GD1": lambda: _device(
        "wall_dimmer_light",
        "SL_LI_GD1",
        "Wall Dimmer Light",
        {"P1": {"type": CMD_TYPE_ON, "val": 100}, "P2": {"val": 0}, "P3": {"val": 100}},
    ),
    "SL_LI_UG1": lambda: _device(
        "outdoor_light",
        "SL_LI_UG1",
        "Outdoor Light",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 100 << 24},
            "P2": {"val": 100},
            "P3": {"val": 0},
            "P4": {"v": 100, "val": 100},
        },
    ),
    "MSL_IRCTL": lambda: _device(
        "spot_rgbw_light",
        "MSL_IRCTL",
        "Spot RGBW Light",
        {
            "RGBW": {"type": CMD_TYPE_ON, "val": 0x00FF0080},
            "DYN": {"type": CMD_TYPE_OFF, "val": 0},
        },
    ),
    "SL_SC_THL": create_environment_sensor,
    "SL_SC_G": create_door_sensor,
    "SL_SC_MHW": lambda: _device(
        "SL_SC_MHW", "SL_SC_MHW", "Motion Sensor", {"M": {"val": 1}, "V": {"val": 82}}
    ),
    "SL_SC_WA": lambda: _device(
        "SL_SC_WA",
        "SL_SC_WA",
        "Water Leak Sensor",
        {"WA": {"val": 1}, "V": {"val": 78}},
    ),
    "SL_LK_LS": create_smart_lock,
    "SL_SC_BB": lambda: _device(
        "SL_SC_BB",
        "SL_SC_BB",
        "Button Switch",
        {"B": {"type": 1, "val": 1}, "V": {"val": 95, "v": 80}},
    ),
    "SL_P_B": lambda: _device(
        "SL_P_B", "SL_P_B", "Button", {"B": {"val": 1}, "V": {"val": 95}}
    ),
    "SL_DOOYA": create_curtain_motor,
    "SL_ETDOOR": lambda: _device(
        "SL_ETDOOR",
        "SL_ETDOOR",
        "Garage Door",
        {
            # 规格 PDF 第 69 页：P1 灯光、P2 车库门状态、P3 车库门控制
            "P1": {"type": CMD_TYPE_OFF, "val": 0},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_SET_CONFIG, "val": 0},
        },
    ),
    "SL_SW_WIN": lambda: _device(
        "SL_SW_WIN", "SL_SW_WIN", "Generic Cover", {"P1": {"val": 50}}
    ),
    "SL_NATURE": create_thermostat_panel,
    "V_AIR_P": lambda: _device(
        "V_AIR_P",
        "V_AIR_P",
        "Central Air Board",
        {
            "O": {"type": CMD_TYPE_ON, "val": 1},
            "MODE": {"val": 4},
            "F": {"val": 45},
            "T": {"v": 23.5, "val": 235},
            "tT": {"v": 24.0, "val": 240},
        },
    ),
    "SL_CP_DN": lambda: _device(
        "SL_CP_DN",
        "SL_CP_DN",
        "Floor Heat",
        {
            "P1": {"type": CMD_TYPE_ON, "val": (1 << 31) | 1},
            "P2": {"val": 1},
            "P3": {"v": 23.0, "val": 230},
            "P4": {"v": 21.5, "val": 215},
        },
    ),
    "SL_CP_AIR": lambda: create_mock_device_climate_fancoil(),
    "SL_P": lambda: _device(
        "SL_P",
        "SL_P",
        "Generic P Switch",
        {
            # Gen2 SL_P mode selector: (P1 >> 24) & 0xe in [8, 10] means switch mode.
            "P1": {"type": CMD_TYPE_ON, "val": 8 << 24},
            "P2": {"type": CMD_TYPE_ON, "val": 1},
            "P3": {"type": CMD_TYPE_OFF, "val": 0},
            "P4": {"type": CMD_TYPE_ON, "val": 1},
        },
    ),
    "SL_P_SW": lambda: _device(
        "SL_P_SW",
        "SL_P_SW",
        "Nine Switch",
        {
            "P1": {"type": CMD_TYPE_ON, "val": 1},
            "P2": {"type": CMD_TYPE_OFF, "val": 0},
            "P3": {"type": CMD_TYPE_ON, "val": 1},
            "P4": {"type": CMD_TYPE_OFF, "val": 0},
            "P5": {"type": CMD_TYPE_ON, "val": 1},
            "P6": {"type": CMD_TYPE_OFF, "val": 0},
            "P7": {"type": CMD_TYPE_ON, "val": 1},
            "P8": {"type": CMD_TYPE_OFF, "val": 0},
            "P9": {"type": CMD_TYPE_ON, "val": 1},
        },
    ),
}

# Explicit factory aliases. Alias keys must be real DEVICE_SPECS_DATA keys and
# must point to factories that return the real target devtype. Keep empty unless
# a documented production alias exists; do not use this to hide fixture drift.
GEN2_FACTORY_ALIASES: Dict[str, str] = {}


def create_gen2_devices(gen2_keys: List[str]) -> List[Dict[str, Any]]:
    """Create direct Gen2/current device dicts for explicit test devtype keys."""
    seen: Dict[str, int] = {}
    devices: List[Dict[str, Any]] = []
    for gen2_key in gen2_keys:
        occurrence = seen.get(gen2_key, 0)
        seen[gen2_key] = occurrence + 1
        device = GEN2_DEVICE_FACTORIES[gen2_key]()
        if occurrence:
            device = _with_distinct_identity(device, occurrence + 1)
        devices.append(device)
    return devices


def _with_distinct_identity(device: Dict[str, Any], ordinal: int) -> Dict[str, Any]:
    """Return a current-spec Gen2 fixture instance with distinct HA identity.

    The first fixture instance remains byte-for-byte as defined by its factory.
    Repeated instances keep the same official devtype/fullCls and IO payload, but
    receive a unique current device id/name so Home Assistant does not collapse
    them as duplicate entities during focused platform tests.
    """
    distinct = deepcopy(device)
    if "me" not in distinct or "name" not in distinct:
        raise KeyError(
            "_with_distinct_identity 需要完整 fixture 的 me/name 字段；"
            "不能默认从 devtype/device 派生身份以掩盖残缺 fixture。"
        )
    base_me = distinct["me"]
    base_name = distinct["name"]
    distinct["me"] = f"{base_me}_{ordinal}"
    distinct["name"] = f"{base_name} {ordinal}"
    return distinct


def create_mock_device_climate_fancoil() -> Dict[str, Any]:
    from .constants import SPECIALIZED_TEST_DEVICE_IDS

    device_ids = SPECIALIZED_TEST_DEVICE_IDS["climate_fancoil"]
    return _device(
        device_ids["me"],
        "SL_CP_AIR",
        "Fan Coil Thermostat",
        {
            "P1": {"type": CMD_TYPE_ON, "val": (1 << 15) | (1 << 13)},
            "P4": {"v": 25.0, "val": 250},
            "P5": {"v": 23.5, "val": 235},
        },
    )


def create_traditional_switch_devices() -> List[Dict[str, Any]]:
    return [create_switch_if3()]


def create_advanced_switch_devices() -> List[Dict[str, Any]]:
    return [_with_distinct_identity(create_switch_if3(), 2)]


def create_smart_plug_devices() -> List[Dict[str, Any]]:
    return [create_smart_plug()]


def create_power_meter_plug_devices() -> List[Dict[str, Any]]:
    return [create_power_meter_plug()]


def create_dimmer_light_devices() -> List[Dict[str, Any]]:
    return [create_dimmer_light()]


def create_rgbw_light_devices() -> List[Dict[str, Any]]:
    return [create_rgbw_light()]


def create_quantum_light_devices() -> List[Dict[str, Any]]:
    return [GEN2_DEVICE_FACTORIES["OD_WE_QUAN"]()]


def create_environment_sensor_devices() -> List[Dict[str, Any]]:
    return [create_environment_sensor()]


def create_gas_sensor_devices() -> List[Dict[str, Any]]:
    return [
        _device(
            "gas_sensor",
            "SL_SC_CP",
            "Gas Sensor",
            {
                "P1": {"v": 100, "val": 100},
                "P2": {"val": 100},
                "P3": {"type": CMD_TYPE_OFF, "val": 0},
            },
        )
    ]


def create_specialized_sensor_devices() -> List[Dict[str, Any]]:
    return [
        _device(
            "co2_tvoc_sensor",
            "SL_SC_CQ",
            "CO2 TVOC Sensor",
            {
                "P1": {"v": 23.5, "val": 235},
                "P2": {"v": 65.2, "val": 652},
                "P3": {"v": 800, "val": 800},
                "P4": {"v": 0.3, "val": 3},
                "P5": {"v": 85, "val": 85},
                "P6": {"v": 5, "val": 5},
            },
        )
    ]


def create_air_purifier_devices() -> List[Dict[str, Any]]:
    return [_device("air_purifier", "SL_P_A", "Air Purifier", {"P1": {"val": 1}})]


def create_virtual_test_devices() -> List[Dict[str, Any]]:
    return [_device("virtual_test", "SL_SCENE", "Virtual Test Device", {})]


def create_mock_config_data_with_validation() -> Dict[str, Any]:
    """Return the standard mock config data used by integration tests."""
    return create_mock_config_data()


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
