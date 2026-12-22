"""
规格基线 2.2.5 动态调光开关（Dimmer Motion Controller）逐 IO 测试（SL_SW_DM1）。

依据：规格基线 PDF p14-17（2.2.5 表：P1 开关、P2 指示灯、P3 移动检测、P4 环境光照、
P5 调光设置、P6 动态设置；P5/P6 的 EpSet 注意事项）、附录 3.1（p78 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录 3.1 名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- V1 设备取自 B3 夹具（经 setup_integration_switches_2_2_2_to_2_2_7 装载 15 个型号
  各一台，本文件取 SL_SW_DM1 V1：fullCls「SL_SW_DM1_V1」）；V1/V2 版本用例经
  setup_integration_switches_2_2_2_to_2_2_7_versions 装载；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
)
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number.const import ATTR_VALUE, SERVICE_SET_VALUE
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
    EntityCategory,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart.core.client.local_tcp_client import LifeSmartTCPClient
from custom_components.lifesmart.core.client.protocol import LifeSmartPacketFactory
from custom_components.lifesmart.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart.core.const import (
    DOMAIN,
)
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart.core.resolver import get_device_resolver

from ..utils.helpers import get_attached_hub, get_loaded_entry_id

# ============================================================================
# === 规格基线 2.2.5 参数表 ===
# ============================================================================

DEVTYPE = "SL_SW_DM1"

# V1 的 7 个实体（domain, IO）。〔基线〕p14 IO idx 列；平台归属〔配置〕。
V1_ENTITIES = [
    (LIGHT_DOMAIN, "P1"),
    (SWITCH_DOMAIN, "P2"),
    (NUMBER_DOMAIN, "P2"),
    (BINARY_SENSOR_DOMAIN, "P3"),
    (SENSOR_DOMAIN, "P4"),
    (NUMBER_DOMAIN, "P5"),
    (NUMBER_DOMAIN, "P6"),
]
V1_ENTITY_IDS = [f"{domain}.{sub_key}" for domain, sub_key in V1_ENTITIES]
# V2（星玉调光开关）只共享前 3 个实体。〔配置〕版本差异覆盖。
V2_ENTITIES = V1_ENTITIES[:3]

# 附录 3.1 名称（p78；⽟→玉 按 R1 归一）。〔附录〕
SPEC_NAMES = {"V1": "动态调光开关", "V2": "星玉调光开关(可控硅)"}

# 规格基线下发命令字面值。
TYPE_ON = 0x81  # 打开：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭：type=0x80,val=0
TYPE_SET_ON = 207  # P1 打开并设置亮度：type=207,val=亮度值 [0,255]
TYPE_SET_OFF = 206  # P1 关闭并设置亮度：type=206,val=亮度值 [0,255]
TYPE_SET_INDICATOR = 223  # P2 设置指示灯亮度：type=223,val=[0,65535]
TYPE_CURRENT = 0xCE  # 夹具里 P5/P6 的当前 type；EpSet 取该 IO 当前的 type 值

# 夹具里 P5 的值：最大亮度 150、最小亮度 50。〔基线〕p15-16
FACTORY_P5_VAL = (150 << 24) | (50 << 16)
FACTORY_P6_VAL = 60  # 〔基线〕p16：bit0-7 动态锁定时间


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


def _find_variant(devices: list[dict[str, Any]], variant: str) -> dict[str, Any]:
    """在版本变体列表中取出 SL_SW_DM1 的 variant 设备。"""
    matched = [
        device
        for device in devices
        if device["devtype"] == DEVTYPE and _variant_of(device) == variant
    ]
    assert len(matched) == 1, f"变体列表中应恰有一台 {DEVTYPE} {variant}"
    return matched[0]


def _unique_id(device: dict[str, Any], sub_key: str) -> str:
    """按生产公式生成 IO 的 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_unique_id(domain: str, device: dict[str, Any], sub_key: str) -> str:
    """实体的 unique_id：灯是整机灯，沿用 main 的标识，不带 IO 后缀（main
    light.py:415-422）；其余实体带 IO 后缀。推送信号一律按 IO（见 _unique_id）。"""
    return _unique_id(device, "" if domain == LIGHT_DOMAIN else sub_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], sub_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _entity_unique_id(domain, device, sub_key)
    )
    assert (
        entity_id is not None
    ), f"{device['devtype']}/{device['me']} 的 {domain}.{sub_key} 实体应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, domain: str, entity_id: str) -> Any:
    """取已加载的实体对象。"""
    entity = hass.data["entity_components"][domain].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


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


def _entity_category(hass: HomeAssistant, entity_id: str) -> EntityCategory | None:
    """取实体注册表里登记的实体类别。"""
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None, f"{entity_id} 应在实体注册表中"
    return entry.entity_category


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


def _set_io(sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, DEVTYPE)["data"][sub_key] = dict(io_data)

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


def _expected_entities(
    device: dict[str, Any], entities: list[tuple[str, str]]
) -> set[tuple[str, str]]:
    """按 (domain, IO) 表算出应有的 (domain, unique_id) 集合。"""
    return {
        (domain, _entity_unique_id(domain, device, sub_key))
        for domain, sub_key in entities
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
# === P1 开关（light，亮度模式） ===
# ============================================================================


class TestDimmerLightP1:
    """P1：type%2 判开关，val 为亮度 [0,255]。"""

    async def test_l1_initial_state_and_capabilities(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """L1 初始：工厂 {0x81, 128} → on、brightness 128、color_mode brightness。

        〔基线〕p14：type%2==1 打开；val 为亮度值，范围 [0,255]。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        state = _state(hass, _entity_id(hass, LIGHT_DOMAIN, device, "P1"))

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
    async def test_l2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
        expected_state: str,
        expected_brightness: int | None,
    ):
        """L2 逐实体信号：开关按 type 奇偶、亮度取 val。

        先推送与期望相反的状态，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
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

    async def test_l3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """L3 全局刷新：hub 整表替换，先 {0x81, 77} → on、brightness 77；
        再 {0x80, 0} → off。〔基线〕；装载时的夹具对象不变（仍为 128）。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P1", {"type": 0x81, "val": 77}),
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 77

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P1", {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert _find_device(loaded_devices, DEVTYPE)["data"]["P1"]["val"] == 128

    async def test_l4_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """L4 打开下发：type=0x81；val=1。〔基线〕p14「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P1", 0x81, 1)

    async def test_l5_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """L5 打开并设置亮度：type=207；val=亮度值 [0,255]。〔基线〕p14。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id, brightness=200
        )

        _assert_single_command(mock_client, device, "P1", 207, 200)

    async def test_l6_turn_off_with_known_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """L6 关闭（亮度已知 128）：type=206；val=128，即「关闭并设置亮度」。

        〔基线〕p14「关闭并设置亮度，则下发 type=206；val=亮度值」；
        取当前已知亮度作为设置值〔推论〕，保留亮度设置。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", 206, 128)

    async def test_l7_turn_off_with_unknown_brightness_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """L7 关闭（亮度未知）：当前 {0x81}（无 val）→ type=0x80；val=0。

        〔基线〕p14「关闭，则下发」；亮度未知时无设置值可带，退回普通关闭〔推论〕。
        逐实体信号按整 IO 替换，推送 {0x81}（不带 val）即得到未知亮度。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"type": 0x81})
        assert _state(hass, entity_id).state == STATE_ON
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P1", 0x80, 0)


# ============================================================================
# === P2 指示灯（switch 与 number） ===
# ============================================================================


class TestIndicatorSwitchP2:
    """P2 指示灯开关：type%2==1 打开、type%2==0 关闭（配置类实体）。"""

    async def test_i1_initial_state_and_category(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """I1 初始：工厂 {0x81, 12825} → on；实体类别为 config。

        〔基线〕p14：type%2==1 表示处于打开状态；类别〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")

        assert _state(hass, entity_id).state == STATE_ON
        assert _entity_category(hass, entity_id) is EntityCategory.CONFIG

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # 〔基线〕type%2==1 打开 / type%2==0 关闭；val 为指示灯亮度，不参与判定〔推论〕
            ({"type": 0x81, "val": 12825}, STATE_ON),
            ({"type": 0x80, "val": 12825}, STATE_OFF),
            ({"type": 0x81, "val": 0}, STATE_ON),
            ({"type": 0x80, "val": 65535}, STATE_OFF),
        ],
        ids=["odd-on", "even-off", "odd-val0-on", "even-val65535-off"],
    )
    async def test_i2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
        expected_state: str,
    ):
        """I2 逐实体信号：按 type 奇偶判定开关。

        先推送与期望相反的下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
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

    async def test_i3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """I3 全局刷新：hub 整表替换，先 {0x80, 0} → off，再 {0x81, 1} → on。〔基线〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P2", {"type": 0x80, "val": 0}),
        )
        assert _state(hass, entity_id).state == STATE_OFF

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P2", {"type": 0x81, "val": 1}),
        )
        assert _state(hass, entity_id).state == STATE_ON

    async def test_i4_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """I4 打开下发：type=0x81；val=1。〔基线〕p14「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P2", 0x81, 1)

    async def test_i5_turn_off_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """I5 关闭下发：type=0x80；val=0。〔基线〕p14「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P2")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P2", 0x80, 0)


class TestIndicatorBrightnessNumberP2:
    """P2 指示灯亮度：val 为 16 位，bit8-15 开灯指示亮度、bit0-7 关灯指示亮度。"""

    async def test_n1_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """N1 初始：工厂 val 12825（开 50、关 25，PDF p14 示例）；范围 0-65535、步长 1；
        实体类别为 config。〔基线〕p14：val 可调范围 [0,65535]；类别〔配置〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        state = _state(hass, entity_id)

        assert float(state.state) == 12825
        assert (12825 >> 8, 12825 & 0xFF) == (50, 25)
        assert state.attributes["min"] == 0
        assert state.attributes["max"] == 65535
        assert state.attributes["step"] == 1
        assert _entity_category(hass, entity_id) is EntityCategory.CONFIG

    async def test_n2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """N2 逐实体信号：状态取 val，与 type 奇偶无关。〔基线〕p14。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")

        await _push_entity_update(hass, device, "P2", {"type": 0x80, "val": 513})
        assert _float_state(hass, entity_id) == 513

        await _push_entity_update(hass, device, "P2", {"type": 0x81, "val": 65535})
        assert _float_state(hass, entity_id) == 65535

    async def test_n3_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """N3 全局刷新：hub 整表替换，P2 val → 1000，再 → 0；夹具对象不变（仍为 12825）。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P2", {"type": 0x81, "val": 1000}),
        )
        assert _float_state(hass, entity_id) == 1000

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P2", {"type": 0x80, "val": 0}),
        )
        assert _float_state(hass, entity_id) == 0
        assert _find_device(loaded_devices, DEVTYPE)["data"]["P2"]["val"] == 12825

    async def test_n4_set_value_command(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
    ):
        """N4 设置指示灯亮度：type=223；val=12825（开 50、关 25）。〔基线〕p14 示例。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, NUMBER_DOMAIN, SERVICE_SET_VALUE, entity_id, **{ATTR_VALUE: 12825}
        )

        _assert_single_command(mock_client, device, "P2", 223, 12825)


# ============================================================================
# === P3 移动检测、P4 环境光照 ===
# ============================================================================


class TestMotionAndIlluminance:
    """P3 移动检测（val 0 没有检测到移动、1 有检测到移动）与 P4 环境光照（val 为 lux）。"""

    async def test_m1_motion_initial_state_and_device_class(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """M1 初始：工厂 val 1 → on；device_class motion。〔基线〕p14；设备类〔配置〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P3")
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        assert state.attributes.get("device_class") == "motion"

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # 〔基线〕val 0：没有检测到移动；val 1：有检测到移动
            ({"val": 0}, STATE_OFF),
            ({"val": 1}, STATE_ON),
        ],
        ids=["val-0-off", "val-1-on"],
    )
    async def test_m2_motion_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        io_data: dict,
        expected_state: str,
    ):
        """M2 逐实体信号：val 0 → off、val 1 → on。

        先推送与期望相反的值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P3")

        opposite_val = 0 if expected_state == STATE_ON else 1
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, "P3", {"val": opposite_val})
        assert _state(hass, entity_id).state == opposite_state

        await _push_entity_update(hass, device, "P3", io_data)
        assert _state(hass, entity_id).state == expected_state

    async def test_m3_motion_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """M3 全局刷新：hub 整表替换，P3 先 val 0 → off，再 val 1 → on。〔基线〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P3")
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _set_io("P3", {"val": 0})
        )
        assert _state(hass, entity_id).state == STATE_OFF

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _set_io("P3", {"val": 1})
        )
        assert _state(hass, entity_id).state == STATE_ON

    async def test_l1_illuminance_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """L1 初始：工厂 val 300 → 300、单位 lx、device_class illuminance。

        〔基线〕p14：val 表示原始光照值（单位 lux）；设备类〔配置〕；
        300 lux 取自工厂（PDF 无示例值，取定义域内值）〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")

        assert _float_state(hass, entity_id) == 300
        attributes = _state(hass, entity_id).attributes
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "lx"
        assert attributes.get("device_class") == "illuminance"

    async def test_l2_illuminance_entity_update_and_refresh(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """L2 逐实体信号 val → 1500；全局刷新 hub 整表替换 val → 80。〔基线〕p14。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")

        await _push_entity_update(hass, device, "P4", {"val": 1500})
        assert _float_state(hass, entity_id) == 1500

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_2_to_2_2_7,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io("P4", {"val": 80}),
        )
        assert _float_state(hass, entity_id) == 80


# ============================================================================
# === P5 调光设置、P6 动态设置（number，配置类，EpSet 取当前 type 且掉电保存） ===
# ============================================================================

CONFIG_NUMBERS = [
    ("P5", FACTORY_P5_VAL),
    ("P6", FACTORY_P6_VAL),
]
CONFIG_NUMBER_IDS = [sub_key for sub_key, _ in CONFIG_NUMBERS]


class TestDimmerConfigNumbers:
    """P5/P6 为 32 位整数配置口。

    〔基线〕p17 注意：执行 EpSet 命令修改 P5、P6 时，type 取该 IO 口当前的 type 值；
    其 nonVolatile 属性需要等于 1，否则掉电之后配置将会丢失。
    """

    @pytest.mark.parametrize(
        ("sub_key", "factory_val"), CONFIG_NUMBERS, ids=CONFIG_NUMBER_IDS
    )
    async def test_c1_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        sub_key: str,
        factory_val: int,
    ):
        """C1 初始：状态为 32 位原始整数；范围 0-4294967295、步长 1、输入框模式；
        实体类别为 config。〔基线〕p15-16 为 32bit 整数；模式与类别〔配置〕。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, sub_key)
        state = _state(hass, entity_id)

        assert float(state.state) == factory_val
        assert state.attributes["min"] == 0
        assert state.attributes["max"] == 4294967295
        assert state.attributes["step"] == 1
        assert state.attributes["mode"] == "box"
        assert _entity_category(hass, entity_id) is EntityCategory.CONFIG

    def test_c2_factory_values_match_spec_bit_fields(self):
        """C2 夹具值按位域解读：P5 最大亮度 150（bit24-31）、最小亮度 50（bit16-23）；
        P6 动态锁定时间 60（bit0-7）。〔基线〕p15-16。"""
        assert FACTORY_P5_VAL >> 24 == 150
        assert (FACTORY_P5_VAL >> 16) & 0xFF == 50
        assert FACTORY_P6_VAL & 0xFF == 60

    @pytest.mark.parametrize("sub_key", CONFIG_NUMBER_IDS)
    async def test_c3_entity_update_and_global_refresh(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        sub_key: str,
    ):
        """C3 逐实体信号取 val；全局刷新 hub 整表替换取新 val，夹具对象不变。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, sub_key)
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _push_entity_update(
            hass, device, sub_key, {"type": TYPE_CURRENT, "val": 4294967295}
        )
        assert _float_state(hass, entity_id) == 4294967295

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            entry,
            mock_switch_devices_2_2_2_to_2_2_7,
            _set_io(sub_key, {"type": TYPE_CURRENT, "val": 4242}),
        )
        assert _float_state(hass, entity_id) == 4242
        assert (
            _find_device(loaded_devices, DEVTYPE)["data"][sub_key]["type"]
            == TYPE_CURRENT
        )

    @pytest.mark.parametrize(
        ("sub_key", "factory_val"), CONFIG_NUMBERS, ids=CONFIG_NUMBER_IDS
    )
    async def test_c4_set_value_uses_current_type_and_non_volatile(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
        factory_val: int,
    ):
        """C4 云端设置：type 取 IO 当前上报的 type（夹具为 0xCE），带 nonVolatile。

        〔基线〕p17 注意；下发形态 (idx, type, val, non_volatile=True)〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, NUMBER_DOMAIN, SERVICE_SET_VALUE, entity_id, **{ATTR_VALUE: 123456}
        )

        _assert_single_command(
            mock_client, device, sub_key, TYPE_CURRENT, 123456, non_volatile=True
        )

    @pytest.mark.parametrize("sub_key", CONFIG_NUMBER_IDS)
    async def test_c5_type_follows_pushed_type(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """C5 动态 type：设备推送 {0x81, val} 后，下发的 type 随之变为 0x81。

        〔基线〕p17：type 取该 IO 口当前的 type 值，而不是固定常量。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"type": 0x81, "val": 77})
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, NUMBER_DOMAIN, SERVICE_SET_VALUE, entity_id, **{ATTR_VALUE: 654321}
        )

        _assert_single_command(
            mock_client, device, sub_key, 0x81, 654321, non_volatile=True
        )

    @pytest.mark.parametrize("sub_key", CONFIG_NUMBER_IDS)
    async def test_c6_missing_reported_type_raises_without_sending(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """C6 当前上报没有 type（推送 {val}）：无法取 type，抛 HomeAssistantError，不下发。

        〔基线〕p17：type 取该 IO 口当前的 type 值，没有当前 type 则不可下发〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, sub_key)
        await _push_entity_update(hass, device, sub_key, {"val": 100})
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(HomeAssistantError):
            await _service_call(
                hass,
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                entity_id,
                **{ATTR_VALUE: 123456},
            )

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize("sub_key", CONFIG_NUMBER_IDS)
    async def test_c7_local_tcp_client_rejects_non_volatile_without_packet(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
        mock_client: AsyncMock,
        sub_key: str,
    ):
        """C7 本地 TCP 客户端：没有掉电保存参数，抛 non_volatile_unsupported，
        不构造也不发送任何数据包。

        实体换成真实 LifeSmartTCPClient（_factory、_send_packet 为替身）。〔配置〕
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, sub_key)
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)
        tcp_client = LifeSmartTCPClient("127.0.0.1", 8888, "user", "password")
        tcp_client._factory = MagicMock(spec=LifeSmartPacketFactory)
        tcp_client._send_packet = AsyncMock(return_value=0)
        entity._client = tcp_client
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(
                hass,
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                entity_id,
                **{ATTR_VALUE: 123456},
            )

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "non_volatile_unsupported"
        tcp_client._factory.build_epset_packet.assert_not_called()
        tcp_client._factory.build_multi_epset_packet.assert_not_called()
        tcp_client._send_packet.assert_not_called()
        mock_client.async_send_single_command.assert_not_called()


# ============================================================================
# === 缺设备与设备层 ===
# ============================================================================


class TestDimmerDeviceLevel:
    """SL_SW_DM1 V1：缺设备恢复、实体注册表集合与名称。"""

    async def test_d1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """D1 缺设备：hub 整表替换去掉该设备 → 7 个实体均 unavailable；
        表恢复后全局刷新 → 均恢复可用。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_ids = [
            _entity_id(hass, domain, device, sub_key) for domain, sub_key in V1_ENTITIES
        ]
        entry = setup_integration_switches_2_2_2_to_2_2_7

        await _global_refresh_with_replaced_table(
            hass, entry, mock_switch_devices_2_2_2_to_2_2_7, _drop_device
        )
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE, entity_id

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_2_to_2_2_7)
        for entity_id in entity_ids:
            assert _state(hass, entity_id).state != STATE_UNAVAILABLE, entity_id

    async def test_d2_missing_device_push_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """D2 缺设备后 P1 的逐实体推送让 light 恢复可用并按推送值更新。

        〔配置〕core/entity.py 的 _handle_push 先置可用再更新。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)
        entity_id = _entity_id(hass, LIGHT_DOMAIN, device, "P1")

        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_2_to_2_2_7,
            mock_switch_devices_2_2_2_to_2_2_7,
            _drop_device,
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, "P1", {"type": 0x81, "val": 64})
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 64

    async def test_d3_registry_set_model_and_name(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7: ConfigEntry,
        mock_switch_devices_2_2_2_to_2_2_7: list,
    ):
        """D3 实体注册表恰为 7 个实体（light P1、switch P2、number P2、binary_sensor P3、
        sensor P4、number P5、number P6）；model 为 SL_SW_DM1_V1；名称为附录 3.1 名称。

        〔基线〕IO idx 列；平台归属〔配置〕；model 随 fullCls〔推论〕；名称〔附录〕p78。
        """
        device = _find_device(mock_switch_devices_2_2_2_to_2_2_7, DEVTYPE)

        assert _registry_entities(hass, device) == _expected_entities(
            device, V1_ENTITIES
        )
        assert len(V1_ENTITIES) == 7
        assert _device_entry(hass, device).model == "SL_SW_DM1_V1"
        result = get_device_resolver().resolve_device_config(device)
        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES["V1"]


# ============================================================================
# === 版本与兜底 ===
# ============================================================================


class TestDimmerVersions:
    """SL_SW_DM1 的 V1（动态调光开关）与 V2（星玉调光开关）。

    规格 "default_version": "V1"：缺失或未登记的版本回到动态调光开关的 IO 表（PM
    2026-12-22 对全部型号要求兜底，取代此前的严格报错）。
    """

    async def test_v1_v1_registers_seven_entities(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7_versions: ConfigEntry,
        mock_switch_version_devices_2_2_2_to_2_2_7: list,
    ):
        """V1 V1 变体注册 7 个实体，设备注册表 model 为 SL_SW_DM1_V1。〔基线〕p14。"""
        device = _find_variant(mock_switch_version_devices_2_2_2_to_2_2_7, "V1")

        assert _registry_entities(hass, device) == _expected_entities(
            device, V1_ENTITIES
        )
        assert _device_entry(hass, device).model == "SL_SW_DM1_V1"

    async def test_v2_v2_registers_three_shared_entities(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_2_to_2_2_7_versions: ConfigEntry,
        mock_switch_version_devices_2_2_2_to_2_2_7: list,
    ):
        """V2 V2 变体只注册 3 个共享实体（light P1、switch P2、number P2），
        没有 P3-P6 实体；设备注册表 model 为 SL_SW_DM1_V2。

        〔配置〕版本差异覆盖：V2 只保留根级共享平台；名称〔附录〕p78。
        """
        device = _find_variant(mock_switch_version_devices_2_2_2_to_2_2_7, "V2")

        assert _registry_entities(hass, device) == _expected_entities(
            device, V2_ENTITIES
        )
        assert len(V2_ENTITIES) == 3
        assert _device_entry(hass, device).model == "SL_SW_DM1_V2"

    @pytest.mark.parametrize("variant", ["V1", "V2"])
    def test_v3_resolved_name_matches_appendix(
        self, mock_switch_version_devices_2_2_2_to_2_2_7: list, variant: str
    ):
        """V3 解析后的 name 等于附录 3.1 名称，model 与 fullCls 一致。〔附录〕p78。"""
        device = _find_variant(mock_switch_version_devices_2_2_2_to_2_2_7, variant)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAMES[variant]
        assert result.device_config.model == f"SL_SW_DM1_{variant}"

    def test_v4_missing_full_cls_uses_v1_table(
        self, mock_switch_version_devices_2_2_2_to_2_2_7: list
    ):
        """V4 缺 fullCls：回到动态调光开关（V1）的 IO 表，不虚构版本。

        〔基线〕p14 的 P1 至 P6 表；〔附录〕p78 不带版本的 SL_SW_DM1 名称为动态调光开关。
        """
        device = copy.deepcopy(
            _find_variant(mock_switch_version_devices_2_2_2_to_2_2_7, "V1")
        )
        device.pop("fullCls")

        assert DEVICE_SPECS_DATA[DEVTYPE]["version_required"] is False
        assert DEVICE_SPECS_DATA[DEVTYPE]["default_version"] == "V1"
        self._assert_v1_table(device, mock_switch_version_devices_2_2_2_to_2_2_7)

    def test_v5_unregistered_version_uses_v1_table(
        self, mock_switch_version_devices_2_2_2_to_2_2_7: list
    ):
        """V5 未登记的 SL_SW_DM1_V3：同样回到动态调光开关（V1）的 IO 表。

        〔基线〕p14；〔附录〕p78；兜底依 PM 2026-12-22。
        """
        device = copy.deepcopy(
            _find_variant(mock_switch_version_devices_2_2_2_to_2_2_7, "V1")
        )
        device["fullCls"] = "SL_SW_DM1_V3"

        self._assert_v1_table(device, mock_switch_version_devices_2_2_2_to_2_2_7)

    @staticmethod
    def _assert_v1_table(device: dict[str, Any], devices: list) -> None:
        """设备解析为 SL_SW_DM1 基础码，IO 表等于 V1，没有版本号。"""
        resolver = get_device_resolver()

        result = resolver.resolve_device_config(device)

        assert result.success, result.error_message
        config = result.device_config
        assert config.device_type == DEVTYPE
        assert config.device_mode is None
        assert config.model == DEVTYPE
        assert config.name == SPEC_NAMES["V1"]
        declared = resolver.resolve_device_config(_find_variant(devices, "V1"))
        assert config.platforms == declared.device_config.platforms
