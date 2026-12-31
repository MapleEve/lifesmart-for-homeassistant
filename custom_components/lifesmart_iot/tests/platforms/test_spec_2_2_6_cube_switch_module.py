"""
规格基线 2.2.6 奇点开关模块（CUBE Switch Module）逐 IO 测试（3 个型号）。

型号：SL_SW_MJ3（P1-P3）、SL_SW_MJ2（P1-P2）、SL_SW_MJ1（P1）。
依据：规格基线 PDF p17（2.2.6 表）、附录 3.1（p78 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录 3.1 名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B3 夹具（经 setup_integration_switches_2_2_2_to_2_2_7 装载 15 个型号
  各一台，本文件取 SL_SW_MJ3/MJ2/MJ1）；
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
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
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
# === 规格基线 2.2.6 参数表 ===
# ============================================================================

# devtype -> 开关 IO。〔基线〕p17 的 IO idx 列。
SPEC_IOS_2_2_6: dict[str, tuple[str, ...]] = {
    "SL_SW_MJ3": ("P1", "P2", "P3"),
    "SL_SW_MJ2": ("P1", "P2"),
    "SL_SW_MJ1": ("P1",),
}
ALL_DEVTYPES_2_2_6 = list(SPEC_IOS_2_2_6)

# 开关 IO：MJ3 的 3 个 + MJ2 的 2 个 + MJ1 的 1 个，共 6 个。
SWITCH_IOS = [
    (devtype, sub_key)
    for devtype in ALL_DEVTYPES_2_2_6
    for sub_key in SPEC_IOS_2_2_6[devtype]
]
SWITCH_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in SWITCH_IOS]

# 附录 3.1 名称（p78；部首码位按 R1 归一：⼀→一、⼆→二）。〔附录〕
SPEC_NAMES = {
    "SL_SW_MJ1": "奇点开关模块一键",
    "SL_SW_MJ2": "奇点开关模块二键",
    "SL_SW_MJ3": "奇点开关模块三键",
}

# 规格基线下发命令字面值。〔基线〕p17 打开 type=0x81,val=1；关闭 type=0x80,val=0。
TYPE_ON = 0x81
TYPE_OFF = 0x80


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    """按 devtype 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["devtype"] == devtype]
    assert len(matched) == 1, f"设备列表中应恰有一台 {devtype}"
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
# === 开关 IO（6 个 IO） ===
# ============================================================================


class TestCubeSwitchModuleIO:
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
        """S8 打开下发：type=0x81,val=1。〔基线〕p17「打开，则下发」。"""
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
        """S9 关闭下发：type=0x80,val=0。〔基线〕p17「关闭，则下发」。"""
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
# === 设备层 ===
# ============================================================================


class TestCubeSwitchModuleDeviceLevel:
    """3 个型号各一台：实体注册表集合、设备注册表 model 与解析名称。"""

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_6)
    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        devtype: str,
    ):
        """G1 实体注册表恰为各开关 IO 的 switch 实体，没有其它平台的实体。

        〔基线〕p17 IO idx 列只有开关口。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)

        assert _registry_entities(hass, device) == {
            (SWITCH_DOMAIN, _unique_id(device, sub_key))
            for sub_key in SPEC_IOS_2_2_6[devtype]
        }

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_6)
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

    @pytest.mark.parametrize("devtype", ALL_DEVTYPES_2_2_6)
    def test_g3_resolved_name(
        self, mock_switch_devices_2_2_2_to_2_2_7: list, devtype: str
    ):
        """G3 解析名称等于附录 3.1 名称。〔附录〕p78。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, devtype)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[devtype]
