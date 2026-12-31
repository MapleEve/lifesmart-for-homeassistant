"""
规格基线 2.2.14 星玉情景面板逐 IO 测试（SL_SW_NS6）。

依据：规格基线 PDF p23-24（2.2.14 表：P1~P6 情景开关/普通开关、P7 面板上 P1~P6
开关功能设置及 EpSet 的 nonVolatile 注意事项）、附录 3.1（p79 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录 3.1 名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B4 工厂（经 setup_integration_switches_2_2_8_to_2_2_14 装载 8 个型号
  各一台，本文件取 SL_SW_NS6）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)；
- P7 按键功能的读写与 nonVolatile 见 test_spec_writable_settings.py（p24）。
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
# === 规格基线 2.2.14 参数表 ===
# ============================================================================

DEVTYPE = "SL_SW_NS6"

# 开关 IO：P1~P6。〔基线〕p23 IO idx 列「P1~P6」。
SWITCH_KEYS = ("P1", "P2", "P3", "P4", "P5", "P6")
# 六个开关 IO：(domain, sub_key)。P7 的按键功能见 test_spec_writable_settings.py。
ALL_IOS = [(SWITCH_DOMAIN, sub_key) for sub_key in SWITCH_KEYS]
ALL_IO_IDS = [f"{domain}-{sub_key}" for domain, sub_key in ALL_IOS]

# 附录 3.1 名称（p79；⽟→玉、⾯→面 按部首码位归一）。〔附录〕
SPEC_NAME = "星玉情景面板"

# 规格基线下发命令字面值。〔基线〕p23 打开 type=0x81,val=1；关闭 type=0x80,val=0；
# p24 下发配置 type=0xff,val=bit0~bit23 按对应 Px 配置值合并的一个数值。
TYPE_ON = 0x81
TYPE_OFF = 0x80


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_SW_NS6。"""
    matched = [device for device in devices if device["devtype"] == DEVTYPE]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}"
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
    sub_key: str,
    command_type: int,
    val: int,
    **kwargs: Any,
) -> None:
    """断言恰好下发一条命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int。

    kwargs 为额外的关键字实参（如 non_volatile=True）。
    """
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], sub_key, command_type, val, **kwargs
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"


async def _service_call(
    hass: HomeAssistant, domain: str, service: str, entity_id: str, **service_data: Any
) -> None:
    """调用实体服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        domain,
        service,
        {ATTR_ENTITY_ID: entity_id, **service_data},
        blocking=True,
    )


def _factory_state(sub_key: str) -> str:
    """工厂初始状态：P2、P4、P6 的 type 为偶数（关），其余 type 为奇数（开）。"""
    return STATE_OFF if sub_key in ("P2", "P4", "P6") else STATE_ON


def _assert_factory_state(
    hass: HomeAssistant, domain: str, entity_id: str, sub_key: str
) -> None:
    """断言开关回到工厂状态：按 type 奇偶。"""
    assert domain == SWITCH_DOMAIN
    assert _state(hass, entity_id).state == _factory_state(sub_key)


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
# === P1~P6 情景开关（switch，6 个 IO） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestScenePanelSwitchIO:
    """P1~P6：type%2==1 表示打开、type%2==0 表示关闭，均忽略 val 值。"""

    @pytest.mark.parametrize("sub_key", SWITCH_KEYS)
    async def test_s1_initial_state(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        sub_key: str,
    ):
        """S1 初始：工厂 P2、P4、P6 为 {0x80, val 1} → off，其余为 {0x81, val 0} → on。

        〔基线〕type%2 且忽略 val：0x81 配 val 0 仍为打开、0x80 配 val 1 仍为关闭。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        assert _state(hass, entity_id).state == _factory_state(sub_key)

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
    @pytest.mark.parametrize("sub_key", SWITCH_KEYS)
    async def test_s2_s6_entity_update(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """S2–S6 逐实体信号：按 type 奇偶判定开关，忽略 val。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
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

    @pytest.mark.parametrize("sub_key", SWITCH_KEYS)
    async def test_s7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        sub_key: str,
    ):
        """S7 全局刷新：hub 整表替换，该 IO 先 {0x81, 0} → on，再 {0x80, 1} → off。

        〔基线〕type%2 且忽略 val；装载时交给 hub 的设备列表（夹具对象）不变。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(sub_key, {"type": 0x81, "val": 0})
        )
        assert _state(hass, entity_id).state == STATE_ON

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(sub_key, {"type": 0x80, "val": 1})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        # 夹具对象仍为工厂值（P2、P4、P6 为 0x80，其余 0x81）：状态只可能来自 hub 当前表。
        expected_loaded_type = TYPE_OFF if sub_key in ("P2", "P4", "P6") else TYPE_ON
        assert device["data"][sub_key]["type"] == expected_loaded_type

    @pytest.mark.parametrize("sub_key", SWITCH_KEYS)
    async def test_s8_turn_on_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """S8 打开下发：type=0x81,val=1。〔基线〕p23「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize("sub_key", SWITCH_KEYS)
    async def test_s9_turn_off_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """S9 关闭下发：type=0x80,val=0。〔基线〕p23「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)


# ============================================================================
# === 可用性（switch 与 number 全部 7 个 IO） ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestScenePanelAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    async def test_a1_missing_device_makes_all_switches_unavailable(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 开关实体均 unavailable；
        表恢复后全局刷新 → 均回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entities = [
            (domain, sub_key, _entity_id(hass, domain, device, sub_key))
            for domain, sub_key in ALL_IOS
        ]
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        assert len(entities) == 6
        for _, _, entity_id in entities:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE, entity_id

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_8_to_2_2_14)
        for domain, sub_key, entity_id in entities:
            _assert_factory_state(hass, domain, entity_id, sub_key)

    @pytest.mark.parametrize(("domain", "sub_key"), ALL_IOS, ids=ALL_IO_IDS)
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        domain: str,
        sub_key: str,
    ):
        """A2 缺设备后该 IO 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, domain, device, sub_key)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_switches_2_2_8_to_2_2_14, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 0})
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(("domain", "sub_key"), ALL_IOS, ids=ALL_IO_IDS)
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        domain: str,
        sub_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该 IO → unknown（不是 unavailable）；
        该 IO 重新出现后全局刷新 → 回到工厂状态。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, domain, device, sub_key)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(hass, entry, _drop_io(sub_key))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_8_to_2_2_14)
        _assert_factory_state(hass, domain, entity_id, sub_key)


# ============================================================================
# === 设备层：实体注册表、model 与名称 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestScenePanelDeviceLevel:
    """SL_SW_NS6 一台：6 个 switch 与 6 个 select，model 为 SL_SW_NS6。"""

    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """G1 实体注册表集合恰为 {(switch, P1..P6)} ∪ {(select, P7_key1..6)}，共 12 个实体。

        〔基线〕IO idx 列；平台归属〔配置〕；unique_id 取生产公式。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        expected = {
            (domain, _unique_id(device, sub_key)) for domain, sub_key in ALL_IOS
        } | {("select", _unique_id(device, f"P7_key{key}")) for key in range(1, 7)}

        actual = _registry_entities(hass, device)

        assert actual == expected
        assert len(actual) == 12

    async def test_g2_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_SW_NS6。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


class TestScenePanelNames:
    """SL_SW_NS6：解析名称（不装载集成）。"""

    def test_g3_resolved_name_matches_appendix(
        self, mock_switch_devices_2_2_8_to_2_2_14: list
    ):
        """G3 解析名称等于附录 3.1 名称，model 为 SL_SW_NS6。〔附录〕p79。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE
