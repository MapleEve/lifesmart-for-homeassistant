"""
规格基线 2.2.2 恒星/辰星/极星开关系列逐 IO 测试（6 个型号）。

型号：SL_SW_ND3/ND2/ND1（开关）、SL_MC_ND3/ND2/ND1（开关伴侣）。
依据：规格基线 PDF p11-12（2.2.2 表）、附录 3.1（p77、p79 名称）、
附录 3.5.1（IO 实际值换算）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.5.1 换算）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B3 工厂（经 setup_integration_switches_2_2_2_to_2_2_7 装载 15 个型号
  各一台；版本用例经 ..._versions 装载 23 台变体，本文件只取其中 21 台 ND/MC_ND）；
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
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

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
# === 规格基线 2.2.2 参数表 ===
# ============================================================================

# devtype -> (开关 IO, 电量 IO)。〔基线〕p11-12 的 IO idx 列。
SPEC_IOS_2_2_2: dict[str, tuple[tuple[str, ...], str]] = {
    "SL_SW_ND3": (("P1", "P2", "P3"), "P4"),
    "SL_MC_ND3": (("P1", "P2", "P3"), "P4"),
    "SL_SW_ND2": (("P1", "P2"), "P3"),
    "SL_MC_ND2": (("P1", "P2"), "P3"),
    "SL_SW_ND1": (("P1",), "P2"),
    "SL_MC_ND1": (("P1",), "P2"),
}
ALL_DEVTYPES_2_2_2 = list(SPEC_IOS_2_2_2)

# 开关 IO：ND3/MC_ND3 各 3、ND2/MC_ND2 各 2、ND1/MC_ND1 各 1，共 12 个。
SWITCH_IOS = [
    (devtype, sub_key)
    for devtype in ALL_DEVTYPES_2_2_2
    for sub_key in SPEC_IOS_2_2_2[devtype][0]
]
SWITCH_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in SWITCH_IOS]

# 电量 IO：6 个型号各 1 个。
BATTERY_IOS = [(devtype, SPEC_IOS_2_2_2[devtype][1]) for devtype in ALL_DEVTYPES_2_2_2]
BATTERY_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in BATTERY_IOS]

# 规格基线下发命令字面值。〔基线〕p11 打开 type=0x81,val=1；关闭 type=0x80,val=0。
TYPE_ON = 0x81
TYPE_OFF = 0x80

# 版本变体。〔附录〕附录 3.1：ND 有 V2/V3/V4，MC_ND 只有 V2/V4（p77、p79）。
VARIANTS_BY_DEVTYPE: dict[str, tuple[str, ...]] = {
    "SL_SW_ND1": ("base", "V2", "V3", "V4"),
    "SL_SW_ND2": ("base", "V2", "V3", "V4"),
    "SL_SW_ND3": ("base", "V2", "V3", "V4"),
    "SL_MC_ND1": ("base", "V2", "V4"),
    "SL_MC_ND2": ("base", "V2", "V4"),
    "SL_MC_ND3": ("base", "V2", "V4"),
}
VARIANT_CASES = [
    (devtype, variant)
    for devtype, variants in VARIANTS_BY_DEVTYPE.items()
    for variant in variants
]
VARIANT_IDS = [f"{devtype}-{variant}" for devtype, variant in VARIANT_CASES]

# 附录 3.1 名称（p77、p79；部首码位按 R1 归一为常用汉字：⾠→辰、⼀→一、⼆→二、
# ⼩→小、⽕→火、三键同形）。〔附录〕p79 把 SL_SW_ND2 基础码印为「二建」，
# 属 PDF 笔误，与同表其余项「…键」一致，此处取「二键」。〔推论〕
SPEC_NAMES: dict[str, dict[str, str]] = {
    "SL_SW_ND1": {
        "base": "恒星/辰星开关一键",
        "V2": "极星开关一键",
        "V3": "流光开关PRO 单火版 一键",
        "V4": "小云开关 一键",
    },
    "SL_SW_ND2": {
        "base": "恒星/辰星开关二键",
        "V2": "极星开关二键",
        "V3": "流光开关PRO 单火版 二键",
        "V4": "小云开关 二键",
    },
    "SL_SW_ND3": {
        "base": "恒星/辰星开关三键",
        "V2": "极星开关三键",
        "V3": "流光开关PRO 单火版 三键",
        "V4": "小云开关 三键",
    },
    "SL_MC_ND1": {
        "base": "恒星/辰星开关伴侣一键",
        "V2": "极星开关伴侣一键",
        "V4": "小云开关伴侣一键",
    },
    "SL_MC_ND2": {
        "base": "恒星/辰星开关伴侣二键",
        "V2": "极星开关伴侣二键",
        "V4": "小云开关伴侣二键",
    },
    "SL_MC_ND3": {
        "base": "恒星/辰星开关伴侣三键",
        "V2": "极星开关伴侣三键",
        "V4": "小云开关伴侣三键",
    },
}


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    """按 devtype 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["devtype"] == devtype]
    assert len(matched) == 1, f"设备列表中应恰有一台 {devtype}"
    return matched[0]


def _variant_of(device: dict[str, Any]) -> str:
    """版本变体名：无 fullCls 为 base，否则取 fullCls 的 `_Vn` 后缀。"""
    full_cls = device.get("fullCls")
    if full_cls is None:
        return "base"
    return full_cls.rsplit("_", 1)[1]


def _find_variant(
    devices: list[dict[str, Any]], devtype: str, variant: str
) -> dict[str, Any]:
    """在版本变体列表中取出 (devtype, variant) 对应的唯一一台设备。"""
    matched = [
        device
        for device in devices
        if device["devtype"] == devtype and _variant_of(device) == variant
    ]
    assert len(matched) == 1, f"变体列表中应恰有一台 {devtype} {variant}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], sub_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, sub_key)
    )
    assert (
        entity_id is not None
    ), f"{device['devtype']}/{device['me']} 的 {domain}.{sub_key} 实体应已注册"
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> State:
    """取实体状态（必须存在）。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
    return state


def _float_state(hass: HomeAssistant, entity_id: str) -> float:
    """取实体状态并转为浮点数（不应为不可用）。"""
    state = _state(hass, entity_id)
    assert state.state != STATE_UNAVAILABLE, f"{entity_id} 不应为不可用"
    return float(state.state)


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
    loaded_devices: list[dict[str, Any]],
    mutate: Callable[[list[dict[str, Any]]], None],
) -> list[dict[str, Any]]:
    """
    模拟 hub 整表替换后发全局刷新信号。

    hub 当前表换成新列表（深拷贝后由 mutate 修改），装载时交给 hub 的设备列表
    （夹具对象 loaded_devices）保持不动。返回该列表供断言。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()
    return loaded_devices


async def _refresh_with_table(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict[str, Any]]
) -> None:
    """把 hub 当前表整表换成 devices 并发全局刷新信号。"""
    get_attached_hub(entry).get_devices.return_value = devices
    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()


def _set_io(devtype: str, sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, devtype)["data"][sub_key] = dict(io_data)

    return _mutate


def _drop_device(devtype: str):
    """返回 mutate 函数：从新表中去掉目标设备。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        devices[:] = [device for device in devices if device["devtype"] != devtype]

    return _mutate


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    sub_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], sub_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"


def _expected_entities(device: dict[str, Any]) -> set[tuple[str, str]]:
    """按规格基线 IO 表算出该设备应有的 (domain, unique_id) 集合。"""
    switch_keys, battery_key = SPEC_IOS_2_2_2[device["devtype"]]
    expected = {(SWITCH_DOMAIN, _unique_id(device, key)) for key in switch_keys}
    expected.add((SENSOR_DOMAIN, _unique_id(device, battery_key)))
    return expected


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


# ============================================================================
# === 开关 IO（12 个 IO） ===
# ============================================================================


class TestStarSwitchIO:
    """P1/P2/P3：type%2==1 表示打开、type%2==0 表示关闭，均忽略 val 值。"""

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """S1 初始装载：工厂 P2 为 {0x80, val 1} → off，其余为 {0x81, val 0} → on。

        〔基线〕type%2 且忽略 val：0x81 配 val 0 仍为打开、0x80 配 val 1 仍为关闭。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        expected = STATE_OFF if sub_key == "P2" else STATE_ON
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # S2〔基线〕type%2==0 表示关闭（忽略 val）：0x80 配 val 1
            ({"type": 0x80, "val": 1}, STATE_OFF),
            # S3〔基线〕type%2==1 表示打开（忽略 val）：0x81 配 val 0
            ({"type": 0x81, "val": 0}, STATE_ON),
            # S4〔基线〕下发值形态：0x81 配 val 1
            ({"type": 0x81, "val": 1}, STATE_ON),
            # S5〔基线〕下发值形态：0x80 配 val 0
            ({"type": 0x80, "val": 0}, STATE_OFF),
            # S6〔推论〕按 type%2 规则构造：奇数 0x01 → 打开（val 0 被忽略）
            ({"type": 0x01, "val": 0}, STATE_ON),
            # S6〔推论〕按 type%2 规则构造：偶数 0x00 → 关闭（val 1 被忽略）
            ({"type": 0x00, "val": 1}, STATE_OFF),
        ],
        ids=[
            "S2-even-off-val1",
            "S3-odd-on-val0",
            "S4-odd-on-val1",
            "S5-even-off-val0",
            "S6-type-0x01-on",
            "S6-type-0x00-off",
        ],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s2_s6_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """S2–S6 逐实体信号：按 type 奇偶判定开关，忽略 val。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 1}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, sub_key, opposite_io)
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, sub_key, io_data)
        assert _state(hass, entity_id).state == expected_state

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """S7 全局刷新：hub 整表替换，该 IO 先 {0x81, 0} → on，再 {0x80, 1} → off。

        〔基线〕type%2 且忽略 val；装载时交给 hub 的设备列表（夹具对象）不变。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(devtype, sub_key, {"type": 0x81, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_ON

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(devtype, sub_key, {"type": 0x80, "val": 1}),
        )
        assert _state(hass, entity_id).state == STATE_OFF
        # 夹具对象仍为工厂值（P2 为 0x80，其余 0x81）：两次状态只可能来自 hub 当前表。
        expected_loaded_type = TYPE_OFF if sub_key == "P2" else TYPE_ON
        assert (
            _find_device(loaded_devices, devtype)["data"][sub_key]["type"]
            == expected_loaded_type
        )

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s8_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """S8 打开下发：type=0x81,val=1。〔基线〕p11「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s9_turn_off_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """S9 关闭下发：type=0x80,val=0。〔基线〕p11「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s10_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """S10 缺设备：hub 整表替换去掉该设备 → unavailable；表恢复后全局刷新 →
        回到该 IO 的工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _drop_device(devtype),
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        expected = STATE_OFF if sub_key == "P2" else STATE_ON
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("devtype", "sub_key"), SWITCH_IOS, ids=SWITCH_IDS)
    async def test_s11_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """S11 缺设备后该 IO 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_2_to_2_2_7,
            mock_switch_devices_2_2_2_to_2_2_7,
            _drop_device(devtype),
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 0})
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, entity_id).state == STATE_ON


# ============================================================================
# === 电量 IO（6 个 IO） ===
# ============================================================================


class TestStarBatteryIO:
    """电量 IO：val 为原始电压值，v 为剩余电量百分比 [0,100]（由 val 换算）。"""

    @pytest.mark.parametrize(("devtype", "sub_key"), BATTERY_IOS, ids=BATTERY_IDS)
    async def test_b1_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """B1 初始：工厂 {type 0, val 3000, v 87} → 87、单位 %、device_class battery。

        〔基线〕v 为百分比；单位与设备类〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        assert _float_state(hass, entity_id) == 87
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"

    @pytest.mark.parametrize(("devtype", "sub_key"), BATTERY_IOS, ids=BATTERY_IDS)
    async def test_b2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """B2 逐实体信号：有 v 时取 v（0 也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        await _push_entity_update(
            hass, device, sub_key, {"type": 0, "val": 3000, "v": 55}
        )
        assert _float_state(hass, entity_id) == 55

        await _push_entity_update(
            hass, device, sub_key, {"type": 0, "val": 2500, "v": 0}
        )
        assert _float_state(hass, entity_id) == 0

    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0, "val": 90},
            {"type": 0x08, "val": 870},
            {"type": 11, "val": 300},
            {"val": 3000},
        ],
        ids=["type-0", "type-0x08", "type-11", "no-type"],
    )
    @pytest.mark.parametrize(("devtype", "sub_key"), BATTERY_IOS, ids=BATTERY_IDS)
    async def test_b3_entity_update_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
    ):
        """B3 逐实体信号：没有 v 时电量未知，不把 val 当百分比。

        〔基线〕p12：val 是原始电压值，v 才是剩余电量百分比，PDF 没有给出换算公式。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "sub_key"), BATTERY_IOS, ids=BATTERY_IDS)
    async def test_b4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """B4 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → unknown。

        〔基线〕p12；装载时交给 hub 的设备列表（夹具对象）不变（仍为 v 87）。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(devtype, sub_key, {"type": 0, "val": 3000, "v": 42}),
        )
        assert _float_state(hass, entity_id) == 42

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(devtype, sub_key, {"type": 0, "val": 64}),
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert _find_device(loaded_devices, devtype)["data"][sub_key]["v"] == 87

    @pytest.mark.parametrize(("devtype", "sub_key"), BATTERY_IOS, ids=BATTERY_IDS)
    async def test_b5_missing_device_unavailable_and_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        sub_key: str,
    ):
        """B5 缺设备 → unavailable；表恢复后全局刷新 → 87；再缺设备后推送 → 仍不可用，回到表里后带着推送值。

        〔配置〕设备缺失即不可用，推送不恢复，回到设备表后恢复。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _drop_device(devtype),
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        assert _float_state(hass, entity_id) == 87

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _drop_device(devtype),
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(
            hass, device, sub_key, {"type": 0, "val": 3000, "v": 33}
        )
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _float_state(hass, entity_id) == 33


# ============================================================================
# === 设备层：实体注册表、名称与版本 ===
# ============================================================================


class TestStarDeviceLevel:
    """6 个型号各一台：实体注册表集合、设备注册表 model 与解析名称。"""

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_2)
    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
    ):
        """G1 实体注册表集合恰为 {(switch, 各开关 IO)} ∪ {(sensor, 电量 IO)}。

        〔基线〕IO idx 列；unique_id 取生产公式。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)

        assert _registry_entities(hass, device) == _expected_entities(device)

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_2)
    async def test_g2_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)

        assert _device_entry(hass, device).model == devtype

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_2)
    def test_g3_base_resolved_name(
        self, mock_switch_devices_2_2_2_to_2_2_7: list, devtype: str
    ):
        """G3 基础码解析名称等于附录 3.1 名称。〔附录〕p77、p79。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[devtype]["base"]


class TestStarVersions:
    """21 台变体：ND 的 base/V2/V3/V4 与 MC_ND 的 base/V2/V4。"""

    def test_v0_fixture_has_21_star_variants(
        self, mock_switch_version_devices_2_2_2_to_2_2_7: list
    ):
        """V0 版本夹具含 23 台，其中 ND/MC_ND 变体恰为 21 台。"""
        star_devices = [
            device
            for device in mock_switch_version_devices_2_2_2_to_2_2_7
            if device["devtype"] in SPEC_IOS_2_2_2
        ]

        assert len(mock_switch_version_devices_2_2_2_to_2_2_7) == 23
        assert len(star_devices) == 21 == len(VARIANT_CASES)

    @pytest.mark.parametrize(("devtype", "variant"), VARIANT_CASES, ids=VARIANT_IDS)
    async def test_v1_variant_entity_set_matches_spec(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7_versions: ConfigEntry,
        mock_switch_version_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        variant: str,
    ):
        """V1 每个变体的实体集合与 base 相同，恰为规格 IO 表给出的集合。

        〔推论〕IO 与版本无关（版本只差名称与 model）；unique_id 与 fullCls 无关。
        """
        devices = mock_switch_version_devices_2_2_2_to_2_2_7
        device = _find_variant(devices, devtype, variant)
        base = _find_variant(devices, devtype, "base")

        actual = _registry_entities(hass, device)

        assert actual == _expected_entities(device)
        assert {domain for domain, _ in actual} == {SWITCH_DOMAIN, SENSOR_DOMAIN}
        assert len(actual) == len(_registry_entities(hass, base))

    @pytest.mark.parametrize(("devtype", "variant"), VARIANT_CASES, ids=VARIANT_IDS)
    async def test_v2_variant_device_registry_model(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7_versions: ConfigEntry,
        mock_switch_version_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        variant: str,
    ):
        """V2 设备注册表 model：base 为「<码>」，版本变体为「<码>_Vn」。

        〔推论〕model 随 fullCls 解析（同 2.2.1 版本用例）。
        """
        devices = mock_switch_version_devices_2_2_2_to_2_2_7
        device = _find_variant(devices, devtype, variant)
        expected_model = devtype if variant == "base" else f"{devtype}_{variant}"

        assert _device_entry(hass, device).model == expected_model

    @pytest.mark.parametrize(("devtype", "variant"), VARIANT_CASES, ids=VARIANT_IDS)
    def test_v3_variant_resolved_name_matches_appendix(
        self,
        mock_switch_version_devices_2_2_2_to_2_2_7: list,
        devtype: str,
        variant: str,
    ):
        """V3 解析后的 name 等于附录 3.1 名称，model 与 fullCls 一致。〔附录〕p77、p79。"""
        devices = mock_switch_version_devices_2_2_2_to_2_2_7
        device = _find_variant(devices, devtype, variant)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[devtype][variant]
        expected_model = devtype if variant == "base" else f"{devtype}_{variant}"
        assert result.device_config.model == expected_model
