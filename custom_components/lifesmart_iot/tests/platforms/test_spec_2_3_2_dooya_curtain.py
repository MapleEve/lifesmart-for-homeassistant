"""
规格基线 2.3.2 DOOYA 窗帘电机逐 IO 测试（SL_DOOYA 基础码、V2–V9 与未声明版本）。

依据：规格基线 PDF v2.32 p27（2.3.2 表：P1 窗帘状态、P2 窗帘控制）、
附录 3.1（p79-80 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录 3.1 名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B5 命名工厂（经 setup_integration_curtains_2_3 装载 5 个型号各一台，
  本文件取 SL_DOOYA，无 fullCls）；版本用例经 setup_integration_curtains_2_3_versions
  装载 base 与 V2–V9 共 9 台；
- 〔基线〕p27 P1 只读、P2 只写，是同一台电机的状态口与控制口：只有 P1 一个 cover 实体
  （main 的标识也是 P1），位置与方向取自 P1，下发都发往 P2；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
    CoverDeviceClass,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.3.2 参数表 ===
# ============================================================================

DEVTYPE = "SL_DOOYA"

# 唯一的 cover 实体取窗帘状态口 P1；P2 是控制口，不单独成实体。〔基线〕p27。
COVER_KEYS = ["P1"]

# 附录 3.1 名称（p79-80；部首码位按归一后的常用汉字，V7 的逗号为全角）。〔附录〕
VARIANTS = ["base", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9"]
SPEC_NAMES = {
    "base": "窗帘电机",
    "V2": "速接窗帘电机",
    "V3": "卷帘电机",
    "V4": "卷帘电机(锂电池)",
    "V5": "智能梦幻窗帘电机",
    "V6": "超静音智能卷帘电机",
    "V7": "窗帘电机(锂电池)，同速接窗帘电机",
    "V8": "卷帘电机",
    "V9": "智能梦幻窗帘电机",
}

# 规格基线下发命令字面值。〔基线〕p27
TYPE_SET_VAL = 0xCF  # 完全打开 val=100、完全关闭 val=0、开到百分比 val=percent
TYPE_SET_CONFIG = 0xCE  # 停止窗帘：type=0xCE,val=0x80
STOP_VAL = 0x80

# P1 窗帘状态：type%2==1 正在运行，val&0x80==0x80 正在开，否则正在关；
# val&0x7F 为打开百分比 [0,100]，大于 100 为取不到位置。〔基线〕p27
# (P1 上报, 期望状态, 期望位置)
STATUS_CASES: list[tuple[dict[str, int], str, int | None]] = [
    # 静止（type%2==0）：位置 0 为 closed，其余为 open
    ({"type": 0x80, "val": 0}, CoverState.CLOSED, 0),
    ({"type": 0x80, "val": 60}, CoverState.OPEN, 60),
    ({"type": 0x80, "val": 100}, CoverState.OPEN, 100),
    # 静止时位置大于 100：取不到位置，状态未知
    ({"type": 0x80, "val": 101}, STATE_UNKNOWN, None),
    ({"type": 0x80, "val": 127}, STATE_UNKNOWN, None),
    # 运行（type%2==1）：val 最高位为 1 正在开，为 0 正在关
    ({"type": 0x81, "val": 50 | 0x80}, CoverState.OPENING, 50),
    ({"type": 0x81, "val": 50}, CoverState.CLOSING, 50),
    # 运行时位置大于 100：方向仍可判断，位置取不到
    ({"type": 0x81, "val": 127 | 0x80}, CoverState.OPENING, None),
]
STATUS_IDS = [
    "idle-0-closed",
    "idle-60-open",
    "idle-100-open",
    "idle-101-unknown",
    "idle-127-unknown",
    "moving-opening-50",
    "moving-closing-50",
    "moving-opening-no-position",
]


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_DOOYA。"""
    matched = [device for device in devices if device["devtype"] == DEVTYPE]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}"
    return matched[0]


def _variant_of(device: dict[str, Any]) -> str:
    """版本变体名：无 fullCls 为 base，否则取 fullCls 的 `_Vn` 后缀。"""
    full_cls = device.get("fullCls")
    if full_cls is None:
        return "base"
    return full_cls.rsplit("_", 1)[1]


def _find_variant(devices: list[dict[str, Any]], variant: str) -> dict[str, Any]:
    """在版本变体列表中取出 variant 对应的唯一一台设备。"""
    matched = [device for device in devices if _variant_of(device) == variant]
    assert len(matched) == 1, f"变体列表中应恰有一台 {DEVTYPE} {variant}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(hass: HomeAssistant, device: dict[str, Any], sub_key: str) -> str:
    """经实体注册表按 unique_id 取 cover 的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        COVER_DOMAIN, DOMAIN, _unique_id(device, sub_key)
    )
    assert entity_id is not None, f"{device['me']} 的 cover.{sub_key} 实体应已注册"
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    sub_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（core/hub.py 按 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, sub_key)),
        dict(io_data),
    )
    await hass.async_block_till_done()


async def _global_refresh_with_replaced_table(
    hass: HomeAssistant,
    entry: ConfigEntry,
    mutate: Callable[[list[dict[str, Any]]], None],
) -> None:
    """
    模拟 hub 整表替换后发全局刷新信号。

    hub 当前表换成新列表（深拷贝后由 mutate 修改），装载时交给 hub 的设备列表
    （夹具对象）保持不动。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


async def _refresh_with_table(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
) -> None:
    """把 hub 当前表整表换成 devices 并发全局刷新信号。"""
    get_attached_hub(entry).get_devices.return_value = devices
    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


def _set_io(sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices)["data"][sub_key] = dict(io_data)

    return _mutate


def _drop_io(sub_key: str):
    """返回 mutate 函数：从新表中去掉目标设备的目标 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        del _find_device(devices)["data"][sub_key]

    return _mutate


def _drop_device(devices: list[dict[str, Any]]) -> None:
    """mutate 函数：从新表中去掉目标设备。"""
    devices[:] = [device for device in devices if device["devtype"] != DEVTYPE]


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条 P2 命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], "P2", command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"


async def _cover_call(
    hass: HomeAssistant, service: str, entity_id: str, **service_data: Any
) -> None:
    """调用 cover 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        COVER_DOMAIN,
        service,
        {ATTR_ENTITY_ID: entity_id, **service_data},
        blocking=True,
    )


def _device_entry(hass: HomeAssistant, device: dict[str, Any]) -> dr.DeviceEntry:
    """取设备注册表中 (lifesmart, agt, me) 对应的唯一设备条目。"""
    identifier = (DOMAIN, device["agt"], device["me"])
    matched = [
        entry
        for entry in dr.async_get(hass).devices.values()
        if identifier in entry.identifiers
    ]
    assert len(matched) == 1, f"{identifier} 应恰有一个设备条目"
    return matched[0]


def _registry_entities(
    hass: HomeAssistant, device: dict[str, Any]
) -> set[tuple[str, str]]:
    """取设备注册表条目下全部实体的 (domain, unique_id) 集合。"""
    device_id = _device_entry(hass, device).id
    return {
        (entry.domain, entry.unique_id)
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
    }


def _expected_entities(device: dict[str, Any]) -> set[tuple[str, str]]:
    """按规格基线 IO 表算出该设备应有的 (domain, unique_id) 集合。"""
    return {(COVER_DOMAIN, _unique_id(device, sub_key)) for sub_key in COVER_KEYS}


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestDooyaDeviceLevel:
    """SL_DOOYA 一台：一个 cover 实体、能力与设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """G1 实体注册表集合恰为 cover P1，没有 P2。〔基线〕p27 P1 状态、P2 控制。"""
        device = _find_device(mock_curtain_devices_2_3)

        assert _registry_entities(hass, device) == _expected_entities(device)

    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_g2_capabilities(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list, sub_key: str
    ):
        """G2 属性：窗帘类、OPEN|CLOSE|STOP|SET_POSITION、非 assumed_state。

        〔基线〕p27 有开、关、停与开到百分比；窗帘类与状态来自设备〔配置〕。
        """
        device = _find_device(mock_curtain_devices_2_3)
        attributes = _state(hass, _entity_id(hass, device, sub_key)).attributes

        assert attributes.get("device_class") == CoverDeviceClass.CURTAIN
        assert attributes.get(ATTR_SUPPORTED_FEATURES) == (
            CoverEntityFeature.OPEN
            | CoverEntityFeature.CLOSE
            | CoverEntityFeature.STOP
            | CoverEntityFeature.SET_POSITION
        )
        assert attributes.get(ATTR_ASSUMED_STATE, False) is False

    async def test_g3_device_registry_model_is_devtype(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list
    ):
        """G3 装载设备无 fullCls，设备注册表 model 为 SL_DOOYA。〔推论〕。"""
        device = _find_device(mock_curtain_devices_2_3)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


# ============================================================================
# === P1 窗帘状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestDooyaStatus:
    """P1：type%2 判运行，运行时 val 最高位判方向，val&0x7F 为位置 [0,100]。"""

    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_p1_initial_state(
        self, hass: HomeAssistant, mock_curtain_devices_2_3: list, sub_key: str
    ):
        """P1 初始：工厂 {0x80, 60} → open、位置 60。〔基线〕p27。"""
        device = _find_device(mock_curtain_devices_2_3)
        state = _state(hass, _entity_id(hass, device, sub_key))

        assert state.state == CoverState.OPEN
        assert state.attributes.get(ATTR_CURRENT_POSITION) == 60

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_position"),
        STATUS_CASES,
        ids=STATUS_IDS,
    )
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_p2_entity_update(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        sub_key: str,
        io_data: dict[str, int],
        expected_state: str,
        expected_position: int | None,
    ):
        """P2 逐实体信号推送 P1：状态与位置按 STATUS_CASES 解码。

        先推送一个与期望不同的静止值（位置 30），确保每条用例都观察到一次变化。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, device, sub_key)
        await _push_entity_update(hass, device, "P1", {"type": 0x80, "val": 30})
        assert _state(hass, entity_id).state == CoverState.OPEN

        await _push_entity_update(hass, device, "P1", io_data)

        state = _state(hass, entity_id)
        assert state.state == expected_state
        assert state.attributes.get(ATTR_CURRENT_POSITION) == expected_position

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_position"),
        STATUS_CASES,
        ids=STATUS_IDS,
    )
    async def test_p3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
        io_data: dict[str, int],
        expected_state: str,
        expected_position: int | None,
    ):
        """P3 全局刷新：hub 整表替换，P1 按 STATUS_CASES 解码；装载时交给 hub 的
        设备列表（夹具对象）不变（仍为 {0x80, 60}）。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, device, "P1")

        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _set_io("P1", io_data)
        )

        state = _state(hass, entity_id)
        assert state.state == expected_state
        assert state.attributes.get(ATTR_CURRENT_POSITION) == expected_position
        assert device["data"]["P1"] == {"type": 0x80, "val": 60}


# ============================================================================
# === P2 窗帘控制 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestDooyaCommands:
    """P2：全开 0xCF/100、全关 0xCF/0、停止 0xCE/0x80、开到百分比 0xCF/percent。"""

    @pytest.mark.parametrize(
        ("service", "command_type", "val"),
        [
            (SERVICE_OPEN_COVER, TYPE_SET_VAL, 100),
            (SERVICE_CLOSE_COVER, TYPE_SET_VAL, 0),
            (SERVICE_STOP_COVER, TYPE_SET_CONFIG, STOP_VAL),
        ],
        ids=["open", "close", "stop"],
    )
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_m1_open_close_stop_commands(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        sub_key: str,
        service: str,
        command_type: int,
        val: int,
    ):
        """M1 开/关/停各恰下发一条 P2 命令：(0xCF, 100)、(0xCF, 0)、(0xCE, 128)。

        〔基线〕p27。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _cover_call(hass, service, entity_id)

        _assert_single_command(mock_client, device, command_type, val)

    @pytest.mark.parametrize("position", [35, 0, 100], ids=["35", "0", "100"])
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_m2_set_position_command(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        sub_key: str,
        position: int,
    ):
        """M2 开到百分比：恰下发 P2 (0xCF, percent)，百分比 [0,100] 含端点 0 与 100。

        〔基线〕p27 type=0xCF,val=percent。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _cover_call(
            hass, SERVICE_SET_COVER_POSITION, entity_id, **{ATTR_POSITION: position}
        )

        _assert_single_command(mock_client, device, TYPE_SET_VAL, position)

    @pytest.mark.parametrize(
        ("service", "service_data"),
        [
            (SERVICE_OPEN_COVER, {}),
            (SERVICE_CLOSE_COVER, {}),
            (SERVICE_STOP_COVER, {}),
            (SERVICE_SET_COVER_POSITION, {ATTR_POSITION: 35}),
        ],
        ids=["open", "close", "stop", "set-position"],
    )
    async def test_m3_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_curtain_devices_2_3: list,
        mock_client: AsyncMock,
        service: str,
        service_data: dict[str, int],
    ):
        """M3 下发返回非 0：抛 command_failed，状态保持 open、位置 60。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(mock_curtain_devices_2_3)
        entity_id = _entity_id(hass, device, "P1")
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _cover_call(hass, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        state = _state(hass, entity_id)
        assert state.state == CoverState.OPEN
        assert state.attributes.get(ATTR_CURRENT_POSITION) == 60


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_curtains_2_3")
class TestDooyaAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 P1 → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → unavailable；
        表恢复后全局刷新 → 回到工厂状态（open、位置 60）。
        〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_ids = [_entity_id(hass, device, sub_key) for sub_key in COVER_KEYS]
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        for entity_id in entity_ids:
            state = _state(hass, entity_id)
            assert state.state == CoverState.OPEN
            assert state.attributes.get(ATTR_CURRENT_POSITION) == 60

    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A2 缺设备后 P1 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新
        （正在开、位置 50）。〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_ids = [_entity_id(hass, device, sub_key) for sub_key in COVER_KEYS]

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_curtains_2_3, _drop_device
        )
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, "P1", {"type": 0x81, "val": 50 | 0x80})
        for entity_id in entity_ids:
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        for entity_id in entity_ids:
            state = _state(hass, entity_id)
            assert state.state == CoverState.OPENING
            assert state.attributes.get(ATTR_CURRENT_POSITION) == 50

    async def test_a3_missing_p1_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_curtains_2_3: ConfigEntry,
        mock_curtain_devices_2_3: list,
    ):
        """A3 缺 P1：设备仍在表中但数据里没有 P1 → unknown 且没有位置
        （不是 unavailable）；P1 重新出现后全局刷新 → 回到 open、位置 60。
        〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_curtain_devices_2_3)
        entity_ids = [_entity_id(hass, device, sub_key) for sub_key in COVER_KEYS]
        entry = setup_integration_curtains_2_3

        await _global_refresh_with_replaced_table(hass, entry, _drop_io("P1"))
        for entity_id in entity_ids:
            state = _state(hass, entity_id)
            assert state.state == STATE_UNKNOWN
            assert ATTR_CURRENT_POSITION not in state.attributes

        await _refresh_with_table(hass, entry, mock_curtain_devices_2_3)
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == CoverState.OPEN


# ============================================================================
# === 版本变体 ===
# ============================================================================


class TestDooyaVersionNames:
    """SL_DOOYA 的 base（无 fullCls）与 V2–V9（fullCls 为 SL_DOOYA_Vn）：解析名称与
    未声明版本回退（不装载集成）。

    规格 "version_required": False：基础码可单独解析，未声明的版本回退到根级配置。
    """

    def test_v0_fixture_has_nine_variants(
        self, mock_curtain_version_devices_2_3: list
    ):
        """V0 版本夹具恰为 9 台：base 无 fullCls，V2–V9 的 fullCls 为 SL_DOOYA_Vn。"""
        devices = mock_curtain_version_devices_2_3

        assert len(devices) == 9
        assert "fullCls" not in _find_variant(devices, "base")
        for variant in VARIANTS[1:]:
            assert _find_variant(devices, variant)["fullCls"] == f"{DEVTYPE}_{variant}"

    @pytest.mark.parametrize("variant", VARIANTS)
    def test_v1_resolved_name_matches_appendix(
        self, mock_curtain_version_devices_2_3: list, variant: str
    ):
        """V1 解析后的 name 等于附录 3.1 名称，model 与 fullCls 一致；
        device_mode：base 为 None、V2–V9 为对应版本。〔附录〕p79-80。"""
        device = _find_variant(mock_curtain_version_devices_2_3, variant)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[variant]
        assert result.device_config.model == (
            DEVTYPE if variant == "base" else f"{DEVTYPE}_{variant}"
        )
        expected_mode = None if variant == "base" else variant
        assert result.device_config.device_mode == expected_mode

    def test_v2_spec_declares_only_v2_to_v9(self):
        """V2 规格只声明 V2–V9 八个版本，version_required 为假（基础码可单独解析）；
        每个版本项只有附录 3.1 名称。〔附录〕p79-80；〔配置〕。"""
        spec = DEVICE_SPECS_DATA[DEVTYPE]

        assert spec["version_required"] is False
        assert set(spec["version_modes"]) == set(VARIANTS[1:])
        for variant in VARIANTS[1:]:
            assert spec["version_modes"][variant] == {"name": SPEC_NAMES[variant]}

    def test_v3_undeclared_version_falls_back_to_root(
        self, mock_curtain_version_devices_2_3: list
    ):
        """V3 未声明的 SL_DOOYA_V99：解析成功并回退到根级配置（device_mode None、
        name 为附录 3.1 基础码名称、model 为 SL_DOOYA、platforms 与 base 相同）。

        〔配置〕"version_required": False，规格只声明 V2–V9。
        """
        devices = mock_curtain_version_devices_2_3
        resolver = get_device_resolver()
        base = resolver.resolve_device_config(_find_variant(devices, "base"))
        device = copy.deepcopy(_find_variant(devices, "base"))
        device["fullCls"] = f"{DEVTYPE}_V99"

        result = resolver.resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAMES["base"]
        assert result.device_config.model == DEVTYPE
        assert result.device_config.platforms == base.device_config.platforms


@pytest.mark.usefixtures("setup_integration_curtains_2_3_versions")
class TestDooyaVersionEntities:
    """SL_DOOYA 的 base 与 V2–V9 共 9 台同时装载：实体集合、model 与下发目标。"""

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v1_variant_registers_one_cover_with_model(
        self,
        hass: HomeAssistant,
        mock_curtain_version_devices_2_3: list,
        variant: str,
    ):
        """V1 每个变体只注册 cover P1 一个实体，设备注册表 model：base 为
        SL_DOOYA，V2–V9 为 SL_DOOYA_V2–SL_DOOYA_V9。

        〔推论〕IO 与版本无关（版本只差 model）；model 随 fullCls 解析。
        """
        device = _find_variant(mock_curtain_version_devices_2_3, variant)
        expected_model = DEVTYPE if variant == "base" else f"{DEVTYPE}_{variant}"

        assert _registry_entities(hass, device) == _expected_entities(device)
        assert _device_entry(hass, device).model == expected_model

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v2_variant_open_targets_own_device(
        self,
        hass: HomeAssistant,
        mock_curtain_version_devices_2_3: list,
        mock_client: AsyncMock,
        variant: str,
    ):
        """V2 每个变体的开命令发往自己的 (agt, me)：单 IO (P2, 0xCF, 100)。

        〔基线〕p27；九台共用 hub，下发目标由实体自己的设备决定〔推论〕。
        """
        device = _find_variant(mock_curtain_version_devices_2_3, variant)
        entity_id = _entity_id(hass, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _cover_call(hass, SERVICE_OPEN_COVER, entity_id)

        _assert_single_command(mock_client, device, TYPE_SET_VAL, 100)
