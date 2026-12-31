"""
规格基线 2.2.3 开关控制器系列逐 IO 测试（SL_S、SL_SPWM、SL_P_SW）。

依据：规格基线 PDF p12-13（2.2.3 表与 SL_P_SW 点动 Note）、附录 3.1（p79 名称、
p77 SL_P_SW 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录 3.1 名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B3 夹具（经 setup_integration_switches_2_2_2_to_2_2_7 装载 15 个型号
  各一台，本文件取 SL_S、SL_SPWM、SL_P_SW）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
)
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
# === 规格基线 2.2.3 参数表 ===
# ============================================================================

# SL_P_SW 的 P1..P9：开关（switch）与点动按钮（button）各 9 个。〔基线〕p13。
PSW_IOS = [f"P{index}" for index in range(1, 10)]

# 附录 3.1 名称。〔附录〕p77（SL_P_SW）、p79（SL_S、SL_SPWM）。
SPEC_NAMES = {
    "SL_S": "开关智控器",
    "SL_SPWM": "可调亮度开关智控器",
    "SL_P_SW": "九路开关控制器",
}

# 规格基线下发命令字面值。
TYPE_ON = 0x81  # 打开：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭：type=0x80,val=0
TYPE_SET_ON = 207  # 打开并设置亮度：type=207,val=亮度值 [0,255]
TYPE_SET_OFF = 206  # 关闭并设置亮度：type=206,val=亮度值 [0,255]
TYPE_PRESS = 0x89  # 点动（打开并持续一段时间后自动关闭）：type=0x89,val=100ms 数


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


# ============================================================================
# === SL_S：P2 开关 ===
# ============================================================================


class TestSwitchControllerS:
    """SL_S P2：PDF p12 的属性值描述单元格为空，状态按 type%2 读取〔推论〕。"""

    async def test_s1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """S1 初始装载：工厂 {0x81, val 0} → on。〔推论〕属性值描述为空，同系列按 type%2。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")

        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # 〔推论〕按 type%2 读取：奇数 → 打开，val 忽略
            ({"type": 0x81, "val": 1}, STATE_ON),
            ({"type": 0x81, "val": 0}, STATE_ON),
            ({"type": 0x01, "val": 0}, STATE_ON),
            # 〔推论〕按 type%2 读取：偶数 → 关闭，val 忽略
            ({"type": 0x80, "val": 0}, STATE_OFF),
            ({"type": 0x80, "val": 1}, STATE_OFF),
            ({"type": 0x00, "val": 1}, STATE_OFF),
        ],
        ids=[
            "odd-0x81-val1-on",
            "odd-0x81-val0-on",
            "odd-0x01-on",
            "even-0x80-val0-off",
            "even-0x80-val1-off",
            "even-0x00-off",
        ],
    )
    async def test_s2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
        expected_state: str,
    ):
        """S2 逐实体信号：按 type 奇偶判定开关。〔推论〕

        先推送与期望相反的下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 1}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, "P2", opposite_io)
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "P2", io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_s3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """S3 全局刷新：hub 整表替换，先 {0x80, 0} → off，再 {0x81, 1} → on。〔推论〕"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("SL_S", "P2", {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("SL_S", "P2", {"type": 0x81, "val": 1}),
        )
        assert _state(hass, entity_id).state == STATE_ON
        # 夹具对象仍为工厂值 {0x81, 0}。
        assert _find_device(loaded_devices, "SL_S")["data"]["P2"]["val"] == 0

    async def test_s4_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """S4 打开下发：type=0x81,val=1。〔基线〕p12「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P2", 0x81, 1)

    async def test_s5_turn_off_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """S5 关闭下发：type=0x80,val=0。〔基线〕p12「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P2", 0x80, 0)

    async def test_s6_missing_device_unavailable_and_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """S6 缺设备 → unavailable；表恢复后全局刷新 → on；再缺设备后推送 → 仍不可用，回到表里后带着推送值。

        〔配置〕设备缺失即不可用，推送不恢复，回到设备表后恢复。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device("SL_S")
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        assert _state(hass, entity_id).state == STATE_ON

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device("SL_S")
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, "P2", {"type": 0x80, "val": 0})
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, entity_id).state == STATE_OFF

    async def test_s7_registry_and_name(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """S7 实体注册表恰为 {(switch, P2)}；model 为 SL_S；解析名称为附录 3.1 名称。

        〔基线〕IO idx 列；名称〔附录〕p79。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_S")

        assert _registry_entities(hass, device) == {
            (SWITCH_DOMAIN, _unique_id(device, "P2"))
        }
        assert _device_entry(hass, device).model == "SL_S"
        result = get_device_resolver().resolve_device_config(device)
        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES["SL_S"]


# ============================================================================
# === SL_SPWM：P1 可调亮度开关 ===
# ============================================================================


class TestDimmableSwitchControllerSPWM:
    """SL_SPWM P1：type%2 判开关，val 为亮度 [0,255]（0 最暗、255 最亮）。"""

    async def test_p1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """P1 初始：工厂 {0x81, 128} → on、brightness 128、color_mode brightness。

        〔基线〕type%2==1 打开；val 为亮度值，亮度 0-255 与 HA 同区间。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 128
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS
        assert set(state.attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {
            ColorMode.BRIGHTNESS
        }

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_brightness"),
        [
            # 〔基线〕type%2==1 打开；val 为亮度值
            ({"type": 0x81, "val": 200}, STATE_ON, 200),
            # 〔基线〕亮度区间端点 [0,255]
            ({"type": 0x81, "val": 0}, STATE_ON, 0),
            ({"type": 0x81, "val": 255}, STATE_ON, 255),
            # 〔基线〕type%2==0 关闭（关灯态只断言 state）
            ({"type": 0x80, "val": 200}, STATE_OFF, None),
            ({"type": 0x80, "val": 0}, STATE_OFF, None),
        ],
        ids=[
            "odd-val200-on",
            "odd-val0-on",
            "odd-val255-on",
            "even-val200-off",
            "even-val0-off",
        ],
    )
    async def test_p2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
        expected_state: str,
        expected_brightness: int | None,
    ):
        """P2 逐实体信号：开关按 type 奇偶、亮度取 val。

        先推送与期望相反的状态，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 100}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, "P1", opposite_io)
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "P1", io_data)
        state = _state(hass, entity_id)
        assert state.state == expected_state
        if expected_state == STATE_ON:
            assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
            assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.BRIGHTNESS

    async def test_p3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """P3 全局刷新：hub 整表替换，先 {0x81, 77} → on、brightness 77；
        再 {0x80, 0} → off。〔基线〕；装载时的夹具对象不变（仍为 128）。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("SL_SPWM", "P1", {"type": 0x81, "val": 77}),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 77

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("SL_SPWM", "P1", {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert _find_device(loaded_devices, "SL_SPWM")["data"]["P1"]["val"] == 128

    async def test_p4_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """P4 打开下发：type=0x81；val=1。〔基线〕p13「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", 0x81, 1)

    async def test_p5_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """P5 打开并设置亮度：type=207；val=亮度值 [0,255]。〔基线〕p13。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, brightness=200
        )

        _assert_single_command(mock_client, device, "P1", 207, 200)

    async def test_p6_turn_off_with_known_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """P6 关闭（亮度已知 128）：type=206；val=128，即「关闭并设置亮度」。

        〔基线〕p13「关闭并设置亮度，则下发 type=206；val=亮度值」；
        取当前已知亮度作为设置值〔推论〕，保留亮度设置。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", 206, 128)

    async def test_p7_turn_off_with_unknown_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """P7 关闭（亮度未知）：当前 {0x81}（无 val）→ type=0x80；val=0。

        〔基线〕p13「关闭，则下发」；亮度未知时无设置值可带，退回普通关闭〔推论〕。
        逐实体信号按整 IO 替换，推送 {0x81}（不带 val）即得到未知亮度。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"type": 0x81})
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", 0x80, 0)

    async def test_p8_optimistic_on_then_off_keeps_brightness(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """P8 先 turn_on(brightness=200) 再 turn_off() → (207, 200)、(206, 200)。

        〔基线〕p13；打开并设置亮度后当前亮度即 200〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, brightness=200
        )
        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        assert mock_client.async_send_single_command.call_args_list == [
            call(device["agt"], device["me"], "P1", 207, 200),
            call(device["agt"], device["me"], "P1", 206, 200),
        ]

    async def test_p9_missing_device_unavailable_and_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """P9 缺设备 → unavailable；表恢复后全局刷新 → on；再缺设备后推送 → 仍不可用，回到表里后带着推送值。

        〔配置〕设备缺失即不可用，推送不恢复，回到设备表后恢复。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device("SL_SPWM")
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        assert _state(hass, entity_id).state == STATE_ON

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device("SL_SPWM")
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, "P1", {"type": 0x81, "val": 64})
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 64

    async def test_p10_registry_and_name(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """P10 实体注册表恰为 {(light, P1)}；model 为 SL_SPWM；名称为附录 3.1 名称。

        〔基线〕IO idx 列；名称〔附录〕p79。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_SPWM")

        assert _registry_entities(hass, device) == {
            (LIGHT_DOMAIN, _unique_id(device, "P1"))
        }
        assert _device_entry(hass, device).model == "SL_SPWM"
        result = get_device_resolver().resolve_device_config(device)
        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES["SL_SPWM"]


# ============================================================================
# === SL_P_SW：P1..P9 九路开关控制器 ===
# ============================================================================


class TestNineSwitchControllerPSW:
    """SL_P_SW P1..P9：type%2 判开关；最新版本另支持点动 type=0x89。"""

    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w1_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        sub_key: str,
    ):
        """W1 初始装载：工厂奇数口 {0x81, 1} → on，偶数口 {0x80, 0} → off。

        〔基线〕type%2==1 表示处于打开状态；type%2==0 表示处于关闭状态。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        expected = STATE_ON if int(sub_key[1:]) % 2 == 1 else STATE_OFF
        assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # 〔基线〕type%2==1 打开 / type%2==0 关闭
            ({"type": 0x81, "val": 1}, STATE_ON),
            ({"type": 0x80, "val": 0}, STATE_OFF),
            # 〔推论〕按 type%2 规则构造：奇数 0x01 → 打开，偶数 0x00 → 关闭
            ({"type": 0x01, "val": 0}, STATE_ON),
            ({"type": 0x00, "val": 1}, STATE_OFF),
        ],
        ids=["odd-0x81-on", "even-0x80-off", "odd-0x01-on", "even-0x00-off"],
    )
    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """W2 逐实体信号：按 type 奇偶判定开关。

        先推送与期望相反的下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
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

    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        sub_key: str,
    ):
        """W3 全局刷新：hub 整表替换，该 IO 先 {0x81, 1} → on，再 {0x80, 0} → off。

        〔基线〕type%2；装载时的夹具对象不变。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("SL_P_SW", sub_key, {"type": 0x81, "val": 1}),
        )
        assert _state(hass, entity_id).state == STATE_ON

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("SL_P_SW", sub_key, {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF
        expected_loaded_type = TYPE_ON if int(sub_key[1:]) % 2 == 1 else TYPE_OFF
        assert (
            _find_device(loaded_devices, "SL_P_SW")["data"][sub_key]["type"]
            == expected_loaded_type
        )

    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w4_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """W4 打开下发：type=0x81；val=1。〔基线〕p13「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w5_turn_off_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """W5 关闭下发：type=0x80；val=0。〔基线〕p13「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w6_button_press_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """W6 按钮按下：type=0x89；val=2（持续 200ms 后自动关闭）。

        〔基线〕p13 Note：「设置 P1 打开持续 200ms 自动关闭，则下发 type=0x89,val=2」，
        单位为 100ms；每个 Pn 一个 button 实体，固定 val=2〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        entity_id = _entity_id(hass, BUTTON_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, BUTTON_DOMAIN, SERVICE_PRESS, entity_id)

        _assert_single_command(mock_client, device, sub_key, TYPE_PRESS, 2)

    @pytest.mark.parametrize(
        ("duration", "expected_val"),
        [
            # 〔基线〕p13 Note：持续 1s → val=10；持续 2.5s → val=25（单位 100ms）
            (1000, 10),
            (2500, 25),
        ],
        ids=["duration-1000ms-val10", "duration-2500ms-val25"],
    )
    async def test_w7_press_switch_service(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        duration: int,
        expected_val: int,
    ):
        """W7 lifesmart_iot.press_switch 点动服务：type=0x89；val=duration/100ms。

        〔基线〕p13 Note 的 1s、2.5s 例值；服务名与 duration 参数〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            DOMAIN,
            "press_switch",
            {"duration": duration},
            target={"entity_id": entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, "P1", TYPE_PRESS, expected_val)

    @pytest.mark.parametrize("sub_key", PSW_IOS)
    async def test_w8_missing_device_unavailable_and_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        sub_key: str,
    ):
        """W8 缺设备 → switch 与 button 均 unavailable；表恢复后全局刷新 → switch
        回到工厂状态；再缺设备后推送 → 仍不可用，回到表里后 switch 带着推送值。〔配置〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")
        switch_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        button_id = _entity_id(hass, BUTTON_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device("SL_P_SW")
        )
        assert _state(hass, switch_id).state == STATE_UNAVAILABLE
        assert _state(hass, button_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        expected = STATE_ON if int(sub_key[1:]) % 2 == 1 else STATE_OFF
        assert _state(hass, switch_id).state == expected

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device("SL_P_SW")
        )
        assert _state(hass, switch_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 1})
        assert hass.states.get(switch_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        assert _state(hass, switch_id).state == STATE_ON

    async def test_w9_registry_and_name(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """W9 实体注册表恰为 9 个 switch + 9 个 button（P1..P9）；model 为 SL_P_SW；
        名称为附录 3.1 名称。〔基线〕IO idx 列；button 为点动配置〔配置〕；名称〔附录〕p77。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, "SL_P_SW")

        expected = {
            (domain, _unique_id(device, sub_key))
            for domain in (SWITCH_DOMAIN, BUTTON_DOMAIN)
            for sub_key in PSW_IOS
        }
        assert len(expected) == 18
        assert _registry_entities(hass, device) == expected
        assert _device_entry(hass, device).model == "SL_P_SW"
        result = get_device_resolver().resolve_device_config(device)
        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES["SL_P_SW"]
