"""§2.1 Outlet / smart plug test device factories."""

from typing import Any, Dict

from custom_components.lifesmart_iot.core.const import (
    CMD_TYPE_ON,
    CMD_TYPE_OFF,
)
from ..helpers import get_hub_id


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
