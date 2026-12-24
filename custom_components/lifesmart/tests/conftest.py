"""
共享的 pytest fixtures，用于 LifeSmart 集成测试。 @MapleEve

此文件是整个测试框架的基石，旨在提供可复用的、一致的模拟数据和环境。
将所有核心的模拟设备、客户端和配置项统一定义在此处，以确保所有测试用例都在可预测和标准化的基础上运行。
"""

import logging
from unittest.mock import AsyncMock, patch, MagicMock

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.const import (
    DOMAIN,
    CONF_EXCLUDE_ITEMS,
    CONF_EXCLUDE_AGTS,
)
from custom_components.lifesmart.core.resolver import get_device_resolver
from .utils.constants import (
    REGION_IDENTIFIERS,
    TEST_CONFIG_ENTRY,
    TEST_EXCLUSION_CONFIG,
)
from .utils.helpers import create_mock_hub, patched_hub_setup

_LOGGER = logging.getLogger(__name__)


@pytest.fixture(scope="session", autouse=True)
def prevent_socket_access():
    """
    一个全局的、自动执行的 Fixture，用于在整个测试会话期间
    阻止任何意外的网络 socket 连接。

    这是通过 aiohttp 的 `TraceConfig` 实现的，它会在 DNS 解析开始前
    就引发一个运行时错误，从而有效地阻止了 aiodns 定时器的创建，
    这是导致 "Lingering timer" 错误的主要原因。

    注意：这个fixture是GH CI必需的，不能删除。
    """

    async def _on_dns_resolvehost_start(session, trace_config_ctx, params):
        raise RuntimeError(
            f"Socket access is disabled for tests. Tried to resolve {params.host}"
        )

    trace_config = aiohttp.TraceConfig()

    # 使用 aiohttp 提示的正确属性名 on_dns_resolvehost_start
    trace_config.on_dns_resolvehost_start.append(_on_dns_resolvehost_start)

    # 通过 patch aiohttp.ClientSession，强制所有新创建的会话都使用我们
    # 配置好的 trace_config，从而阻止 DNS 解析。
    original_client_session = aiohttp.ClientSession

    def patched_client_session(*args, **kwargs):
        existing_trace_configs = kwargs.get("trace_configs") or []
        return original_client_session(
            *args, **kwargs, trace_configs=[*existing_trace_configs, trace_config]
        )

    with patch("aiohttp.ClientSession", new=patched_client_session):
        yield


@pytest.fixture(autouse=True)
def expected_lingering_timers() -> bool:
    """
    严格执行测试清理检查。

    no-degrade 测试语义下，lingering timer 检查始终严格执行；
    出现残留定时器时应暴露真实清理问题，而不是静默允许残留。
    """
    return False


# --- 统一的模拟配置 ---
@pytest.fixture(name="mock_config_data")
def mock_config_data_fixture():
    """
    提供标准的模拟配置数据。

    这个 Fixture 封装了一套标准的云端模式配置信息，用于在测试中创建
    `MockConfigEntry`。这确保了所有测试都使用一致的凭据，简化了测试的编写。
    """
    from .utils.typed_factories import create_mock_config_data

    return create_mock_config_data()


# --- Mock Hub 和客户端配置 ---
@pytest.fixture
def mock_light_devices_only():
    """
    创建仅包含灯光设备的模拟数据列表。
    使用create_gen2_devices来测试分类功能。
    """
    from .utils.typed_factories import create_gen2_devices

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
def mock_sensor_devices_only():
    """
    创建仅包含数值传感器设备的模拟数据列表。
    使用create_gen2_devices来测试传感器分类功能。
    """
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_SC_THL", "SL_SC_THL", "SL_SC_THL"])


@pytest.fixture
def mock_binary_sensor_devices_only():
    """
    创建仅包含二元传感器设备的模拟数据列表。
    使用create_gen2_devices来专门测试binary_sensor平台功能。
    """
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_SC_G"])


@pytest.fixture
def mock_climate_devices_only():
    """
    创建仅包含气候控制设备的模拟数据列表。
    使用create_gen2_devices来优化气候平台测试的数据加载。
    """
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_NATURE", "SL_CP_DN", "SL_CP_AIR"])


@pytest.fixture
def mock_switch_devices_only():
    """
    创建仅包含开关设备的模拟数据列表。
    使用create_gen2_devices来优化开关平台测试的数据加载。
    包含传统开关、高级开关和插座设备（插座在switch平台中）。
    """
    from .utils.typed_factories import create_gen2_devices, create_nature_switch_panel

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
def mock_cover_devices_only():
    """
    创建仅包含窗帘/遮盖设备的模拟数据列表。
    使用create_gen2_devices来优化窗帘平台测试的数据加载。
    """
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_DOOYA"])


@pytest.fixture
def mock_outlet_devices_2_1():
    """
    创建规格基线 2.1 插座系列 9 个型号各一台的模拟数据列表。
    按规格基线章节顺序：2.1.1 传统插座系列、2.1.2 计量插座系列。
    """
    from .utils.typed_factories import create_gen2_devices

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
    from .utils.typed_factories import create_gen2_devices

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

    from .utils.typed_factories import GEN2_DEVICE_FACTORIES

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
    from .utils.typed_factories import (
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

    from .utils.typed_factories import (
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
    from .utils.typed_factories import (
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

    from .utils.typed_factories import create_switch_ww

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
    from .utils.typed_factories import (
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

    from .utils.typed_factories import create_curtain_dooya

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
    from .utils.typed_factories import (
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

    from .utils.typed_factories import create_light_li_ww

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
    from .utils.typed_factories import (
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
    from .utils.typed_factories import (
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
    from .utils.typed_factories import (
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
    from .utils.typed_factories import (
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


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """
    自动为所有测试启用自定义组件集成。

    这是一个 `autouse` fixture，它会自动应用到所有测试中，确保
    `pytest-homeassistant-custom-component` 的功能被激活。
    """
    yield


@pytest.fixture
def mock_client_class(mock_sensor_devices_only):
    """
    一个高级 fixture，它 patch LifeSmartOAPIClient 类并返回这个类的 Mock。

    这允许测试根据需要控制 `LifeSmartOAPIClient()` 的返回值，对于测试重载
    (reload) 行为至关重要。通过 patch 类本身，我们可以确保每次调用
    `hass.config_entries.async_reload` 时，后续的 `LifeSmartOAPIClient()`
    调用都会返回一个我们可以控制的新实例。
    """
    with patch(
        "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient",
        autospec=True,
    ) as mock_class:
        # 配置默认的实例行为
        instance = mock_class.return_value
        instance.async_get_all_devices.return_value = mock_sensor_devices_only
        instance.login_async.return_value = {
            "usertoken": "mock_new_usertoken",
            "userid": "mock_userid",
            "region": REGION_IDENTIFIERS["china_region"],
        }
        instance.async_refresh_token.return_value = {
            "usertoken": "mock_refreshed_usertoken",
            "expiredtime": 9999999999,
        }

        # 为底层 Gen2-native 控制方法预设异步 mock，以捕获调用
        instance.set_single_ep_async = AsyncMock(return_value=0)
        instance.set_multi_eps_async = AsyncMock(return_value=0)
        instance.open_cover_async = AsyncMock(return_value=0)
        instance.close_cover_async = AsyncMock(return_value=0)
        instance.stop_cover_async = AsyncMock(return_value=0)
        instance.set_cover_position_async = AsyncMock(return_value=0)
        instance.async_set_climate_hvac_mode = AsyncMock(return_value=0)
        instance.async_set_climate_fan_mode = AsyncMock(return_value=0)
        instance.async_set_climate_temperature = AsyncMock(return_value=0)
        instance.get_wss_url.return_value = "wss://example.com/ws"
        instance.ws_connect = AsyncMock()
        instance.ws_disconnect = AsyncMock()

        # 为灯光测试中使用的底层命令方法提供 mock
        instance.async_send_single_command = AsyncMock(return_value=0)
        instance.async_send_multi_command = AsyncMock(return_value=0)

        # 云端 entry 会转发 scene 平台并拉取场景列表，默认返回空列表
        instance.async_get_scene_list = AsyncMock(return_value=[])

        yield mock_class


@pytest.fixture
def mock_client(mock_client_class):
    """
    提供一个默认的模拟 LifeSmartOAPIClient 实例。

    这个 fixture 依赖于 `mock_client_class`，为不需要控制重载行为的
    标准测试提供向后兼容性。它只是简单地返回 `mock_client_class`
    所创建的那个模拟实例。
    """
    return mock_client_class.return_value


@pytest.fixture
def mock_failed_client():
    """
    提供模拟失败场景的OAPI客户端mock。

    用于测试连接失败、认证失败等错误处理场景。
    使用create_mock_failed_oapi_client工厂函数。
    """
    from .utils.typed_factories import create_mock_failed_oapi_client

    return create_mock_failed_oapi_client()


@pytest.fixture
def mock_client_with_devices(mock_sensor_devices_only):
    """
    提供带有预配置设备列表的OAPI客户端mock。

    用于需要特定设备数据的测试场景。
    使用create_mock_oapi_client_with_devices工厂函数。
    """
    from .utils.typed_factories import create_mock_oapi_client_with_devices

    return create_mock_oapi_client_with_devices(mock_sensor_devices_only)


@pytest.fixture
def mock_config_entry(mock_config_data) -> MockConfigEntry:
    """
    提供一个模拟的 ConfigEntry 实例。

    这个 Fixture 使用 `mock_config_data` 来创建一个标准的、可用于测试的
    `MockConfigEntry` 对象，并预设了排除选项，用于测试相关的逻辑。
    """
    return MockConfigEntry(
        domain=DOMAIN,
        data=mock_config_data,
        entry_id=TEST_CONFIG_ENTRY["mock_entry_id"],
        title=TEST_CONFIG_ENTRY["mock_title"],
        options={
            CONF_EXCLUDE_ITEMS: TEST_EXCLUSION_CONFIG["excluded_device"],
            CONF_EXCLUDE_AGTS: TEST_EXCLUSION_CONFIG["excluded_hub"],
        },
    )


@pytest.fixture
def mock_hub_class():
    """
    一个高级 fixture，它 patch LifeSmartHub 类并返回这个类的 Mock。

    这允许我们验证其方法（如 `async_setup`, `async_unload`）是否在集成的生命周期中
    （设置、卸载、重载）被正确调用。
    """
    with patch("custom_components.lifesmart.LifeSmartHub", autospec=True) as mock_class:
        mock_class.return_value = create_mock_hub([], MagicMock())
        yield mock_class


@pytest.fixture(autouse=True)
def auto_prevent_thread_creation(request):
    """
    精准的autouse fixture：只防止线程/定时器创建，不影响业务逻辑。

    设计原则：
    1. 只mock会产生线程残留的基础设施组件
    2. 完全保留业务逻辑，允许测试验证真实的成功/失败场景
    3. 从根源解决线程残留问题，而不是"允许残留"
    4. 对于Hub单元测试，提供更精细的控制

    被mock的组件：
    - async_track_time_interval: Hub中用于令牌刷新的定时任务
    - LifeSmartStateManager: WebSocket连接管理器，会创建异步任务

    不被mock的组件：
    - Hub的所有业务方法 (async_setup, get_devices等)
    - 客户端的所有API调用
    - 配置和数据处理逻辑

    特殊处理：
    - test_hub.py 中的测试需要验证真实的定时器和状态管理器创建
    - 但prevent_socket_access已经阻止了网络访问，所以只需要跳过线程mock
    """
    # 检查是否在test_hub.py中运行
    if "test_hub.py" in request.fspath.basename:
        # test_hub.py需要测试真实的Hub逻辑，包括定时器和状态管理器的创建
        # prevent_socket_access fixture已经处理了网络访问阻止
        # 所以这里只需要让测试正常运行，不添加额外的mock
        yield
    else:
        # 其他测试文件使用完整的线程防护
        with (
            patch(
                # 防止创建真实的定时器任务（线程残留的根源）
                "custom_components.lifesmart.core.hub.async_track_time_interval",
                return_value=MagicMock(),
            ),
            patch(
                # 防止创建真实的WebSocket状态管理器（异步任务残留的根源）
                "custom_components.lifesmart.core.hub.LifeSmartStateManager",
                return_value=AsyncMock(),
            ),
        ):
            yield


@pytest.fixture
def mock_hub_for_testing():
    """
    显式fixture：为需要完全控制Hub行为的测试提供mock。

    使用场景：
    - 测试集成的设置/卸载流程
    - 需要验证Hub方法调用的测试
    - 需要模拟特定设备列表的测试

    与auto_prevent_thread_creation的区别：
    - 这个fixture mock业务逻辑，那个只mock基础设施
    - 这个是显式使用，那个是自动应用
    """
    with (
        patched_hub_setup() as (mock_hub_setup, mock_get_devices, mock_get_client),
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartHub.async_unload",
            return_value=True,
        ) as mock_hub_unload,
    ):
        yield mock_hub_setup, mock_get_devices, mock_get_client, mock_hub_unload


# ============================================================================
# === 平台专用优化设置 Fixtures ===
#
# 设计说明:
# 这些 Fixtures 是对原有通用 `setup_integration` 的补充优化，专门用于
# 平台级别的测试。通过只加载特定平台需要的设备类型，减少了测试的
# 加载开销，提高了测试执行效率。
#
# 每个 fixture 使用 `create_gen2_devices` 函数来精确控制
# 加载的设备类型，从而实现精细化的测试数据管理。
#
# 重构说明 (Phase 1):
# 通过通用函数 _setup_integration_platform_generic 消除95%代码重复，
# 从226行重复代码减少到约30行，大幅提高维护效率。
# ============================================================================


async def _setup_integration_platform_generic(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    devices_list: list,
    platform_name: str,
):
    """
    通用的平台专用集成设置函数。

    这个函数封装了所有setup_integration_*_only fixtures的共同逻辑，
    消除95%的代码重复，提高维护效率。

    Args:
        hass: HomeAssistant实例
        mock_config_entry: 模拟配置条目
        mock_client: 模拟客户端
        mock_hub_class: 模拟Hub类
        devices_list: 平台特定的设备列表
        platform_name: 平台名称(用于调试)

    Yields:
        ConfigEntry: 配置好的集成条目
    """
    mock_config_entry.add_to_hass(hass)

    # 使用工厂函数创建mock hub实例
    hub_instance = create_mock_hub(devices_list, mock_client)

    # Configure mock_hub_class to return our hub_instance
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    mock_hub_class.assert_called_once()
    hub_instance.async_setup.assert_called_once()

    yield mock_config_entry

    # 清理
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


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
async def setup_integration_climate_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_climate_devices_only: list,
):
    """
    专用的 setup fixture，仅加载气候控制设备进行气候平台测试。

    这个优化版本只加载气候控制相关设备，减少测试加载开销，
    提高气候平台测试的执行效率。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_climate_devices_only,
        "SL_NATURE",
    ):
        yield result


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
async def setup_integration_cover_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_cover_devices_only: list,
):
    """
    专用的 setup fixture，仅加载窗帘设备进行窗帘平台测试。

    这个优化版本只加载窗帘相关设备，减少测试加载开销，
    提高窗帘平台测试的执行效率。
    """
    async for result in _setup_integration_platform_generic(
        hass,
        mock_config_entry,
        mock_client,
        mock_hub_class,
        mock_cover_devices_only,
        "SL_DOOYA",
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
    from .utils.typed_factories import (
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
    from .utils.typed_factories import (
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
    from .utils.typed_factories import (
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


# ============================================================================
# === 为隔离测试专用的 Setup Fixtures ===
# ============================================================================


@pytest.fixture
async def setup_integration_spot_rgb_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_device_spot_rgb_light: dict,
):
    """
    一个专用的 setup fixture，只加载 SPOT RGB 灯。

    此 fixture 创建一个只包含单个 SPOT RGB 灯的纯净测试环境，
    用于对该设备的颜色和亮度逻辑进行精确的边缘情况测试。
    """
    mock_config_entry.add_to_hass(hass)

    # 使用工厂函数创建mock hub实例
    devices = [mock_device_spot_rgb_light]
    hub_instance = create_mock_hub(devices, mock_client)

    # Configure mock_hub_class to return our hub_instance
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    yield mock_config_entry

    # 清理
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


@pytest.fixture
async def setup_integration_dual_io_light_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    mock_device_dual_io_rgbw_light: dict,
):
    """
    一个专用的 setup fixture，只加载双 IO 口灯。

    此 fixture 创建一个只包含单个双 IO 口灯的纯净测试环境，
    用于对该设备颜色和效果的互斥逻辑进行精确的联合测试。
    """
    mock_config_entry.add_to_hass(hass)

    # 使用工厂函数创建mock hub实例
    devices = [mock_device_dual_io_rgbw_light]
    hub_instance = create_mock_hub(devices, mock_client)

    # Configure mock_hub_class to return our hub_instance
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    yield mock_config_entry

    # 清理
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


@pytest.fixture
async def setup_integration_single_io_rgbw_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
):
    """
    一个专用的 setup fixture，只加载单 IO 口 RGB 灯。

    此 fixture 创建一个只包含单个 SL_SC_RGB 灯的纯净测试环境，
    用于对该设备的服务调用与设备协议的精确匹配进行测试。
    """
    from .utils.typed_factories import create_mock_device_single_io_rgb_light

    mock_config_entry.add_to_hass(hass)

    # 使用专用的单IO RGB灯工厂函数创建设备
    devices = [create_mock_device_single_io_rgb_light()]
    hub_instance = create_mock_hub(devices, mock_client)

    # Configure mock_hub_class to return our hub_instance
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    yield mock_config_entry

    # 清理
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


@pytest.fixture
def mock_device_spot_rgb_light():
    """创建SPOT RGB灯测试设备。"""
    from .utils.typed_factories import create_mock_device_spot_rgb_light

    return create_mock_device_spot_rgb_light()


@pytest.fixture
def mock_device_dual_io_rgbw_light():
    """创建双IO RGBW灯测试设备。"""
    from .utils.typed_factories import create_mock_device_dual_io_rgbw_light

    return create_mock_device_dual_io_rgbw_light()


# ============================================================================
# === Gen2 device dictionary test fixtures ===
# ============================================================================


@pytest.fixture
def typed_core_devices():
    """
    提供所有10个核心设备类型的设备实例列表。

    简化版本，直接返回字典格式设备。
    """
    from .utils.typed_factories import create_core_devices

    return create_core_devices()


@pytest.fixture
def typed_smart_plug():
    """提供 Gen2 智慧插座设备字典 (SL_OL)。"""
    from .utils.typed_factories import create_smart_plug

    return create_smart_plug()


@pytest.fixture
def typed_power_meter_plug():
    """提供 Gen2 计量插座设备字典 (SL_OE_3C)。"""
    from .utils.typed_factories import create_power_meter_plug

    return create_power_meter_plug()


@pytest.fixture
def typed_switch_if3():
    """提供 Gen2 三联开关设备字典 (SL_SW_IF3)。"""
    from .utils.typed_factories import create_switch_if3

    return create_switch_if3()


@pytest.fixture
def typed_dimmer_light():
    """提供 Gen2 调光灯泡设备字典 (SL_LI_WW)。"""
    from .utils.typed_factories import create_dimmer_light

    return create_dimmer_light()


@pytest.fixture
def typed_rgbw_light():
    """提供 Gen2 RGBW灯带设备字典 (SL_CT_RGBW)。"""
    from .utils.typed_factories import create_rgbw_light

    return create_rgbw_light()


@pytest.fixture
def typed_environment_sensor():
    """提供 Gen2 环境传感器设备字典 (SL_SC_THL)。"""
    from .utils.typed_factories import create_environment_sensor

    return create_environment_sensor()


@pytest.fixture
def typed_door_sensor():
    """提供 Gen2 门窗传感器设备字典 (SL_SC_G)。"""
    from .utils.typed_factories import create_door_sensor

    return create_door_sensor()


@pytest.fixture
def typed_curtain_motor():
    """提供 Gen2 窗帘电机设备字典 (SL_DOOYA)。"""
    from .utils.typed_factories import create_curtain_motor

    return create_curtain_motor()


@pytest.fixture
def typed_thermostat_panel():
    """提供 Gen2 温控面板设备字典 (SL_NATURE)。"""
    from .utils.typed_factories import create_thermostat_panel

    return create_thermostat_panel()


@pytest.fixture
def typed_smart_lock():
    """提供 Gen2 智能门锁设备字典 (SL_LK_LS)。"""
    from .utils.typed_factories import create_smart_lock

    return create_smart_lock()


@pytest.fixture
def typed_switch_devices():
    """提供所有 Gen2 开关设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_OL", "SL_SW_IF3"])


@pytest.fixture
def typed_sensor_devices():
    """提供所有 Gen2 传感器设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_OE_3C", "SL_SC_THL"])


@pytest.fixture
def typed_light_devices():
    """提供所有 Gen2 灯光设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_LI_WW", "SL_CT_RGBW"])


@pytest.fixture
def typed_binary_sensor_devices():
    """提供所有 Gen2 二进制传感器设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_SC_G"])


@pytest.fixture
def typed_cover_devices():
    """提供所有 Gen2 窗帘设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_DOOYA"])


@pytest.fixture
def typed_climate_devices():
    """提供所有 Gen2 气候控制设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_NATURE", "SL_CP_DN", "SL_CP_AIR"])


@pytest.fixture
def typed_lock_devices():
    """提供所有 Gen2 门锁设备字典列表。"""
    from .utils.typed_factories import create_gen2_devices

    return create_gen2_devices(["SL_LK_LS"])


# === Gen2 dictionary validation fixtures ===


@pytest.fixture
def typed_devices_as_dicts():
    """
    创建核心设备的字典格式列表。

    简化版本，直接返回字典格式设备，无需类型转换。
    """
    from .utils.typed_factories import create_core_devices

    return create_core_devices()


@pytest.fixture
async def setup_integration_typed_devices_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client: AsyncMock,
    mock_hub_class: MagicMock,
    typed_devices_as_dicts: list,
):
    """
    专用的setup fixture，使用 Gen2 设备字典数据。
    """
    mock_config_entry.add_to_hass(hass)

    # 使用 Gen2 设备字典数据
    hub_instance = create_mock_hub(typed_devices_as_dicts, mock_client)
    hub_instance.get_exclude_config.return_value = (set(), set())

    # Configure mock_hub_class to return our hub_instance
    mock_hub_class.return_value = hub_instance

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    yield mock_config_entry

    # 清理
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


# ============================================================================
# === 本地协议真实帧 fixture ===
# ============================================================================


@pytest.fixture
def local_protocol_frames():
    """提供已脱敏的本地协议真实帧（登录回包、get-config 请求与回包、推送等）及 AGT 占位。"""
    from .utils.local_protocol_frames import LOCAL_PROTOCOL_FRAMES

    return LOCAL_PROTOCOL_FRAMES


# 全局标志，确保banner只显示一次
_BANNER_SHOWN = False


def _show_banner_once():
    """确保banner只显示一次的内部函数"""
    global _BANNER_SHOWN
    if _BANNER_SHOWN:
        return

    _BANNER_SHOWN = True

    try:
        from .pytest_maple_banner import pytest_sessionstart as banner_sessionstart

        banner_sessionstart(None)
    except Exception:
        # 如果banner导入失败，使用简单的版本显示
        try:
            import homeassistant.const as ha_const
            import aiohttp

            ha_version = getattr(ha_const, "__version__", "Unknown")
            aiohttp_version = getattr(aiohttp, "__version__", "Unknown")
            print(f"🏠 Home Assistant: {ha_version} | 🌐 aiohttp: {aiohttp_version}")
        except ImportError as import_err:
            print(f"⚠️  Could not determine Home Assistant version: {import_err}")
        print()


def pytest_sessionstart(session):
    """pytest会话开始时显示banner"""
    _show_banner_once()


# Phase 2: DeviceResolver 核心测试支持
@pytest.fixture(autouse=True)
def reset_global_singletons():
    """
    在每次测试后自动重置核心组件的全局单例。

    这是确保 Phase 2 DeviceResolver 测试隔离性的关键步骤，
    防止状态从一个测试泄漏到另一个测试中。
    """
    yield  # 运行测试

    # 在测试结束后执行清理。Gen2 production exposes only the package static resolver.
    try:
        import custom_components.lifesmart.core.resolver as resolver_module

        resolver_module._global_device_resolver = None
    except ImportError:
        # 如果模块还未导入，跳过清理
        pass
