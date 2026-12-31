"""§2.3 Curtain, §2.4 Light, §2.5 Spot and §2.11 Garage door test device factories."""

from typing import Any, Dict

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
    CMD_TYPE_SET_CONFIG,
)
from ..helpers import get_hub_id
from ._base import _device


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
