"""
规格基线 2.2.12 星玉调光开关（0-10V）逐 IO 测试（SL_SW_WW、SL_SW_WW_V1）。

依据：规格基线 PDF p22（2.2.12 表：P1 亮度控制、P2 色温控制；fullCls 为
「SL_SW_WW_V1」时是星玉调光开关(0-10V)）、附录 3.1（p79 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录 3.1 名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B4 工厂（经 setup_integration_switches_2_2_8_to_2_2_14 装载 8 个型号
  各一台，本文件取 SL_SW_WW，无 fullCls）；版本用例经
  setup_integration_switches_2_2_8_to_2_2_14_versions 装载 base 与 V1 两台；
- P1、P2 合成一盏整机 light 实体，实体 unique_id 不含 IO 后缀，逐实体信号仍按
  P1、P2 各自的 unique_id 拼信号名（见 entity.py 的 async_added_to_hass）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client 的 async_send_single_command（单 IO）与
  async_send_multi_command（多 IO，io_list 为 idx、type、val 字典列表）。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
)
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
# === 规格基线 2.2.12 参数表 ===
# ============================================================================

DEVTYPE = "SL_SW_WW"

# 附录 3.1 名称（p79）：基础码与 V1 同名。〔附录〕
SPEC_NAME = "星玉调光开关(0-10V)"

# 规格基线下发命令字面值。〔基线〕p22
TYPE_ON = 0x81  # 打开：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭：type=0x80,val=0
TYPE_SET_VAL = 0xCF  # 设置亮度（P1）、设置色温（P2）：type=0xcf,val=[0,255]

# 工厂初始值（tests/utils/typed_factories.py）：P1 亮度 128、P2 色温 128。
FACTORY_BRIGHTNESS = 128
FACTORY_P2_VAL = 128
# 色温范围 2700K（暖）~6500K（冷）〔配置〕；P2=128 对应 2700+128/255*3800≈4607K〔推论〕。
MIN_KELVIN = 2700
MAX_KELVIN = 6500
FACTORY_KELVIN = 4607

# 版本变体：base 无 fullCls，V1 的 fullCls 为 SL_SW_WW_V1。〔基线〕p22 提示
VARIANTS = ["base", "V1"]


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_SW_WW。"""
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
    """按生产公式生成 unique_id；sub_key 为空串时即整机实体的 unique_id。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], sub_key)


def _entity_id(hass: HomeAssistant, device: dict[str, Any]) -> str:
    """经实体注册表按整机 unique_id（不含 IO 后缀）取 light 的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        LIGHT_DOMAIN, DOMAIN, _unique_id(device, "")
    )
    assert entity_id is not None, f"{device['me']} 的 light 实体应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, entity_id: str) -> Any:
    """取已加载的 light 实体对象。"""
    entity = hass.data["entity_components"][LIGHT_DOMAIN].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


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
    """断言恰好下发一条 P1 单 IO 命令，val 为 int，且没有多 IO 命令。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], "P1", command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"
    mock_client.async_send_multi_command.assert_not_called()


def _assert_multi_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    brightness_val: int | None,
    color_temp_val: int | None,
) -> None:
    """断言恰好下发一条多 IO 命令 [P1 (0xcf, 亮度), P2 (0xcf, 色温)]，val 均为 int，
    且没有单 IO 命令；值为 None 表示该 IO 不应出现在命令里。"""
    expected = [
        {"idx": idx, "type": TYPE_SET_VAL, "val": val}
        for idx, val in (("P1", brightness_val), ("P2", color_temp_val))
        if val is not None
    ]
    mock_client.async_send_multi_command.assert_called_once_with(
        device["agt"], device["me"], expected
    )
    sent = mock_client.async_send_multi_command.call_args.args[2]
    assert all(type(item["val"]) is int for item in sent), f"下发 val 应为 int：{sent}"
    mock_client.async_send_single_command.assert_not_called()


async def _service_call(
    hass: HomeAssistant, service: str, entity_id: str, **service_data: Any
) -> None:
    """调用 light 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        LIGHT_DOMAIN,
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


# ============================================================================
# === P1 亮度与开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestDimmerSwitchP1:
    """P1：type%2 判开关（忽略 val），val 为亮度 [0,255]，255 亮度最大。"""

    async def test_p1_initial_state_and_capabilities(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """P1 初始：工厂 {0x81, 128} → on、brightness 128、color_mode color_temp；
        supported_color_modes 为 {color_temp}，色温范围 2700K~6500K。

        〔基线〕p22 type%2、亮度值域 [0,255]；色温范围〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        entity = _entity_object(hass, entity_id)
        state = _state(hass, entity_id)

        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == FACTORY_BRIGHTNESS
        assert state.attributes.get(ATTR_COLOR_MODE) == ColorMode.COLOR_TEMP
        assert set(state.attributes.get(ATTR_SUPPORTED_COLOR_MODES)) == {
            ColorMode.COLOR_TEMP
        }
        assert entity.min_color_temp_kelvin == MIN_KELVIN
        assert entity.max_color_temp_kelvin == MAX_KELVIN

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_brightness"),
        [
            # 〔基线〕type%2==1 打开；val 为亮度值
            ({"type": 0x81, "val": 200}, STATE_ON, 200),
            # 〔基线〕亮度区间端点 [0,255]
            ({"type": 0x81, "val": 0}, STATE_ON, 0),
            ({"type": 0x81, "val": 255}, STATE_ON, 255),
            # 〔基线〕type%2==0 关闭（忽略 val，关灯态只断言 state）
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
        mock_switch_devices_2_2_8_to_2_2_14: list,
        io_data: dict,
        expected_state: str,
        expected_brightness: int | None,
    ):
        """P2 逐实体信号：开关按 type 奇偶、亮度取 val。

        先推送与期望相反的状态，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)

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

    @pytest.mark.parametrize(
        "io_data",
        [
            # 〔基线〕亮度值域 [0,255]：越界、非整数或缺 val 时亮度未知，开关仍按 type
            {"type": 0x81, "val": 256},
            {"type": 0x81, "val": -1},
            {"type": 0x81, "val": "bad"},
            {"type": 0x81},
        ],
        ids=["over-255", "negative", "non-int", "missing-val"],
    )
    async def test_p3_invalid_brightness_is_none(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        io_data: dict,
    ):
        """P3 亮度越界、非整数、缺 val：亮度为 None，仍为 on（type 为奇数）。

        经全局刷新整 IO 替换得到。〔推论〕不夹取，不猜值。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, setup_integration_switches_2_2_8_to_2_2_14, _set_io("P1", io_data)
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) is None

    async def test_p4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """P4 全局刷新：hub 整表替换，先 {0x81, 77} → on、brightness 77；
        再 {0x80, 0} → off。〔基线〕；装载时的夹具对象不变（仍为 128）。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("P1", {"type": 0x81, "val": 77})
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 77

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("P1", {"type": 0x80, "val": 0})
        )
        assert _state(hass, entity_id).state == STATE_OFF
        assert device["data"]["P1"]["val"] == FACTORY_BRIGHTNESS


# ============================================================================
# === P2 色温 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestDimmerSwitchP2:
    """P2：val 为色温值 [0,255]，0 表示暖光（2700K），255 表示冷光（6500K）。"""

    async def test_c1_initial_color_temp(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """C1 初始：工厂 P2 val 128 → 4607K（2700 + 128/255 × 3800 四舍五入）。

        〔基线〕p22 值域 [0,255]；线性换算到 2700K~6500K〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        state = _state(hass, _entity_id(hass, device))

        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == FACTORY_KELVIN

    @pytest.mark.parametrize(
        ("val", "expected_kelvin"),
        [
            # 〔基线〕0 表示暖光，255 表示冷光
            (0, 2700),
            (255, 6500),
            # 线性换算〔配置〕：2700 + val/255 × 3800 四舍五入
            (128, 4607),
            (64, 3654),
        ],
        ids=["val-0-warm", "val-255-cold", "val-128", "val-64"],
    )
    async def test_c2_entity_update(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        val: int,
        expected_kelvin: int,
    ):
        """C2 逐实体信号推送 P2：色温按 [0,255] 线性换算，亮度与开关不变。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)

        await _push_entity_update(hass, device, "P2", {"type": TYPE_ON, "val": val})

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == expected_kelvin
        assert state.attributes.get(ATTR_BRIGHTNESS) == FACTORY_BRIGHTNESS

    @pytest.mark.parametrize(
        "io_data",
        [
            # 〔基线〕色温值域 [0,255]：越界、非整数或缺 val 时色温未知
            {"type": 0x81, "val": 256},
            {"type": 0x81, "val": -1},
            {"type": 0x81, "val": "bad"},
            {"type": 0x81},
        ],
        ids=["over-255", "negative", "non-int", "missing-val"],
    )
    async def test_c3_invalid_color_temp_is_none(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        io_data: dict,
    ):
        """C3 色温越界、非整数、缺 val：色温为 None，开关与亮度不受影响。

        经全局刷新整 IO 替换得到。〔推论〕不夹取，不猜值。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)

        await _global_refresh_with_replaced_table(
            hass, setup_integration_switches_2_2_8_to_2_2_14, _set_io("P2", io_data)
        )

        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) is None
        assert state.attributes.get(ATTR_BRIGHTNESS) == FACTORY_BRIGHTNESS

    async def test_c4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """C4 全局刷新：hub 整表替换，P2 先 255 → 6500K，再 0 → 2700K；
        装载时的夹具对象不变（仍为 128）。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("P2", {"type": TYPE_ON, "val": 255})
        )
        assert _state(hass, entity_id).attributes.get(ATTR_COLOR_TEMP_KELVIN) == 6500

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("P2", {"type": TYPE_ON, "val": 0})
        )
        assert _state(hass, entity_id).attributes.get(ATTR_COLOR_TEMP_KELVIN) == 2700
        assert device["data"]["P2"]["val"] == FACTORY_P2_VAL


# ============================================================================
# === 下发命令 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestDimmerSwitchCommands:
    """P1 开关与亮度、P2 色温的下发：只发用户给出的那一项，两项都给时合并。"""

    async def test_m1_turn_on_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M1 打开下发：单 IO (P1, 0x81, 1)。〔基线〕p22「打开，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, 0x81, 1)

    async def test_m2_turn_off_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M2 关闭下发：单 IO (P1, 0x80, 0)；本地状态为 off。〔基线〕p22「关闭，则下发」。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, 0x80, 0)
        assert _state(hass, entity_id).state == STATE_OFF

    async def test_m3_turn_on_keeps_reported_brightness(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M3 关灯态（{0x80, 90}）裸开灯：单 IO (P1, 0x81, 1)，亮度仍为上报的 90。

        〔基线〕开灯命令不带亮度；本地只改 type，不改 val〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": 0x80, "val": 90})
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, 0x81, 1)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 90

    async def test_m4_turn_on_with_brightness_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M4 只设亮度：只下发 P1 (0xcf, 200)，不发 P2，色温不变。

        〔基线〕p22「设置亮度，则下发 type=0xcf,val=亮度值」，只涉及 P1。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SERVICE_TURN_ON, entity_id, brightness=200)

        _assert_multi_command(mock_client, device, 200, None)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 200
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == FACTORY_KELVIN

    async def test_m4b_brightness_while_off_also_turns_on(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M4b 关灯态设亮度：P1 (0xcf, 200) 之后补发 P1 (0x81, 1)。

        〔基线〕p22 打开为 P1 type=0x81,val=1；main 同样总是补发打开命令。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        await _push_entity_update(hass, device, "P1", {"type": 0x80, "val": 0})
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SERVICE_TURN_ON, entity_id, brightness=200)

        mock_client.async_send_multi_command.assert_called_once_with(
            device["agt"],
            device["me"],
            [{"idx": "P1", "type": TYPE_SET_VAL, "val": 200}],
        )
        mock_client.async_send_single_command.assert_called_once_with(
            device["agt"], device["me"], "P1", 0x81, 1
        )
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == 200

    async def test_m5_turn_on_with_color_temp_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M5 灯开着时只设色温 2700K：只下发 P2 (0xcf, 0)，不发 P1，亮度不变。

        〔基线〕p22「设置色温，则下发 type=0xcf,val=色温值」，0 表示暖光，只涉及 P2。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass, SERVICE_TURN_ON, entity_id, color_temp_kelvin=MIN_KELVIN
        )

        _assert_multi_command(mock_client, device, None, 0)
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_BRIGHTNESS) == FACTORY_BRIGHTNESS
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == MIN_KELVIN

    @pytest.mark.parametrize(
        ("raw_brightness", "expected_brightness"),
        [(0, None), (90, 90)],
        ids=["reported-0", "kept-90"],
    )
    async def test_m5b_color_temp_while_off_turns_on_first(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        raw_brightness: int,
        expected_brightness: int | None,
    ):
        """M5b 关灯态只设色温：[P1 (0x81, 1), P2 (0xcf, 255)]，不下发亮度。

        〔基线〕p22 打开为 P1 type=0x81,val=1；P2 的命令不会开灯，所以先发打开命令。
        关灯后上报的亮度为 0 时也不会把 0 当成亮度发回去，打开后的亮度在设备推送前
        为未知，不显示成 0〔推论〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        await _push_entity_update(
            hass, device, "P1", {"type": 0x80, "val": raw_brightness}
        )
        assert _state(hass, entity_id).state == STATE_OFF

        await _service_call(
            hass, SERVICE_TURN_ON, entity_id, color_temp_kelvin=MAX_KELVIN
        )

        mock_client.async_send_multi_command.assert_called_once_with(
            device["agt"],
            device["me"],
            [
                {"idx": "P1", "type": 0x81, "val": 1},
                {"idx": "P2", "type": TYPE_SET_VAL, "val": 255},
            ],
        )
        mock_client.async_send_single_command.assert_not_called()
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == expected_brightness
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == MAX_KELVIN

    @pytest.mark.parametrize(
        ("sub_key", "service_data", "sent_brightness", "sent_temp"),
        [
            ("P2", {"brightness": 200}, 200, None),
            ("P1", {"color_temp_kelvin": 6500}, None, 255),
        ],
        ids=["color-temp-unknown", "brightness-unknown"],
    )
    async def test_m5c_unknown_other_value_is_not_sent(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        sub_key: str,
        service_data: dict,
        sent_brightness: int | None,
        sent_temp: int | None,
    ):
        """M5c 另一项的当前值未知时不补默认值：只下发用户给出的那一项。
        〔基线〕p22 两项的命令互相独立。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        await _global_refresh_with_replaced_table(
            hass,
            setup_integration_switches_2_2_8_to_2_2_14,
            _set_io(sub_key, {"type": 0x81}),
        )

        await _service_call(hass, SERVICE_TURN_ON, entity_id, **service_data)

        _assert_multi_command(mock_client, device, sent_brightness, sent_temp)

    async def test_m6_turn_on_with_brightness_and_color_temp_command(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M6 亮度 100 且色温 6500K：多 IO [P1 (0xcf, 100), P2 (0xcf, 255)]。

        〔基线〕p22：255 表示冷光。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(
            hass,
            SERVICE_TURN_ON,
            entity_id,
            brightness=100,
            color_temp_kelvin=MAX_KELVIN,
        )

        _assert_multi_command(mock_client, device, 100, 255)
        state = _state(hass, entity_id)
        assert state.attributes.get(ATTR_BRIGHTNESS) == 100
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == MAX_KELVIN

    async def test_m7_multi_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M7 多 IO 命令返回非 0：抛 command_failed，亮度与色温保持原状态。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_multi_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(hass, SERVICE_TURN_ON, entity_id, brightness=200)

        assert exc_info.value.translation_key == "command_failed"
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == FACTORY_BRIGHTNESS
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == FACTORY_KELVIN

    async def test_m8_single_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
    ):
        """M8 单 IO 关灯命令返回非 0：抛 command_failed，状态保持 on。

        〔配置〕命令成功之后才更新本地状态。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(hass, SERVICE_TURN_OFF, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        assert _state(hass, entity_id).state == STATE_ON


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestDimmerSwitchAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 P1 → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → unavailable；表恢复后全局刷新 →
        回到工厂状态（on、亮度 128、色温 4607K）。〔配置〕设备缺失即不可用，刷新恢复。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_8_to_2_2_14)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(ATTR_BRIGHTNESS) == FACTORY_BRIGHTNESS
        assert state.attributes.get(ATTR_COLOR_TEMP_KELVIN) == FACTORY_KELVIN

    @pytest.mark.parametrize(
        ("sub_key", "io_data", "expected_attribute", "expected_value"),
        [
            # P1 的推送恢复可用并更新开关与亮度
            ("P1", {"type": 0x81, "val": 64}, ATTR_BRIGHTNESS, 64),
            # P2 的推送恢复可用并更新色温
            ("P2", {"type": 0x81, "val": 255}, ATTR_COLOR_TEMP_KELVIN, 6500),
        ],
        ids=["push-P1", "push-P2"],
    )
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
        sub_key: str,
        io_data: dict,
        expected_attribute: str,
        expected_value: int,
    ):
        """A2 缺设备后 P1 或 P2 的逐实体推送不让实体恢复可用；回到设备表后实体可用并按推送值更新。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用；整机实体订阅 P1 与 P2。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)

        table = current_table(hass)
        await _global_refresh_with_replaced_table(
            hass, setup_integration_switches_2_2_8_to_2_2_14, _drop_device
        )
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, sub_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)
        state = _state(hass, entity_id)
        assert state.state == STATE_ON
        assert state.attributes.get(expected_attribute) == expected_value

    async def test_a3_missing_p1_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        setup_integration_switches_2_2_8_to_2_2_14: ConfigEntry,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """A3 缺 P1：设备仍在表中但数据里没有 P1 → unknown（不是 unavailable）；
        P1 重新出现后全局刷新 → 回到 on。〔配置〕IO 缺失值为未知，实体保持可用。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)
        entity_id = _entity_id(hass, device)
        entry = setup_integration_switches_2_2_8_to_2_2_14

        await _global_refresh_with_replaced_table(hass, entry, _drop_io("P1"))
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, mock_switch_devices_2_2_8_to_2_2_14)
        assert _state(hass, entity_id).state == STATE_ON


# ============================================================================
# === 设备层：实体集合、model 与名称 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14")
class TestDimmerSwitchDeviceLevel:
    """SL_SW_WW 一台：实体注册表只有一个整机 light，P2 不单独成实体。"""

    async def test_g1_single_device_level_light_entity(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """G1 实体注册表恰为一个 light，unique_id 不含 IO 后缀；P2 不生成第二个实体。

        〔基线〕P1、P2 合为一盏灯；整机实体〔配置〕。
        """
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)

        actual = _registry_entities(hass, device)

        assert actual == {(LIGHT_DOMAIN, _unique_id(device, ""))}
        assert (LIGHT_DOMAIN, _unique_id(device, "P1")) not in actual
        assert (LIGHT_DOMAIN, _unique_id(device, "P2")) not in actual

    async def test_g2_device_registry_model_is_devtype(
        self,
        hass: HomeAssistant,
        mock_switch_devices_2_2_8_to_2_2_14: list,
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_SW_WW。〔推论〕。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)

        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE


class TestDimmerSwitchNames:
    """SL_SW_WW：解析名称与版本回退（不装载集成）。"""

    def test_g3_base_resolved_name(self, mock_switch_devices_2_2_8_to_2_2_14: list):
        """G3 基础码解析名称等于附录 3.1 名称，model 为 SL_SW_WW。〔附录〕p79。"""
        device = _find_device(mock_switch_devices_2_2_8_to_2_2_14)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE


# ============================================================================
# === 版本变体 ===
# ============================================================================


class TestDimmerSwitchVersionNames:
    """SL_SW_WW 的 base（无 fullCls）与 V1（fullCls 为 SL_SW_WW_V1）：解析名称与回退
    （不装载集成）。

    规格 "version_required": False：基础码可单独解析，未声明的版本回退到根级配置。
    """

    def test_v0_fixture_has_two_variants(
        self, mock_switch_version_devices_2_2_8_to_2_2_14: list
    ):
        """V0 版本夹具恰为 2 台：base 无 fullCls、V1 的 fullCls 为 SL_SW_WW_V1。"""
        devices = mock_switch_version_devices_2_2_8_to_2_2_14

        assert len(devices) == 2
        assert "fullCls" not in _find_variant(devices, "base")
        assert _find_variant(devices, "V1")["fullCls"] == "SL_SW_WW_V1"

    @pytest.mark.parametrize("variant", VARIANTS)
    def test_v3_resolved_name_matches_appendix(
        self, mock_switch_version_devices_2_2_8_to_2_2_14: list, variant: str
    ):
        """V3 解析后的 name 等于附录 3.1 名称，model 与 fullCls 一致；
        device_mode：base 为 None、V1 为 V1。〔附录〕p79。"""
        device = _find_variant(mock_switch_version_devices_2_2_8_to_2_2_14, variant)

        result = get_device_resolver().resolve_device_config(device)

        assert result.success, result.error_message
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == (
            DEVTYPE if variant == "base" else f"{DEVTYPE}_{variant}"
        )
        expected_mode = None if variant == "base" else variant
        assert result.device_config.device_mode == expected_mode

    def test_v4_undeclared_version_falls_back_to_root(
        self, mock_switch_version_devices_2_2_8_to_2_2_14: list
    ):
        """V4 未声明的 SL_SW_WW_V99：解析成功并回退到根级配置（device_mode None、
        name 为附录 3.1 名称、model 为 SL_SW_WW、platforms 与 base 相同）。

        〔配置〕"version_required": False，规格只声明 V1。
        """
        devices = mock_switch_version_devices_2_2_8_to_2_2_14
        resolver = get_device_resolver()
        base = resolver.resolve_device_config(_find_variant(devices, "base"))
        device = copy.deepcopy(_find_variant(devices, "base"))
        device["fullCls"] = "SL_SW_WW_V99"

        result = resolver.resolve_device_config(device)

        assert DEVICE_SPECS_DATA[DEVTYPE]["version_required"] is False
        assert set(DEVICE_SPECS_DATA[DEVTYPE]["version_modes"]) == {"V1"}
        assert result.success, result.error_message
        assert result.device_config.device_mode is None
        assert result.device_config.name == SPEC_NAME
        assert result.device_config.model == DEVTYPE
        assert result.device_config.platforms == base.device_config.platforms


@pytest.mark.usefixtures("setup_integration_switches_2_2_8_to_2_2_14_versions")
class TestDimmerSwitchVersionEntities:
    """SL_SW_WW 的 base 与 V1 两台同时装载：实体集合、model 与下发目标。"""

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v1_variant_registers_single_light_with_model(
        self,
        hass: HomeAssistant,
        mock_switch_version_devices_2_2_8_to_2_2_14: list,
        variant: str,
    ):
        """V1 每个变体各注册一个整机 light，设备注册表 model：base 为 SL_SW_WW，
        V1 为 SL_SW_WW_V1。

        〔推论〕IO 与版本无关（版本只差 model）；model 随 fullCls 解析。
        """
        device = _find_variant(mock_switch_version_devices_2_2_8_to_2_2_14, variant)
        expected_model = DEVTYPE if variant == "base" else f"{DEVTYPE}_{variant}"

        assert _registry_entities(hass, device) == {
            (LIGHT_DOMAIN, _unique_id(device, ""))
        }
        assert _device_entry(hass, device).model == expected_model

    @pytest.mark.parametrize("variant", VARIANTS)
    async def test_v2_variant_turn_on_targets_own_device(
        self,
        hass: HomeAssistant,
        mock_switch_version_devices_2_2_8_to_2_2_14: list,
        mock_client: AsyncMock,
        variant: str,
    ):
        """V2 每个变体的开灯命令发往自己的 (agt, me)：单 IO (P1, 0x81, 1)。

        〔基线〕p22；两台共用 hub，下发目标由实体自己的设备决定〔推论〕。
        """
        device = _find_variant(mock_switch_version_devices_2_2_8_to_2_2_14, variant)
        entity_id = _entity_id(hass, device)
        mock_client.async_send_single_command.reset_mock()

        await _service_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, 0x81, 1)
