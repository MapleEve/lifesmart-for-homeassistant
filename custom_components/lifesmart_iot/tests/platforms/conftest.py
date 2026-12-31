"""Platform-specific pytest fixtures for LifeSmart tests/platforms/."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.lifesmart_iot.core.resolver import get_device_resolver
from ..conftest import _setup_integration_platform_generic


@pytest.fixture
def mock_light_devices_only():
    """
    创建仅包含灯光设备的模拟数据列表。
    使用create_gen2_devices来测试分类功能。
    """
    from ..utils.typed_factories import create_gen2_devices

    devices = create_gen2_devices(
        [
            "SL_LI_WW",
            "SL_LI_WW",
            "SL_CT_RGBW",
            "SL_SC_RGB",
            "SL_SPOT",
            "MSL_IRCTL",
            "OD_WE_QUAN",
            "SL_LI_GD1",
            "SL_LI_UG1",
            "SL_LI_RGBW",
        ]
    )
    # Keep current Gen2 devtypes/IO shapes while preserving stable fixture names
    # used by the light focused tests.
    devices[0]["name"] = "White Light Bulb"
    devices[1]["name"] = "Smart Bulb Cool Warm"
    return devices


@pytest.fixture
def mock_binary_sensor_devices_only():
    """
    创建仅包含二元传感器设备的模拟数据列表。
    使用create_gen2_devices来专门测试binary_sensor平台功能。
    """
    from ..utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_SC_G"])


@pytest.fixture
def mock_switch_devices_only():
    """
    创建仅包含开关设备的模拟数据列表。
    使用create_gen2_devices来优化开关平台测试的数据加载。
    包含传统开关、高级开关和插座设备（插座在switch平台中）。
    """
    from ..utils.typed_factories import create_gen2_devices, create_nature_switch_panel

    return create_gen2_devices(
        [
            "SL_SW_IF3",
            "SL_SW_IF3",
            "SL_OL",
            "SL_OE_3C",
            "SL_P",
            "SL_P_SW",
        ]
    ) + [create_nature_switch_panel()]


@pytest.fixture
def mock_outlet_devices_2_1():
    """
    创建规格基线 2.1 插座系列 9 个型号各一台的模拟数据列表。
    按规格基线章节顺序：2.1.1 传统插座系列、2.1.2 计量插座系列。
    """
    from ..utils.typed_factories import create_gen2_devices

    return create_gen2_devices(
        [
            "SL_OL",
            "SL_OL_3C",
            "SL_OL_DE",
            "SL_OL_UK",
            "SL_OL_UL",
            "OD_WE_OT1",
            "SL_OE_3C",
            "SL_OE_DE",
            "SL_OE_W",
        ]
    )


@pytest.fixture
def mock_switch_devices_2_2_1():
    """
    创建规格基线 2.2.1 传统开关系列 17 个型号各一台的模拟数据列表。
    按规格基线表内顺序：子表 A、B、C、D。
    """
    from ..utils.typed_factories import create_gen2_devices

    return create_gen2_devices(
        [
            "SL_SF_RC",
            "SL_SW_RC",
            "SL_SW_IF3",
            "SL_SF_IF3",
            "SL_SW_CP3",
            "SL_SW_RC3",
            "SL_SW_IF2",
            "SL_SF_IF2",
            "SL_SW_CP2",
            "SL_SW_FE2",
            "SL_SW_RC2",
            "SL_SW_IF1",
            "SL_SF_IF1",
            "SL_SW_CP1",
            "SL_SW_FE1",
            "SL_OL_W",
            "SL_SW_RC1",
        ]
    )


@pytest.fixture
def mock_switch_if_version_devices_2_2_1():
    """
    创建 SL_SW_IF3、SL_SW_IF2、SL_SW_IF1 的版本变体模拟数据列表，共 12 台。

    每个码 4 台：base（删除 fullCls）、V2、V3、V4（fullCls 为 `<码>_Vn`）。
    设备取自对应工厂的深拷贝，只改 me（加 `_base`/`_v2`/`_v3`/`_v4` 后缀）
    与 fullCls，IO 数据不变。
    """
    from copy import deepcopy

    from ..utils.typed_factories import GEN2_DEVICE_FACTORIES

    devices = []
    for devtype in ("SL_SW_IF3", "SL_SW_IF2", "SL_SW_IF1"):
        factory_device = GEN2_DEVICE_FACTORIES[devtype]()
        for variant in ("base", "V2", "V3", "V4"):
            device = deepcopy(factory_device)
            device["me"] = f"{factory_device['me']}_{variant.lower()}"
            if variant == "base":
                device.pop("fullCls", None)
            else:
                device["fullCls"] = f"{devtype}_{variant}"
            devices.append(device)
    return devices


@pytest.fixture
def mock_switch_devices_2_2_2_to_2_2_7():
    """
    创建规格基线 2.2.2–2.2.7 的 15 个型号各一台的模拟数据列表（每次返回新列表）。

    按规格基线章节顺序：2.2.2 恒星/辰星开关与伴侣、2.2.3 开关控制器、
    2.2.4 随心开关、2.2.5 动态调光开关（V1）、2.2.6 奇点开关模块、
    2.2.7 随心按键。SL_P_SW、SL_SC_BB 取 GEN2_DEVICE_FACTORIES，其余取 B3 命名工厂。
    """
    from ..utils.typed_factories import (
        GEN2_DEVICE_FACTORIES,
        create_switch_dm1_v1,
        create_switch_mc_nd1,
        create_switch_mc_nd2,
        create_switch_mc_nd3,
        create_switch_mj1,
        create_switch_mj2,
        create_switch_mj3,
        create_switch_nd1,
        create_switch_nd2,
        create_switch_nd3,
        create_switch_s,
        create_switch_sc_bb_v2,
        create_switch_spwm,
    )

    return [
        create_switch_nd3(),
        create_switch_mc_nd3(),
        create_switch_nd2(),
        create_switch_mc_nd2(),
        create_switch_nd1(),
        create_switch_mc_nd1(),
        create_switch_s(),
        create_switch_spwm(),
        GEN2_DEVICE_FACTORIES["SL_P_SW"](),
        GEN2_DEVICE_FACTORIES["SL_SC_BB"](),
        create_switch_dm1_v1(),
        create_switch_mj3(),
        create_switch_mj2(),
        create_switch_mj1(),
        create_switch_sc_bb_v2(),
    ]


@pytest.fixture
def mock_switch_version_devices_2_2_2_to_2_2_7():
    """
    创建 2.2.2–2.2.7 的版本变体模拟数据列表，共 23 台。

    SL_SW_ND1/2/3 各 base、V2、V3、V4（12 台），SL_MC_ND1/2/3 各 base、V2、V4
    （9 台），SL_SW_DM1 的 V1、V2（2 台）。设备取自对应工厂，只改 me（加
    `_base`/`_v1`/`_v2`/`_v3`/`_v4` 后缀）与 fullCls：base 不带 fullCls，
    版本变体的 fullCls 为 `<码>_Vn`，IO 数据不变。
    """
    from copy import deepcopy

    from ..utils.typed_factories import (
        create_switch_dm1_v1,
        create_switch_mc_nd1,
        create_switch_mc_nd2,
        create_switch_mc_nd3,
        create_switch_nd1,
        create_switch_nd2,
        create_switch_nd3,
    )

    variant_plan = (
        (create_switch_nd1, ("base", "V2", "V3", "V4")),
        (create_switch_nd2, ("base", "V2", "V3", "V4")),
        (create_switch_nd3, ("base", "V2", "V3", "V4")),
        (create_switch_mc_nd1, ("base", "V2", "V4")),
        (create_switch_mc_nd2, ("base", "V2", "V4")),
        (create_switch_mc_nd3, ("base", "V2", "V4")),
        (create_switch_dm1_v1, ("V1", "V2")),
    )
    devices = []
    for factory, variants in variant_plan:
        factory_device = factory()
        devtype = factory_device["devtype"]
        for variant in variants:
            device = deepcopy(factory_device)
            device["me"] = f"{factory_device['me']}_{variant.lower()}"
            if variant == "base":
                device.pop("fullCls", None)
            else:
                device["fullCls"] = f"{devtype}_{variant}"
            devices.append(device)
    return devices


@pytest.fixture
def mock_switch_devices_2_2_8_to_2_2_14():
    """
    创建规格基线 2.2.8、2.2.11、2.2.12、2.2.14 的 8 个型号各一台模拟数据列表。

    按规格基线章节顺序：2.2.8 星玉开关 SL_SW_NS3/NS2/NS1、2.2.11 极星开关
    （120零火版）SL_SW_BS3/BS2/BS1、2.2.12 星玉调光开关（0-10V）SL_SW_WW、
    2.2.14 星玉情景面板 SL_SW_NS6。全部取 B4 命名工厂，每次返回新列表。
    """
    from ..utils.typed_factories import (
        create_switch_bs1,
        create_switch_bs2,
        create_switch_bs3,
        create_switch_ns1,
        create_switch_ns2,
        create_switch_ns3,
        create_switch_ns6,
        create_switch_ww,
    )

    return [
        create_switch_ns3(),
        create_switch_ns2(),
        create_switch_ns1(),
        create_switch_bs3(),
        create_switch_bs2(),
        create_switch_bs1(),
        create_switch_ww(),
        create_switch_ns6(),
    ]


@pytest.fixture
def mock_switch_version_devices_2_2_8_to_2_2_14():
    """
    创建 2.2.12 SL_SW_WW 的版本变体模拟数据列表，共 2 台。

    base（删除 fullCls）与 V1（fullCls 为 SL_SW_WW_V1）。设备取自工厂的深拷贝，
    只改 me（加 `_base`/`_v1` 后缀）与 fullCls，IO 数据不变。
    """
    from copy import deepcopy

    from ..utils.typed_factories import create_switch_ww

    factory_device = create_switch_ww()
    devices = []
    for variant in ("base", "V1"):
        device = deepcopy(factory_device)
        device["me"] = f"{factory_device['me']}_{variant.lower()}"
        if variant == "base":
            device.pop("fullCls", None)
        else:
            device["fullCls"] = f"{factory_device['devtype']}_{variant}"
        devices.append(device)
    return devices


@pytest.fixture
def mock_curtain_devices_2_3():
    """
    创建规格基线 2.3 窗帘控制系列 5 个型号各一台的模拟数据列表（每次返回新列表）。

    按规格基线章节顺序：2.3.1 窗帘控制开关 SL_SW_WIN/SL_CN_IF/SL_CN_FE、
    2.3.2 DOOYA 窗帘电机 SL_DOOYA、2.3.3 智界窗帘电机智控器 SL_P_V2。
    全部取 B5 命名工厂。
    """
    from ..utils.typed_factories import (
        create_curtain_cn_fe,
        create_curtain_cn_if,
        create_curtain_dooya,
        create_curtain_p_v2,
        create_curtain_sw_win,
    )

    return [
        create_curtain_sw_win(),
        create_curtain_cn_if(),
        create_curtain_cn_fe(),
        create_curtain_dooya(),
        create_curtain_p_v2(),
    ]


@pytest.fixture
def mock_curtain_version_devices_2_3():
    """
    创建 2.3.2 SL_DOOYA 的版本变体模拟数据列表，共 9 台。

    base（无 fullCls）与 V2–V9（fullCls 为 SL_DOOYA_V2–SL_DOOYA_V9）。设备取自
    工厂的深拷贝，只改 me（加 `_base`/`_v2`…`_v9` 后缀）与 fullCls，IO 数据不变。
    """
    from copy import deepcopy

    from ..utils.typed_factories import create_curtain_dooya

    factory_device = create_curtain_dooya()
    devices = []
    for variant in ("base", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9"):
        device = deepcopy(factory_device)
        device["me"] = f"{factory_device['me']}_{variant.lower()}"
        if variant == "base":
            device.pop("fullCls", None)
        else:
            device["fullCls"] = f"{factory_device['devtype']}_{variant}"
        devices.append(device)
    return devices


@pytest.fixture
def mock_light_spot_devices_2_4_to_2_5():
    """
    创建规格基线 2.4 灯光系列与 2.5 超级碗系列 12 个型号各一台的模拟数据列表
    （每次返回新列表）。

    按规格基线章节顺序：2.4.1 SL_CT_RGBW/SL_LI_RGBW/SL_SC_RGB、2.4.2 OD_WE_QUAN、
    2.4.3 SL_LI_WW、2.4.4 SL_LI_GD1、2.4.5 SL_LI_UG1、2.5 MSL_IRCTL/OD_WE_IRCTL/
    SL_SPOT/SL_LI_IR/SL_P_IR。全部取 B6 命名工厂。
    """
    from ..utils.typed_factories import (
        create_light_ct_rgbw,
        create_light_li_gd1,
        create_light_li_rgbw,
        create_light_li_ug1,
        create_light_li_ww,
        create_light_quantum,
        create_light_sc_rgb,
        create_spot_msl_irctl,
        create_spot_od_we_irctl,
        create_spot_sl_li_ir,
        create_spot_sl_p_ir,
        create_spot_sl_spot,
    )

    return [
        create_light_ct_rgbw(),
        create_light_li_rgbw(),
        create_light_sc_rgb(),
        create_light_quantum(),
        create_light_li_ww(),
        create_light_li_gd1(),
        create_light_li_ug1(),
        create_spot_msl_irctl(),
        create_spot_od_we_irctl(),
        create_spot_sl_spot(),
        create_spot_sl_li_ir(),
        create_spot_sl_p_ir(),
    ]


@pytest.fixture
def mock_light_version_devices_2_4_3():
    """
    创建 2.4.3 SL_LI_WW 的版本变体模拟数据列表，共 2 台。

    V1（fullCls 为 SL_LI_WW_V1）与 V2（fullCls 为 SL_LI_WW_V2）。设备取自工厂的
    深拷贝，只改 me（加 `_v1`/`_v2` 后缀）与 fullCls，IO 数据不变。
    """
    from copy import deepcopy

    from ..utils.typed_factories import create_light_li_ww

    factory_device = create_light_li_ww()
    devices = []
    for variant in ("V1", "V2"):
        device = deepcopy(factory_device)
        device["me"] = f"{factory_device['me']}_{variant.lower()}"
        device["fullCls"] = f"{factory_device['devtype']}_{variant}"
        devices.append(device)
    return devices


@pytest.fixture
def mock_sensor_devices_2_6_1_to_2_6_6():
    """
    创建规格基线 2.6.1–2.6.6 感应器系列 12 个型号各一台的模拟数据列表
    （每次返回新列表，12 个型号均无版本变体）。

    按规格基线章节顺序：2.6.1 SL_SC_G/SL_SC_BG/SL_SC_GS、2.6.2 SL_SC_MHW/SL_SC_BM/
    SL_SC_CM/SL_BP_MZ、2.6.3 SL_SC_THL/SL_SC_BE、2.6.4 SL_SC_WA、2.6.5 SL_SC_CH、
    2.6.6 SL_SC_CP。全部取 B7 命名工厂。
    """
    from ..utils.typed_factories import (
        create_sensor_bp_mz,
        create_sensor_sc_be,
        create_sensor_sc_bg,
        create_sensor_sc_bm,
        create_sensor_sc_ch,
        create_sensor_sc_cm,
        create_sensor_sc_cp,
        create_sensor_sc_g,
        create_sensor_sc_gs,
        create_sensor_sc_mhw,
        create_sensor_sc_thl,
        create_sensor_sc_wa,
    )

    return [
        create_sensor_sc_g(),
        create_sensor_sc_bg(),
        create_sensor_sc_gs(),
        create_sensor_sc_mhw(),
        create_sensor_sc_bm(),
        create_sensor_sc_cm(),
        create_sensor_bp_mz(),
        create_sensor_sc_thl(),
        create_sensor_sc_be(),
        create_sensor_sc_wa(),
        create_sensor_sc_ch(),
        create_sensor_sc_cp(),
    ]


@pytest.fixture
def mock_sensor_devices_2_6_7_to_2_7():
    """
    创建规格基线 2.6.7–2.6.16 与 2.7 的 11 个型号各一台的模拟数据列表
    （每次返回新列表，11 个型号均无版本变体）。

    按规格基线章节顺序：2.6.7 SL_SC_CQ、2.6.8 ELIQ_EM、2.6.9 SL_P_A、2.6.10
    SL_SC_CA、2.6.11 SL_P_RM、2.6.12 SL_DF_GG、2.6.13 SL_DF_MM、2.6.14 SL_DF_SR、
    2.6.15 SL_DF_BB、2.6.16 SL_SC_CN、2.7 OD_MFRESH_M8088。全部取 B8 命名工厂。
    """
    from ..utils.typed_factories import (
        create_air_purifier_mfresh,
        create_sensor_df_bb,
        create_sensor_df_gg,
        create_sensor_df_mm,
        create_sensor_df_sr,
        create_sensor_eliq_em,
        create_sensor_p_a,
        create_sensor_p_rm,
        create_sensor_sc_ca,
        create_sensor_sc_cn,
        create_sensor_sc_cq,
    )

    return [
        create_sensor_sc_cq(),
        create_sensor_eliq_em(),
        create_sensor_p_a(),
        create_sensor_sc_ca(),
        create_sensor_p_rm(),
        create_sensor_df_gg(),
        create_sensor_df_mm(),
        create_sensor_df_sr(),
        create_sensor_df_bb(),
        create_sensor_sc_cn(),
        create_air_purifier_mfresh(),
    ]


@pytest.fixture
def ls_lock_platform(monkeypatch):
    """给 SL_LK_LS 临时挂上 lock 平台配置。

    PDF p50 写明 EVTLO 只读，现行规格没有型号使用 lock 平台；平台代码保留，
    它的行为用这份配置覆盖。
    """
    platforms = get_device_resolver().configs["SL_LK_LS"]["platforms"]
    monkeypatch.setitem(
        platforms,
        "lock",
        {
            "EVTLO": {
                "description": "door_lock_status",
                "data_type": "door_lock",
                "processor_type": "type_bit_0_switch",
            }
        },
    )


@pytest.fixture
def mock_lock_devices_2_8():
    """
    创建规格基线 2.8.1 与 2.8.2 的 7 个门锁型号各一台的模拟数据列表
    （每次返回新列表，7 个型号均无版本变体）。

    按规格基线章节顺序：2.8.1 SL_LK_LS、SL_LK_GTM、SL_LK_AG、SL_LK_SG、SL_LK_YL，
    2.8.2 SL_LK_TY、SL_LK_DJ。全部取 B9 命名工厂。
    """
    from ..utils.typed_factories import (
        create_lock_sl_lk_ag,
        create_lock_sl_lk_dj,
        create_lock_sl_lk_gtm,
        create_lock_sl_lk_ls,
        create_lock_sl_lk_sg,
        create_lock_sl_lk_ty,
        create_lock_sl_lk_yl,
    )

    return [
        create_lock_sl_lk_ls(),
        create_lock_sl_lk_gtm(),
        create_lock_sl_lk_ag(),
        create_lock_sl_lk_sg(),
        create_lock_sl_lk_yl(),
        create_lock_sl_lk_ty(),
        create_lock_sl_lk_dj(),
    ]


@pytest.fixture
def mock_thermostat_devices_2_9():
    """
    创建规格基线 2.9 的 8 个温控器型号各一台的模拟数据列表
    （每次返回新列表，8 个型号均无版本变体）。

    按规格基线章节顺序：2.9.1 V_AIR_P、2.9.2 SL_TR_ACIPM、2.9.3 SL_CP_DN、
    2.9.4 SL_CP_AIR、2.9.5 SL_UACCB、2.9.6 SL_CP_VL、2.9.7 V_FRESH_P、
    2.9.8 SL_DN。全部取 B10 命名工厂。
    """
    from ..utils.typed_factories import (
        create_thermostat_sl_cp_air,
        create_thermostat_sl_cp_dn,
        create_thermostat_sl_cp_vl,
        create_thermostat_sl_dn,
        create_thermostat_sl_tr_acipm,
        create_thermostat_sl_uaccb,
        create_thermostat_v_air_p,
        create_thermostat_v_fresh_p,
    )

    return [
        create_thermostat_v_air_p(),
        create_thermostat_sl_tr_acipm(),
        create_thermostat_sl_cp_dn(),
        create_thermostat_sl_cp_air(),
        create_thermostat_sl_uaccb(),
        create_thermostat_sl_cp_vl(),
        create_thermostat_v_fresh_p(),
        create_thermostat_sl_dn(),
    ]


@pytest.fixture
async def setup_integration_light_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_light_devices_only: list,
):
    """
    专用的 setup fixture，仅加载灯光设备进行灯光平台测试。

    这个优化版本只加载灯光相关设备，减少测试加载开销，
    提高灯光平台测试的执行效率。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_light_devices_only,
        "light",
    ):
        yield result


@pytest.fixture
async def setup_integration(setup_integration_light_only):
    """Backward-compatible light platform setup fixture alias."""
    yield setup_integration_light_only


@pytest.fixture
async def setup_integration_sensor_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_sensor_devices_only: list,
):
    """
    专用的 setup fixture，仅加载传感器设备进行传感器平台测试。

    这个优化版本只加载传感器相关设备，减少测试加载开销，
    提高传感器平台测试的执行效率。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_sensor_devices_only,
        "sensor",
    ):
        yield result


@pytest.fixture
async def setup_integration_binary_sensor_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_binary_sensor_devices_only: list,
):
    """
    专用的 setup fixture，仅加载二元传感器设备进行binary_sensor平台测试。

    这个优化版本只加载二元传感器相关设备，减少测试加载开销，
    提高binary_sensor平台测试的执行效率。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_binary_sensor_devices_only,
        "SL_SC_G",
    ):
        yield result


@pytest.fixture
async def setup_integration_switch_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_devices_only: list,
):
    """
    专用的 setup fixture，仅加载开关设备进行开关平台测试。

    这个优化版本只加载开关相关设备，减少测试加载开销，
    提高开关平台测试的执行效率。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_devices_only,
        "switch",
    ):
        yield result


@pytest.fixture
async def setup_integration_outlets_2_1(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_outlet_devices_2_1: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.1 插座系列 9 个型号各一台。

    用于逐 IO 验证 2.1.1 传统插座系列与 2.1.2 计量插座系列的
    switch、sensor、number 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_outlet_devices_2_1,
        "outlets_2_1",
    ):
        yield result


@pytest.fixture
async def setup_integration_switches_2_2_1(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_devices_2_2_1: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.2.1 传统开关系列 17 个型号各一台。

    用于逐 IO 验证 L 口开关（switch）与 dark*/bright* 指示灯（light）实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_devices_2_2_1,
        "switches_2_2_1",
    ):
        yield result


@pytest.fixture
async def setup_integration_switches_2_2_1_versions(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_if_version_devices_2_2_1: list,
):
    """
    专用的 setup fixture，仅加载 SL_SW_IF3/IF2/IF1 的 12 台版本变体。

    用于验证版本变体的实体集合、unique_id 与设备注册表 model。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_if_version_devices_2_2_1,
        "switches_2_2_1_versions",
    ):
        yield result


@pytest.fixture
async def setup_integration_switches_2_2_2_to_2_2_7(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_devices_2_2_2_to_2_2_7: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.2.2–2.2.7 的 15 个型号各一台。

    用于逐 IO 验证恒星/辰星开关、开关控制器、随心开关、动态调光开关、
    奇点开关模块与随心按键的各平台实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_devices_2_2_2_to_2_2_7,
        "switches_2_2_2_to_2_2_7",
    ):
        yield result


@pytest.fixture
async def setup_integration_switches_2_2_2_to_2_2_7_versions(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_version_devices_2_2_2_to_2_2_7: list,
):
    """
    专用的 setup fixture，仅加载 2.2.2–2.2.7 的 23 台版本变体。

    用于验证版本变体的实体集合、设备注册表 model 与解析后的名称。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_version_devices_2_2_2_to_2_2_7,
        "switches_2_2_2_to_2_2_7_versions",
    ):
        yield result


@pytest.fixture
async def setup_integration_switches_2_2_8_to_2_2_14(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_devices_2_2_8_to_2_2_14: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.2.8、2.2.11、2.2.12、2.2.14 的 8 个型号各一台。

    用于逐 IO 验证星玉开关、极星开关（120零火版）、星玉调光开关（0-10V）
    与星玉情景面板的各平台实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_devices_2_2_8_to_2_2_14,
        "switches_2_2_8_to_2_2_14",
    ):
        yield result


@pytest.fixture
async def setup_integration_switches_2_2_8_to_2_2_14_versions(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_switch_version_devices_2_2_8_to_2_2_14: list,
):
    """
    专用的 setup fixture，仅加载 2.2.12 SL_SW_WW 的 2 台版本变体。

    用于验证版本变体的实体集合、设备注册表 model 与解析后的名称。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_switch_version_devices_2_2_8_to_2_2_14,
        "switches_2_2_8_to_2_2_14_versions",
    ):
        yield result


@pytest.fixture
async def setup_integration_curtains_2_3(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_curtain_devices_2_3: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.3 窗帘控制系列 5 个型号各一台。

    用于逐 IO 验证窗帘控制开关、DOOYA 窗帘电机与智界窗帘电机智控器的
    cover、light、sensor 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_curtain_devices_2_3,
        "curtains_2_3",
    ):
        yield result


@pytest.fixture
async def setup_integration_curtains_2_3_versions(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_curtain_version_devices_2_3: list,
):
    """
    专用的 setup fixture，仅加载 2.3.2 SL_DOOYA 的 9 台版本变体。

    用于验证版本变体的实体集合与设备注册表 model。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_curtain_version_devices_2_3,
        "curtains_2_3_versions",
    ):
        yield result


@pytest.fixture
async def setup_integration_lights_spots_2_4_to_2_5(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_light_spot_devices_2_4_to_2_5: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.4 灯光系列与 2.5 超级碗系列 12 个型号各一台。

    用于逐 IO 验证灯光系列与超级碗系列的 light、sensor、binary_sensor、number 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_light_spot_devices_2_4_to_2_5,
        "lights_spots_2_4_to_2_5",
    ):
        yield result


@pytest.fixture
async def setup_integration_light_versions_2_4_3(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_light_version_devices_2_4_3: list,
):
    """
    专用的 setup fixture，仅加载 2.4.3 SL_LI_WW 的 2 台版本变体。

    用于验证版本变体的实体集合与设备注册表 model。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_light_version_devices_2_4_3,
        "light_versions_2_4_3",
    ):
        yield result


@pytest.fixture
async def setup_integration_sensors_2_6_1_to_2_6_6(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_sensor_devices_2_6_1_to_2_6_6: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.6.1–2.6.6 感应器系列 12 个型号各一台。

    用于逐 IO 验证感应器系列的 binary_sensor、sensor、number、switch 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_sensor_devices_2_6_1_to_2_6_6,
        "sensors_2_6_1_to_2_6_6",
    ):
        yield result


@pytest.fixture
async def setup_integration_sensors_2_6_7_to_2_7(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_sensor_devices_2_6_7_to_2_7: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.6.7–2.6.16 与 2.7 的 11 个型号各一台。

    用于逐 IO 验证环境、烟雾、电量计量、云防、噪音感应器与空气净化器的
    binary_sensor、sensor、number、switch、siren 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_sensor_devices_2_6_7_to_2_7,
        "sensors_2_6_7_to_2_7",
    ):
        yield result


@pytest.fixture
async def setup_integration_locks_2_8(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_lock_devices_2_8: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.8.1 与 2.8.2 的 7 个门锁型号各一台。

    用于逐 IO 验证门锁的 lock、binary_sensor、sensor 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_lock_devices_2_8,
        "locks_2_8",
    ):
        yield result


@pytest.fixture
async def setup_integration_thermostats_2_9(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_thermostat_devices_2_9: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.9 的 8 个温控器型号各一台。

    用于逐 IO 验证温控器的 climate、switch、binary_sensor、sensor 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_thermostat_devices_2_9,
        "thermostats_2_9",
    ):
        yield result


@pytest.fixture
def mock_appendix_devices_c3():
    """
    创建附录 3.1 门锁与附录 3.6 第三方温控的 6 台模拟数据列表（每次返回新列表）。

    附录 3.1 门锁 SL_LK_SWIFTE、OD_JIUWANLI_LOCK1、SL_P_BDLK、V_DUNJIA_P，
    附录 3.6 温控 V_SZJSXR_P、V_T8600_P。全部取 C3 命名工厂。
    """
    from ..utils.typed_factories import (
        create_lock_od_jiuwanli,
        create_lock_sl_lk_swifte,
        create_lock_sl_p_bdlk,
        create_lock_v_dunjia_p,
        create_thermostat_v_szjsxr_p,
        create_thermostat_v_t8600_p,
    )

    return [
        create_lock_sl_lk_swifte(),
        create_lock_od_jiuwanli(),
        create_lock_sl_p_bdlk(),
        create_lock_v_dunjia_p(),
        create_thermostat_v_szjsxr_p(),
        create_thermostat_v_t8600_p(),
    ]


@pytest.fixture
async def setup_integration_appendix_c3(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_appendix_devices_c3: list,
):
    """
    专用的 setup fixture，仅加载附录 3.1 的 4 个门锁与附录 3.6 的 2 个温控各一台。

    用于逐 IO 验证附录门锁的 sensor 实体与附录 3.6 温控的 climate 实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_appendix_devices_c3,
        "appendix_c3",
    ):
        yield result


@pytest.fixture
def mock_controller_devices_2_10_to_2_12():
    """
    创建规格基线 2.10–2.12 的 10 台设备的模拟数据列表（每次返回新列表）。

    按规格基线章节顺序：2.10.1 SL_P 自由、窗帘、开关三种模式各一台，2.10.2
    SL_JEMA 自由、窗帘、开关三种模式各一台，2.10.3 V_DLT645_P，2.10.4 V_485_P，
    2.11 SL_ETDOOR，2.12 SL_ALM。全部取 B11 命名工厂。
    """
    from ..utils.typed_factories import (
        create_controller_v_485_p,
        create_garage_door_sl_etdoor,
        create_general_controller_sl_jema_cover,
        create_general_controller_sl_jema_free,
        create_general_controller_sl_jema_switch,
        create_general_controller_sl_p_cover,
        create_general_controller_sl_p_free,
        create_general_controller_sl_p_switch,
        create_meter_v_dlt645_p,
        create_smart_alarm_sl_alm,
    )

    return [
        create_general_controller_sl_p_free(),
        create_general_controller_sl_p_cover(),
        create_general_controller_sl_p_switch(),
        create_general_controller_sl_jema_free(),
        create_general_controller_sl_jema_cover(),
        create_general_controller_sl_jema_switch(),
        create_meter_v_dlt645_p(),
        create_controller_v_485_p(),
        create_garage_door_sl_etdoor(),
        create_smart_alarm_sl_alm(),
    ]


@pytest.fixture
async def setup_integration_controllers_2_10_to_2_12(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_controller_devices_2_10_to_2_12: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.10–2.12 的 10 台设备。

    用于逐 IO 验证通用控制器、电量计量、485 控制器、车库门与智能报警器的实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_controller_devices_2_10_to_2_12,
        "controllers_2_10_to_2_12",
    ):
        yield result


@pytest.fixture
def mock_nature_panel_devices_2_14():
    """
    创建规格基线 2.14 的 4 台设备的模拟数据列表（每次返回新列表）。

    按规格基线章节顺序：2.14.1 SL_NATURE 的 P5 为 3 与 P5 低字节为 6 各一台，
    2.14.2 SL_NATURE 的 P5 低字节为 1 一台，2.14.4 SL_FCU 一台。全部取 B12 命名工厂。
    """
    from ..utils.typed_factories import (
        create_fcu_thermostat_sl_fcu,
        create_nature_panel_climate_p5_3,
        create_nature_panel_climate_p5_6,
        create_nature_panel_switch_p5_1,
    )

    return [
        create_nature_panel_climate_p5_3(),
        create_nature_panel_climate_p5_6(),
        create_nature_panel_switch_p5_1(),
        create_fcu_thermostat_sl_fcu(),
    ]


@pytest.fixture
async def setup_integration_nature_panels_2_14(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_nature_panel_devices_2_14: list,
):
    """
    专用的 setup fixture，仅加载规格基线 2.14 的 4 台设备。

    用于逐 IO 验证超级面板PRO（温控与开关两种模式）与星玉温控面板的实体。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_nature_panel_devices_2_14,
        "nature_panels_2_14",
    ):
        yield result
