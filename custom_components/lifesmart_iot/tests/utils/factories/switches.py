"""§2.2 Traditional, Star, Nature, Cube and dimmer switch test device factories."""

from typing import Any, Dict

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_SET_RAW_ON,
)
from ..helpers import get_hub_id
from ._base import _device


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
