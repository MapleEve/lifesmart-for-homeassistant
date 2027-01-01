"""main 老用户升级后的实体延续对照。

main 的实体集合取自 tests/utils/main_entity_baseline.py（由 main 自己的代码算出）。

- 集合对照：main 有而本线没有的实体必须严格等于 KNOWN_DIFFERENCES。新的丢失会失败，
  后续批次恢复了实体却没有删清单也会失败。
- 温控模式对照：main 列出而本线不可选的模式必须严格等于 KNOWN_MODE_DIFFERENCES，main
  能显示的模式本线显示相同。
- 注册表延续：用 main 的 unique_id 预登记自定义 entity_id，装载后 entity_id 不变、可用。
- 推送到达：对延续的实体发一条走真实路径的推送，状态随之变化。
"""

import asyncio
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import CONN_CLASS_LOCAL_PUSH, ConfigEntryState
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_TYPE,
    CONF_USERNAME,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.client.protocol import LifeSmartProtocol
from custom_components.lifesmart_iot.core.config.alm_config import ALM_BIT_CONFIG
from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.hub import LifeSmartStateManager
from ..utils.main_entity_baseline import (
    MAIN_ENTITY_CASES,
    MAIN_ENTITY_CASES_BY_NAME,
    MainEntityCase,
)
from ..utils.typed_factories import create_mock_config_data

CLOUD_AGT = "AGT_CLOUD"
LOCAL_NODE = "AGT_LOCAL"
# 8888 登录回包给出的 agt 带 /me 后缀
LOCAL_AGT = f"{LOCAL_NODE}/me"


# ==================== 已知差异清单 ====================


@dataclass(frozen=True)
class KnownDifference:
    """一条 main 有而本线没有的实体差异。"""

    # 处理方式与原因
    handling: str
    # 依据的规格 PDF 页码；PDF 没有该型号时说明
    pdf: str
    # 处理批次；「说明」表示无法保留，写进发布说明
    batch: str
    # 用例名 → 丢失的「平台:IO 后缀」（空格分隔，整机实体后缀为空串）
    lost: dict[str, str]


KNOWN_DIFFERENCES: tuple[KnownDifference, ...] = (
    KnownDifference(
        handling="无法保留：恒星/辰星一键的 P2、二键的 P3 是只读电量",
        pdf="p12",
        batch="说明",
        lost={
            "cloud SL_SW_ND1": "switch:P2",
            "cloud SL_MC_ND1": "switch:P2",
            "cloud SL_SW_ND2": "switch:P3",
            "cloud SL_MC_ND2": "switch:P3",
        },
    ),
    KnownDifference(
        handling="无法保留：SL_SW_DM1 的开关 P1 与灯重复，P3 是只读的移动检测",
        pdf="p14",
        batch="说明",
        lost={
            "cloud SL_SW_DM1": "switch:P1 switch:P3",
            "cloud SL_SW_DM1 fullCls_V1": "switch:P1 switch:P3",
            "cloud SL_SW_DM1 fullCls_V2": "switch:P1",
            "cloud SL_SW_DM1 fullCls_V3": "switch:P1",
            "8888 SL_SW_DM1_V1": "switch:P1 switch:P3",
            "8888 SL_SW_DM1_V2": "switch:P1",
            "8888 SL_SW_DM1_V3": "switch:P1",
            "8888 SL_SW_DM1": "switch:P1",
        },
    ),
    KnownDifference(
        handling="无法保留：SL_SC_BB_V2 的 P1 是按键事件，本线为事件实体",
        pdf="p17",
        batch="说明",
        lost={"cloud SL_SC_BB_V2": "binary_sensor:P1"},
    ),
    KnownDifference(
        handling="无法保留：SL_SC_CH 的 P3 是可控的警报音，本线为开关",
        pdf="p39",
        batch="说明",
        lost={"cloud SL_SC_CH": "sensor:P3"},
    ),
    KnownDifference(
        handling="无法保留：SL_SC_CP、SL_SC_CN 的 P2 是可写的告警门限，本线为数值实体",
        pdf="p39、p46",
        batch="说明",
        lost={"cloud SL_SC_CP": "sensor:P2", "cloud SL_SC_CN": "sensor:P2"},
    ),
    KnownDifference(
        handling="无法保留：V_485_P 的 P1 是只读数值，本线为传感器",
        pdf="p66",
        batch="说明",
        lost={"cloud V_485_P": "switch:P1"},
    ),
    KnownDifference(
        # main 只看 devtype：8888 去掉了 cls 的后缀，云端可能只在 fullCls 里带版本
        handling=(
            "无法保留：main 把 8888 的 SL_P_V2、云端 devtype 为 SL_P 且 fullCls 为 "
            "SL_P_V2 的设备当 SL_P，按 P1 建出该型号没有的状态口"
        ),
        pdf="p27-28",
        batch="说明",
        lost={
            "cloud SL_P fullCls_V2 free": (
                "binary_sensor:P5 binary_sensor:P6 binary_sensor:P7"
            ),
            "8888 SL_P_V2 free": "binary_sensor:P5 binary_sensor:P6 binary_sensor:P7",
        },
    ),
    KnownDifference(
        handling=(
            "无法保留：SL_P_V2（8888，以及云端 devtype 为 SL_P 且 fullCls 为 SL_P_V2）"
            "是窗帘控制器，P2~P4 是开、关、停，本线为一个窗帘"
        ),
        pdf="p27-28",
        batch="说明",
        lost={
            "cloud SL_P fullCls_V2 mode8": "switch:P2 switch:P3 switch:P4",
            "8888 SL_P_V2 mode8": "switch:P2 switch:P3 switch:P4",
        },
    ),
    KnownDifference(
        handling="无法保留：V_IND_S 不在官方规格 PDF 及分册中，已从支持列表移除",
        pdf="无（规格 PDF v2.33 及分册均无此型号）",
        batch="说明",
        lost={"cloud V_IND_S": "switch:L1 switch:L2 switch:L3 switch:P1"},
    ),
    KnownDifference(
        handling="无法保留：SL_SC_B1 不在官方规格 PDF 及分册中，已从支持列表移除",
        pdf="无（规格 PDF v2.33 及分册均无此型号）",
        batch="说明",
        lost={"cloud SL_SC_B1": "sensor:H sensor:T sensor:V"},
    ),
)


@dataclass(frozen=True)
class KnownModeDifference:
    """一条 main 可选而本线不可选的温控模式差异。"""

    handling: str
    pdf: str
    # 用例名
    cases: tuple[str, ...]
    # P6 的 (val>>6)&0x7（模式不随 P6 变化的型号为 None）→ 丢失的 hvac_mode（空格分隔）
    lost: dict[int | None, str]


# main 的 SL_NATURE 温控版与 SL_FCU 按 P6 的 (val>>6)&0x7 列出的模式，取自 main 提交
# 4e650ac 的 climate.py:342-349；6 与 7 在 main 上没有可选模式。不随本线规格修改。
MAIN_CLIMATE_MODES: dict[int, str] = {
    0: "fan_only",
    1: "fan_only cool heat",
    2: "heat",
    3: "fan_only cool heat heat_cool",
    4: "auto fan_only cool heat",
    5: "fan_only heat_cool",
    6: "",
    7: "",
}
# main 开机时 P7 的值对应的状态，取自 main 的 const.py LIFESMART_HVAC_MODE_MAP；5 在这两个
# 型号的 PDF 表里没有定义，不对照。
MAIN_CLIMATE_STATES: dict[int, str] = {
    1: "auto",
    2: "fan_only",
    3: "cool",
    4: "heat",
    7: "heat",
    8: "heat_cool",
}
MAIN_CLIMATE_CASES = (
    "cloud SL_NATURE p5_3",
    "cloud SL_NATURE p5_6",
    "cloud SL_FCU",
)
# main 的 SL_CP_AIR 可选模式固定，取自 main 提交 4e650ac 的 climate.py:377-383
MAIN_CP_AIR_MODES = "cool heat fan_only auto"
KNOWN_MODE_DIFFERENCES: tuple[KnownModeDifference, ...] = (
    KnownModeDifference(
        handling=(
            "无法保留：P6 为 5（水地暖+新风）时 main 列出 heat_cool，PDF 只有通风与地暖；"
            "改用 heat（下发 7 地暖）"
        ),
        pdf="p73、p76",
        cases=MAIN_CLIMATE_CASES,
        lost={5: "heat_cool"},
    ),
    KnownModeDifference(
        handling=(
            "无法保留：SL_CP_AIR 的 main 列出 auto，PDF 模式只有制冷、制热、通风；"
            "main 选 auto 只是开机，设备没有自动模式"
        ),
        pdf="p57",
        cases=("cloud SL_CP_AIR",),
        lost={None: "auto"},
    ),
)


# main 的 SL_NATURE 温控版与 SL_FCU 在任何 P6 下都列出这组风速，取自 main 提交
# 4e650ac 的 climate.py 与 const.py 的 LIFESMART_TF_FAN_MAP。不随本线规格修改。
MAIN_TF_FAN_MODES = "auto low medium high"
KNOWN_FAN_DIFFERENCES: tuple[KnownModeDifference, ...] = (
    KnownModeDifference(
        handling="无法保留：P6 为 2（水地暖）时 tF 不支持，没有风速可选",
        pdf="p73、p76",
        cases=MAIN_CLIMATE_CASES,
        lost={2: MAIN_TF_FAN_MODES},
    ),
    KnownModeDifference(
        handling="无法保留：SL_NATURE 在 P6 为 6（冷热风独立）时只有 Low 与 Stop",
        pdf="p74",
        cases=("cloud SL_NATURE p5_3", "cloud SL_NATURE p5_6"),
        lost={6: "auto medium high"},
    ),
)


# ==================== 装载辅助 ====================


def _cloud_device(case: MainEntityCase) -> dict[str, Any]:
    """云端设备：型号字段为接口原值。"""
    return {
        **case.reported,
        "agt": CLOUD_AGT,
        "me": case.me,
        "name": case.name,
        "data": case.data,
    }


def _agt(case: MainEntityCase) -> str:
    return LOCAL_AGT if case.is_local else CLOUD_AGT


def _packet(payload: dict[str, Any]) -> bytes:
    return LifeSmartProtocol().encode([{}, payload])


def _login_packet() -> bytes:
    node = {"base": [0, LOCAL_NODE], "agt": [0, LOCAL_AGT]}
    return _packet({"ret": [0, 0, 0, 0, node], "act": "Login"})


def _device_table_packet(cases: list[MainEntityCase]) -> bytes:
    eps = {
        case.me: {
            **case.reported,
            "name": case.name,
            "_chd": {"m": {"_chd": case.data}},
        }
        for case in cases
    }
    return _packet({"ret": [0, {"eps": eps}]})


def _push_packet(me: str, io_key: str, change: dict[str, Any]) -> bytes:
    return _packet({"_schg": {f"{LOCAL_AGT}/ep/{me}/m/{io_key}": {"chg": change}}})


async def _setup_cloud(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    client: MagicMock,
    cases: list[MainEntityCase],
):
    """经模拟云端客户端装载 entry，返回 hub 交给 WebSocket 管理器的推送入口。"""
    client.async_get_all_devices.return_value = [_cloud_device(case) for case in cases]
    with patch(
        "custom_components.lifesmart_iot.core.hub.LifeSmartStateManager",
        return_value=MagicMock(spec=LifeSmartStateManager),
    ) as state_manager_class:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return state_manager_class.call_args.kwargs["push_callback"]


async def _setup_local(
    hass: HomeAssistant, entry: MockConfigEntry, cases: list[MainEntityCase]
) -> asyncio.StreamReader:
    """经真实 LifeSmartTCPClient 解析设备表帧装载 entry，返回可继续喂帧的 reader。"""
    reader = asyncio.StreamReader()
    writer = MagicMock()
    writer.drain = AsyncMock()
    writer.wait_closed = AsyncMock()
    writer.is_closing.return_value = False
    reader.feed_data(_login_packet() + _device_table_packet(cases))
    with patch("asyncio.open_connection", new=AsyncMock(return_value=(reader, writer))):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return reader


def _make_entry(hass: HomeAssistant, *, is_local: bool) -> MockConfigEntry:
    data = (
        {
            CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
            CONF_HOST: "192.168.1.100",
            CONF_PORT: 8888,
            CONF_USERNAME: "admin",
            CONF_PASSWORD: "password",
        }
        if is_local
        else create_mock_config_data()
    )
    entry = MockConfigEntry(domain=DOMAIN, data=data, entry_id="continuity")
    entry.add_to_hass(hass)
    return entry


async def _wait_for_state(hass: HomeAssistant, entity_id: str, expected: str) -> None:
    """等待实体变为期望状态；5 秒内没有到达时超时失败。"""
    async with asyncio.timeout(5):
        while hass.states.get(entity_id).state != expected:
            await asyncio.sleep(0.01)


# ==================== 集合对照 ====================


@pytest.mark.asyncio
@pytest.mark.parametrize("is_local", [False, True], ids=["cloud", "8888"])
async def test_missing_main_entities_equal_known_differences(
    hass: HomeAssistant, mock_client: MagicMock, caplog, is_local
):
    """main 集合减本线集合严格等于差异清单。"""
    cases = [case for case in MAIN_ENTITY_CASES if case.is_local is is_local]
    entry = _make_entry(hass, is_local=is_local)
    if is_local:
        await _setup_local(hass, entry, cases)
    else:
        await _setup_cloud(hass, entry, mock_client, cases)

    assert "Error while setting up lifesmart_iot platform for" not in caplog.text
    assert "does not generate unique IDs" not in caplog.text
    registered = {
        (reg_entry.domain, reg_entry.unique_id)
        for reg_entry in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    missing = {
        case.name: lost
        for case in cases
        if (
            lost := {
                f"{platform}:{suffix}"
                for platform, suffix in case.main_entities
                if (platform, case.main_unique_id(_agt(case), suffix)) not in registered
            }
        )
    }
    expected = {
        name: set(lost.split())
        for difference in KNOWN_DIFFERENCES
        for name, lost in difference.lost.items()
        if MAIN_ENTITY_CASES_BY_NAME[name].is_local is is_local
    }
    assert missing == expected

    assert await hass.config_entries.async_unload(entry.entry_id)


def test_known_differences_are_consistent_with_main_baseline():
    """差异清单只登记 main 真有的实体，同一用例不重复登记，且写明处理与依据。"""
    names = [name for difference in KNOWN_DIFFERENCES for name in difference.lost]
    assert len(names) == len(set(names))
    for difference in KNOWN_DIFFERENCES:
        assert difference.handling and difference.pdf
        assert difference.batch in {"D1", "说明"}
        for name, lost in difference.lost.items():
            main_entities = {
                f"{platform}:{suffix}"
                for platform, suffix in MAIN_ENTITY_CASES_BY_NAME[name].main_entities
            }
            assert set(lost.split()) <= main_entities, name


# ==================== 温控模式对照 ====================


@pytest.mark.asyncio
@pytest.mark.parametrize("case_name", MAIN_CLIMATE_CASES)
async def test_missing_main_climate_modes_equal_known_differences(
    hass: HomeAssistant, mock_client: MagicMock, case_name
):
    """逐个 P6 取值推送：main 可选模式减本线可选模式严格等于差异清单；P6 为 0、2 以外
    （PDF p73、p76：0、2 不支持 MODE）时，开机后每个 P7 值的状态与 main 相同。"""
    case = MAIN_ENTITY_CASES_BY_NAME[case_name]
    entry = _make_entry(hass, is_local=False)
    push_callback = await _setup_cloud(hass, entry, mock_client, [case])
    entity_id = er.async_get(hass).async_get_entity_id(
        "climate", DOMAIN, case.main_unique_id(CLOUD_AGT, "")
    )

    async def push(io_key: str, io_type: int, val: int) -> None:
        msg = {
            "agt": CLOUD_AGT,
            "me": case.me,
            "devtype": case.reported["devtype"],
            "idx": io_key,
            "type": io_type,
            "val": val,
        }
        await push_callback({"type": "io", "msg": msg})
        await hass.async_block_till_done()

    await push("P1", 0x81, 1)
    missing = {}
    for cfg, main_modes in MAIN_CLIMATE_MODES.items():
        await push("P6", 0, cfg << 6)
        modes = set(hass.states.get(entity_id).attributes["hvac_modes"])
        if lost := set(main_modes.split()) - modes:
            missing[cfg] = lost
        if cfg in (0, 2):
            continue
        for code, main_state in MAIN_CLIMATE_STATES.items():
            await push("P7", 0, code)
            assert hass.states.get(entity_id).state == main_state, (cfg, code)

    assert missing == {
        cfg: set(lost.split())
        for difference in KNOWN_MODE_DIFFERENCES
        if case_name in difference.cases
        for cfg, lost in difference.lost.items()
    }

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("case_name", MAIN_CLIMATE_CASES)
async def test_missing_main_climate_fan_modes_equal_known_differences(
    hass: HomeAssistant, mock_client: MagicMock, case_name
):
    """逐个 P6 取值推送：main 可选风速减本线可选风速严格等于差异清单。"""
    case = MAIN_ENTITY_CASES_BY_NAME[case_name]
    entry = _make_entry(hass, is_local=False)
    push_callback = await _setup_cloud(hass, entry, mock_client, [case])
    entity_id = er.async_get(hass).async_get_entity_id(
        "climate", DOMAIN, case.main_unique_id(CLOUD_AGT, "")
    )

    missing = {}
    for cfg in MAIN_CLIMATE_MODES:
        msg = {
            "agt": CLOUD_AGT,
            "me": case.me,
            "devtype": case.reported["devtype"],
            "idx": "P6",
            "type": 0,
            "val": cfg << 6,
        }
        await push_callback({"type": "io", "msg": msg})
        await hass.async_block_till_done()
        modes = set(hass.states.get(entity_id).attributes.get("fan_modes") or ())
        if lost := set(MAIN_TF_FAN_MODES.split()) - modes:
            missing[cfg] = lost

    assert missing == {
        cfg: set(lost.split())
        for difference in KNOWN_FAN_DIFFERENCES
        if case_name in difference.cases
        for cfg, lost in difference.lost.items()
    }

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_missing_main_cp_air_modes_equal_known_differences(
    hass: HomeAssistant, mock_client: MagicMock
):
    """SL_CP_AIR：main 可选模式减本线可选模式严格等于差异清单。"""
    case = MAIN_ENTITY_CASES_BY_NAME["cloud SL_CP_AIR"]
    entry = _make_entry(hass, is_local=False)
    await _setup_cloud(hass, entry, mock_client, [case])
    entity_id = er.async_get(hass).async_get_entity_id(
        "climate", DOMAIN, case.main_unique_id(CLOUD_AGT, "")
    )

    modes = set(hass.states.get(entity_id).attributes["hvac_modes"])
    assert set(MAIN_CP_AIR_MODES.split()) - modes == {
        mode
        for difference in KNOWN_MODE_DIFFERENCES
        if case.name in difference.cases
        for mode in difference.lost[None].split()
    }

    assert await hass.config_entries.async_unload(entry.entry_id)


# ==================== 注册表延续与推送到达 ====================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case_name", "platform", "suffix", "push_io", "change", "expected_state"),
    [
        # 规格 PDF p14：P1 type%2==1 为打开，val 为亮度
        pytest.param(
            "cloud SL_SW_DM1",
            "light",
            "",
            "P1",
            {"type": 0x81, "val": 128},
            "on",
            id="sl_sw_dm1_light",
        ),
        # 规格 PDF p27：P2 type%2==1 为打开窗帘
        pytest.param(
            "8888 SL_P_V2 mode2",
            "cover",
            "P2",
            "P2",
            {"type": 0x81, "val": 1},
            "opening",
            id="8888_sl_p_v2_cover",
        ),
        # 规格 PDF p27：P1 type%2==1 正在运行，val&0x80 为正在开
        pytest.param(
            "cloud SL_DOOYA",
            "cover",
            "P1",
            "P1",
            {"type": 0x81, "val": 0x80 | 50},
            "opening",
            id="cloud_sl_dooya_cover",
        ),
        # 规格 PDF p69：P2 的含义与 SL_DOOYA 的 P1 相同
        pytest.param(
            "cloud SL_ETDOOR",
            "cover",
            "P2",
            "P2",
            {"type": 0x81, "val": 0x80 | 50},
            "opening",
            id="cloud_sl_etdoor_cover",
        ),
        # 规格 PDF p62：P5 type%2==1 为有状态触发
        pytest.param(
            "cloud SL_P_V1 free",
            "binary_sensor",
            "P5",
            "P5",
            {"type": 0x81, "val": 1},
            "on",
            id="cloud_sl_p_v1_p5",
        ),
        # 规格 PDF p72：P4 的 v 为温度，val 为温度*10
        pytest.param(
            "cloud SL_NATURE p5_3",
            "sensor",
            "P4",
            "P4",
            {"type": 0, "val": 235, "v": 23.5},
            "23.5",
            id="sl_nature_p4_sensor",
        ),
        # 规格 PDF p59：O 的 type%2==1 为打开，新风开机为通风
        pytest.param(
            "cloud V_FRESH_P",
            "climate",
            "",
            "O",
            {"type": 0x81, "val": 1},
            "fan_only",
            id="v_fresh_p_climate",
        ),
        # 规格 PDF p60：P1 的 type%2==1 为打开，地暖开机为制热
        pytest.param(
            "cloud SL_DN",
            "climate",
            "",
            "P1",
            {"type": 0x81, "val": 1},
            "heat",
            id="sl_dn_climate",
        ),
        # 规格 PDF p59：P1 的 type 最低位为开机，val 的 bit2-1 为 2 是自动模式
        pytest.param(
            "cloud SL_CP_VL",
            "climate",
            "",
            "P1",
            {"type": 0x81, "val": 4},
            "auto",
            id="sl_cp_vl_climate",
        ),
        # 实机 EVTLO：type%2==1（规格 PDF p50-52）且用户编号非 0、方式非 15 才为打开
        pytest.param(
            "cloud SL_LK_LS",
            "binary_sensor",
            "EVTLO",
            "EVTLO",
            {"type": 0x81, "val": 0x1001},
            "on",
            id="cloud_sl_lk_ls_evtlo",
        ),
        pytest.param(
            "8888 SL_LK_YL_V1",
            "binary_sensor",
            "EVTLO",
            "EVTLO",
            {"type": 0x81, "val": 0x1001},
            "on",
            id="8888_sl_lk_yl_v1_evtlo",
        ),
    ],
)
async def test_registered_main_entity_survives_and_receives_push(
    hass: HomeAssistant,
    mock_client: MagicMock,
    case_name,
    platform,
    suffix,
    push_io,
    change,
    expected_state,
):
    """main 登记过的实体：装载后 entity_id 不变且可用，真实路径的推送能更新状态。"""
    case = MAIN_ENTITY_CASES_BY_NAME[case_name]
    assert (platform, suffix) in case.main_entities
    entry = _make_entry(hass, is_local=case.is_local)
    registry = er.async_get(hass)
    unique_id = case.main_unique_id(_agt(case), suffix)
    entity_id = registry.async_get_or_create(
        platform,
        DOMAIN,
        unique_id,
        suggested_object_id="renamed_by_user",
        config_entry=entry,
    ).entity_id
    assert entity_id == f"{platform}.renamed_by_user"

    if case.is_local:
        reader = await _setup_local(hass, entry, [case])
    else:
        push_callback = await _setup_cloud(hass, entry, mock_client, [case])

    assert registry.async_get_entity_id(platform, DOMAIN, unique_id) == entity_id
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state not in (STATE_UNAVAILABLE, expected_state)

    if case.is_local:
        reader.feed_data(_push_packet(case.me, push_io, change))
    else:
        await push_callback(
            {
                "type": "io",
                "msg": {
                    "agt": CLOUD_AGT,
                    "me": case.me,
                    "devtype": case.reported["devtype"],
                    "idx": push_io,
                    **change,
                },
            }
        )
    await _wait_for_state(hass, entity_id, expected_state)

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_sl_lk_yl_real_hardware_evtlo_reset_alm_type30_and_hislk(
    hass: HomeAssistant, mock_client: MagicMock
):
    """8888 SL_LK_YL_V1 实机序列：开锁、21 秒复位、type=30 的 ALM、HISLK 记录。"""
    case = MAIN_ENTITY_CASES_BY_NAME["8888 SL_LK_YL_V1"]
    entry = _make_entry(hass, is_local=True)
    reader = await _setup_local(hass, entry, [case])
    registry = er.async_get(hass)

    def entity_id(platform: str, io_key: str) -> str:
        unique_id = case.main_unique_id(LOCAL_AGT, io_key)
        return registry.async_get_entity_id(platform, DOMAIN, unique_id)

    async def push(io_key: str, change: dict[str, Any]) -> None:
        reader.feed_data(_push_packet(case.me, io_key, change))

    unlock_id = entity_id("binary_sensor", "EVTLO")
    alarm_id = entity_id("binary_sensor", "ALM")
    alarm_sensor_id = entity_id("sensor", "ALM")
    history_id = entity_id("sensor", "HISLK")

    await push("EVTLO", {"type": 95, "val": 8194})
    await _wait_for_state(hass, unlock_id, "on")
    assert hass.states.get(unlock_id).attributes["unlocking_success"] is True

    await push("EVTLO", {"type": 1, "val": 0})
    await _wait_for_state(hass, unlock_id, "off")
    assert hass.states.get(unlock_id).attributes["unlocking_success"] is False

    # 先置告警，使随后的无告警包能观察到状态变化
    await push("ALM", {"type": 0, "val": 4})
    await _wait_for_state(hass, alarm_id, "on")
    await _wait_for_state(hass, alarm_sensor_id, "4")

    await push("ALM", {"type": 30, "val": 0})
    await _wait_for_state(hass, alarm_id, "off")
    await _wait_for_state(hass, alarm_sensor_id, "0")
    attributes = hass.states.get(alarm_id).attributes
    bit_names = [config["name"] for config in ALM_BIT_CONFIG.values()]
    assert len(bit_names) == 10
    assert all(attributes[name] is False for name in bit_names)

    await push("HISLK", {"type": 95, "val": 8194})
    await _wait_for_state(hass, history_id, "8194")
    attributes = hass.states.get(history_id).attributes
    assert attributes["unlocking_method"] == "Fingerprint"
    assert attributes["unlocking_user"] == 2
    assert "door_open" not in attributes

    assert await hass.config_entries.async_unload(entry.entry_id)
