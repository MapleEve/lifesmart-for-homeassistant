"""
规格基线 2.2.7 随心按键（CUBE Clicker2）逐 IO 测试（SL_SC_BB_V2）。

依据：规格基线 PDF p17（2.2.7 表：P1 按键状态、P2 电量）、附录 3.1（p77 名称）、
附录 3.5.1（IO 实际值换算）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.1 名称、3.5.1 换算）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B3 夹具（经 setup_integration_switches_2_2_2_to_2_2_7 装载 15 个型号
  各一台，本文件取 SL_SC_BB_V2：P1 {type 1, val 1}、P2 {type 0, val 3000, v 90}）；
- event 实体只在收到该 IO 的逐实体推送时触发，初次装载与全局刷新只更新可用性；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.components.event import DOMAIN as EVENT_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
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

DEVTYPE = "SL_SC_BB_V2"
SPEC_NAME = "随心按键"  # 〔附录〕3.1 p77

# 〔基线〕p17：val 1 单击事件、2 双击事件、255 长按事件（只在 type%2==1 时有效）。
EVENT_TYPE_BY_VAL = {
    1: "button_press",
    2: "button_double_press",
    255: "button_long_press",
}
ODD_TYPES = [1, 129]  # type%2==1：有按键事件产生
EVEN_TYPES = [0, 128]  # type%2==0：按键事件消失，val 无效
EVENT_VALS = [1, 2, 255]

FIRE_CASES = [(odd_type, val) for odd_type in ODD_TYPES for val in EVENT_VALS]
FIRE_IDS = [f"type{odd_type}-val{val}" for odd_type, val in FIRE_CASES]
SILENT_CASES = [(even_type, val) for even_type in EVEN_TYPES for val in EVENT_VALS]
SILENT_IDS = [f"type{even_type}-val{val}" for even_type, val in SILENT_CASES]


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
# === P1 按键状态（event） ===
# ============================================================================


class TestCubeClicker2ButtonEvent:
    """P1：type%2==1 有按键事件产生（val 1 单击、2 双击、255 长按），
    type%2==0 按键事件消失（val 无效）。"""

    async def test_e1_startup_state_unknown_and_no_event_fired(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """E1 启动态：设备数据里 P1 已是 {type 1, val 1}，装载不补发事件 → unknown。

        〔推论〕按键是瞬时事件，装载时的值不代表刚发生的按下；
        event_types 三种事件、device_class 为 button〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")
        state = _state(hass, entity_id)

        assert state.state == STATE_UNKNOWN
        assert set(state.attributes["event_types"]) == set(EVENT_TYPE_BY_VAL.values())
        assert state.attributes["device_class"] == "button"
        assert state.attributes.get("event_type") is None

    @pytest.mark.parametrize(("odd_type", "val"), FIRE_CASES, ids=FIRE_IDS)
    async def test_e2_odd_type_fires_event_by_val(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        odd_type: int,
        val: int,
    ):
        """E2 type 为奇数（1、129）：val 1/2/255 分别触发单击/双击/长按事件。

        〔基线〕p17：type%2==1 表示有按键事件产生；val 1 单击、2 双击、255 长按。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")

        await _push_entity_update(hass, device, "P1", {"type": odd_type, "val": val})

        state = _state(hass, entity_id)
        assert state.state != STATE_UNKNOWN
        assert state.attributes["event_type"] == EVENT_TYPE_BY_VAL[val]
        assert state.attributes["value"] == val
        assert state.attributes["device_type"] == DEVTYPE
        assert state.attributes["sub_key"] == "P1"

    @pytest.mark.parametrize(("even_type", "val"), SILENT_CASES, ids=SILENT_IDS)
    async def test_e3_even_type_does_not_fire(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        even_type: int,
        val: int,
    ):
        """E3 type 为偶数（0、128）：val 1/2/255 均不触发事件，状态保持 unknown。

        〔基线〕p17：type%2==0 表示按键事件消失；val 只在 type%2==1 才有效。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")

        await _push_entity_update(hass, device, "P1", {"type": even_type, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_UNKNOWN
        assert state.attributes.get("event_type") is None

    @pytest.mark.parametrize(
        "io_data",
        [
            # 〔推论〕基线只定义 val 1、2、255：奇数 type 配其余值不映射到事件
            {"type": 1, "val": 0},
            {"type": 1, "val": 3},
            {"type": 129, "val": 254},
            # 〔推论〕奇数 type 缺 val：无事件类型可映射
            {"type": 1},
        ],
        ids=["val-0", "val-3", "val-254", "no-val"],
    )
    async def test_e4_odd_type_with_undefined_val_does_not_fire(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
    ):
        """E4 奇数 type 配基线未定义的 val（或缺 val）不触发事件。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")

        await _push_entity_update(hass, device, "P1", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_e5_event_disappearing_keeps_last_event(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """E5 先单击触发，再 type 偶数（事件消失）不触发：状态仍为上次事件的时间戳。

        〔基线〕p17：type%2==0 表示按键事件消失。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")

        await _push_entity_update(hass, device, "P1", {"type": 1, "val": 1})
        fired_at = _state(hass, entity_id).state
        assert fired_at != STATE_UNKNOWN

        await _push_entity_update(hass, device, "P1", {"type": 0, "val": 1})

        state = _state(hass, entity_id)
        assert state.state == fired_at
        assert state.attributes["event_type"] == "button_press"

    async def test_e6_global_refresh_updates_availability_only(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """E6 全局刷新不触发事件：hub 表里 P1 为 {1, 1}（或换成 {129, 255}）→ 仍 unknown；
        触发过一次后再刷新，状态保持上次事件的时间戳。〔推论〕刷新不合成事件。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(DEVTYPE, "P1", {"type": 129, "val": 255}),
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _push_entity_update(hass, device, "P1", {"type": 1, "val": 2})
        fired_at = _state(hass, entity_id).state
        assert fired_at != STATE_UNKNOWN

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(DEVTYPE, "P1", {"type": 129, "val": 255}),
        )
        state = _state(hass, entity_id)
        assert state.state == fired_at
        assert state.attributes["event_type"] == "button_double_press"

    async def test_e7_missing_device_unavailable_and_odd_push_while_missing_and_fires(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """E7 缺设备 → unavailable；表恢复后全局刷新 → 回到 unknown 且不触发；
        再缺设备后奇数 type 推送 → 仍不可用，回到表里后可见已触发事件。〔配置〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, EVENT_DOMAIN, device, "P1")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device(DEVTYPE)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device(DEVTYPE)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, "P1", {"type": 129, "val": 255})
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        state = _state(hass, entity_id)
        assert state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        assert state.attributes["event_type"] == "button_long_press"


# ============================================================================
# === P2 电量（sensor） ===
# ============================================================================


class TestCubeClicker2BatterySensor:
    """P2：val 为原始电压值，v 为剩余电量百分比 [0,100]（由 val 换算，R）。"""

    async def test_b1_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """B1 初始：工厂 {type 0, val 3000, v 90} → 90、单位 %、device_class battery。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换；单位与设备类〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")

        assert _float_state(hass, entity_id) == 90
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "%"
        assert attributes.get("device_class") == "battery"

    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：有 v 取 v（0 也算存在）
            ({"type": 0, "val": 3000, "v": 55}, 55.0),
            ({"type": 0, "val": 3000, "v": 0}, 0.0),
        ],
        ids=["v-55", "v-0"],
    )
    async def test_b2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
        expected: float,
    ):
        """B2 逐实体信号：有 v 取 v，忽略 val。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")

        await _push_entity_update(hass, device, "P2", io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(
        "io_data",
        [{"type": 0, "val": 88}, {"type": 0x08, "val": 870}, {"val": 3000}],
        ids=["type-0", "type-0x08", "no-type"],
    )
    async def test_b2b_entity_update_without_v_is_unknown(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
    ):
        """B2b 逐实体信号：没有 v 时电量未知，不把 val 当百分比。

        〔基线〕p17：val 是原始电压值，v 才是剩余电量百分比，PDF 没有给出换算公式。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")

        await _push_entity_update(hass, device, "P2", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_b3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """B3 全局刷新：hub 整表替换，先 {v 42} → 42；再缺 v → unknown。

        〔基线〕p17；装载时的夹具对象不变（仍为 v 90）。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(DEVTYPE, "P2", {"type": 0, "val": 3000, "v": 42}),
        )
        assert _float_state(hass, entity_id) == 42

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(DEVTYPE, "P2", {"type": 0, "val": 64}),
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        assert _find_device(loaded_devices, DEVTYPE)["data"]["P2"]["v"] == 90

    async def test_b4_missing_device_unavailable_and_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """B4 缺设备 → unavailable；表恢复后全局刷新 → 90；再缺设备后推送 → 仍不可用，回到表里后带着推送值。

        〔配置〕设备缺失即不可用，推送不恢复，回到设备表后恢复。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P2")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device(DEVTYPE)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        assert _float_state(hass, entity_id) == 90

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device(DEVTYPE)
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(
            hass, device, "P2", {"type": 0, "val": 3000, "v": 33}
        )
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _float_state(hass, entity_id) == 33


# ============================================================================
# === 设备层 ===
# ============================================================================


class TestCubeClicker2DeviceLevel:
    """SL_SC_BB_V2：实体注册表集合、设备注册表 model 与解析名称。"""

    async def test_g1_entity_registry_set(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """G1 实体注册表恰为 1 个 event（P1）+ 1 个 sensor（P2）。〔基线〕IO idx 列。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)

        assert _registry_entities(hass, device) == {
            (EVENT_DOMAIN, _unique_id(device, "P1")),
            (SENSOR_DOMAIN, _unique_id(device, "P2")),
        }

    async def test_g2_device_registry_model(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_SC_BB_V2。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)

        assert _device_entry(hass, device).model == DEVTYPE

    def test_g3_resolved_name(self, mock_switch_devices_2_2_2_to_2_2_7: list):
        """G3 解析名称等于附录 3.1 名称「随心按键」。〔附录〕p77。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAME
