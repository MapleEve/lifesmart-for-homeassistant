"""
规格基线 2.11 车库门逐 IO 测试（SL_ETDOOR）。

依据：规格基线 PDF v2.32 p69（2.11 表：P1 灯光控制、P2 车库门状态、P3 车库门控制）、
附录 3.1（p82 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B11 命名工厂（经 setup_integration_controllers_2_10_to_2_12 装载 10 台设备，
  本文件取 SL_ETDOOR，共 2 个实体：light.P1、cover.P2）；
- 〔基线〕p69 P2 只读、P3 只写，是同一扇门的状态口与控制口：只有 P2 一个 cover 实体
  （main 的标识也是 P2），位置与方向取自 P2，下发都发往 P3；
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
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN, ColorMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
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

from custom_components.lifesmart_iot.core.const import (
    DOMAIN,
)
from custom_components.lifesmart_iot.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)

from ..utils.helpers import (
    async_return_to_table,
    current_table,
    get_attached_hub,
    get_loaded_entry_id,
)

# ============================================================================
# === 规格基线 2.11 参数表 ===
# ============================================================================

ME = "garage_door_sl_etdoor"
DEVTYPE = "SL_ETDOOR"

# 唯一的 cover 实体取车库门状态口 P2；P3 是控制口，不单独成实体。〔基线〕p69。
COVER_KEYS = ["P2"]

# 规格基线下发命令字面值。〔基线〕p69 P1 打开 type=0x81,val=1、关闭 type=0x80,val=0；
# P3 完全打开 val=100、完全关闭 val=0、停止 type=0xCE,val=0x80、开到百分比 val=percent。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_VAL = 0xCF
TYPE_SET_CONFIG = 0xCE
STOP_VAL = 0x80

# P2 车库门状态：type%2==1 正在运行，val&0x80==0x80 正在开，否则正在关，
# val&0x7F 为打开百分比 [0,100]〔基线〕p69；大于 100 视为取不到位置 → unknown
# （cover.py 的 _valid_position）与静止时 0 为 closed、其余为 open（cover.py 的 _recompute_positional）为〔配置〕/〔推论〕。
# (P2 上报, 期望状态, 期望位置)
STATUS_CASES: list[tuple[dict[str, int], str, int | None]] = [
    # 静止（type%2==0）：位置 0 为 closed，其余为 open〔配置〕/〔推论〕（cover.py 的 _recompute_positional）
    ({"type": 0x80, "val": 0}, CoverState.CLOSED, 0),
    ({"type": 0x80, "val": 60}, CoverState.OPEN, 60),
    ({"type": 0x80, "val": 100}, CoverState.OPEN, 100),
    # 静止时位置大于 100：取不到位置，状态未知〔配置〕（cover.py 的 _valid_position）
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

# 灯光 P1：type 奇偶决定开关，与 val 无关。〔基线〕p69 type%2==1 表示打开（忽略 val
# 值），type%2==0 表示关闭（忽略 val 值）。(type, val, 期望状态)
PARITY_CASES = [
    (TYPE_ON, 1, STATE_ON),
    (TYPE_OFF, 0, STATE_OFF),
    (1, 0, STATE_ON),
    (0, 1, STATE_OFF),
    (TYPE_ON, 99, STATE_ON),
    (TYPE_OFF, 99, STATE_OFF),
]
PARITY_IDS = [
    "type-0x81",
    "type-0x80",
    "odd-val-0",
    "even-val-1",
    "type-0x81-val-ignored",
    "type-0x80-val-ignored",
]


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_ETDOOR。"""
    matched = [device for device in devices if device["devtype"] == DEVTYPE]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}"
    return matched[0]


def _unique_id(device: dict[str, Any], io_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _entity_id(
    hass: HomeAssistant, domain: str, device: dict[str, Any], io_key: str
) -> str:
    """经实体注册表按 unique_id 取 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, _unique_id(device, io_key)
    )
    assert entity_id is not None, f"{device['me']} 的 {domain}.{io_key} 应已注册"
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


async def _push_entity_update(
    hass: HomeAssistant,
    device: dict[str, Any],
    io_key: str,
    io_data: dict[str, Any],
) -> None:
    """模拟 hub 的逐实体信号（按 IO 的 unique_id 拼信号名）。"""
    async_dispatcher_send(
        hass,
        push_signal(get_loaded_entry_id(hass), _unique_id(device, io_key)),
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


def _set_io(io_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 整个替换为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices)["data"][io_key] = dict(io_data)

    return _mutate


def _drop_io(io_key: str):
    """返回 mutate 函数：从新表中去掉目标设备的目标 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        del _find_device(devices)["data"][io_key]

    return _mutate


def _drop_device(devices: list[dict[str, Any]]) -> None:
    """mutate 函数：从新表中去掉目标设备。"""
    devices[:] = [device for device in devices if device["devtype"] != DEVTYPE]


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


def _assert_commands(
    mock_client: AsyncMock,
    device: dict[str, Any],
    expected: list[tuple[str, int, int]],
) -> None:
    """断言按顺序下发恰好 expected 列出的单命令 (IO 键, type, val)，每个 val 为
    int；多命令接口未被调用。"""
    sent = mock_client.async_send_single_command.await_args_list
    assert sent == [
        call(device["agt"], device["me"], io_key, cmd_type, val)
        for io_key, cmd_type, val in expected
    ]
    for item in sent:
        assert type(item.args[4]) is int, f"下发 val 应为 int，实际为 {item.args[4]!r}"
    mock_client.async_send_multi_command.assert_not_called()


async def _service_call(
    hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any
) -> None:
    """调用实体服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


@pytest.fixture
def devices(mock_controller_devices_2_10_to_2_12: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 10 台设备（夹具对象），本文件取其中 SL_ETDOOR。"""
    return mock_controller_devices_2_10_to_2_12


@pytest.fixture
def entry(setup_integration_controllers_2_10_to_2_12: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_controllers_2_10_to_2_12


@pytest.fixture
def garage(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_ETDOOR 设备。"""
    return _find_device(devices)


# ============================================================================
# === 设备层：实体集合、model、实体属性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestGarageDeviceLevel:
    """SL_ETDOOR 一台：light.P1、cover.P2 两个实体、能力与设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, garage: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 light P1、cover P2 两个，不多不少；控制口 P3 并入
        cover P2。

        〔基线〕p69 P2 车库门状态、P3 车库门控制；平台归属〔配置〕。
        """
        assert garage["me"] == ME
        assert _registry_entities(hass, garage) == {
            (LIGHT_DOMAIN, _unique_id(garage, "P1")),
            (COVER_DOMAIN, _unique_id(garage, "P2")),
        }

    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_g2_cover_capabilities_and_initial_state(
        self, hass: HomeAssistant, garage: dict[str, Any], sub_key: str
    ):
        """G2 cover 属性：车库门类、OPEN|CLOSE|STOP|SET_POSITION、非 assumed_state；
        初始：工厂 P2 {0x80, 0} → closed、位置 0。

        〔基线〕p69 有开、关、停与开到百分比；车库门类与状态来自设备〔配置〕。
        """
        state = _state(hass, _entity_id(hass, COVER_DOMAIN, garage, sub_key))
        attributes = state.attributes

        assert state.state == CoverState.CLOSED
        assert attributes.get(ATTR_CURRENT_POSITION) == 0
        assert attributes.get("device_class") == CoverDeviceClass.GARAGE
        assert attributes.get(ATTR_SUPPORTED_FEATURES) == (
            CoverEntityFeature.OPEN
            | CoverEntityFeature.CLOSE
            | CoverEntityFeature.STOP
            | CoverEntityFeature.SET_POSITION
        )
        assert attributes.get(ATTR_ASSUMED_STATE, False) is False

    async def test_g3_light_description_and_initial_state(
        self, hass: HomeAssistant, garage: dict[str, Any]
    ):
        """G3 light P1：只有开关（ColorMode.ONOFF，没有亮度、颜色与色温），key P1、
        处理器 type_bit_0_switch；命令只有 on 为 (0x81, 1)、off 为 (0x80, 0)；初始：
        工厂 type 0x80 → off。

        〔基线〕p69 P1 灯光控制，打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0；
        实体能力〔配置〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        entity = _entity_object(hass, LIGHT_DOMAIN, entity_id)
        description = entity.entity_description
        commands = description.ios["P1"].commands

        assert description.key == "P1"
        assert description.primary_io == "P1"
        assert description.ios["P1"].processor_type == "type_bit_0_switch"
        assert description.has_brightness is False
        assert description.has_color is False
        assert description.has_color_temp is False
        assert entity.supported_color_modes == {ColorMode.ONOFF}
        assert entity.color_mode == ColorMode.ONOFF
        assert set(commands) == {"on", "off"}
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert _state(hass, entity_id).state == STATE_OFF

    async def test_g4_device_registry_model_and_name(
        self, hass: HomeAssistant, garage: dict[str, Any]
    ):
        """G4 装载设备无 fullCls，设备注册表 model 为 SL_ETDOOR，name 为设备名。

        〔推论〕model 取 devtype；name 取工厂设备名。
        """
        device_entry = _device_entry(hass, garage)

        assert "fullCls" not in garage
        assert device_entry.model == DEVTYPE
        assert device_entry.name == garage["name"]


# ============================================================================
# === P1 灯光控制 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestGarageLight:
    """P1：type 为奇数表示打开，为偶数表示关闭，忽略 val。"""

    @pytest.mark.parametrize(
        ("io_type", "val", "expected"), PARITY_CASES, ids=PARITY_IDS
    )
    async def test_l1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        garage: dict[str, Any],
        io_type: int,
        val: int,
        expected: str,
    ):
        """L1 逐实体信号 P1 {type, val}：type 为奇数 → on，为偶数 → off，与 val 无关；
        开灯后没有亮度、颜色与色温属性。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p69
        type%2==1 表示打开（忽略 val 值），type%2==0 表示关闭（忽略 val 值）。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON
        await _push_entity_update(hass, garage, "P1", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected

        await _push_entity_update(hass, garage, "P1", {"type": io_type, "val": val})

        state = _state(hass, entity_id)
        assert state.state == expected
        assert state.attributes.get("brightness") is None
        assert state.attributes.get("rgb_color") is None
        assert state.attributes.get("color_temp_kelvin") is None

    async def test_l2_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        garage: dict[str, Any],
    ):
        """L2 全局刷新：hub 整表替换，P1 改为 {type 0x81, val 1} → on；去掉 P1 →
        unknown（不是 unavailable）；换回原表 → 回到 off。装载时交给 hub 的设备列表
        （夹具对象）不变（type 仍为 0x80）。

        〔基线〕p69 type%2==1 表示打开；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("P1", {"type": TYPE_ON, "val": 1})
        )
        assert _state(hass, entity_id).state == STATE_ON
        assert garage["data"]["P1"]["type"] == TYPE_OFF
        await _global_refresh_with_replaced_table(hass, entry, _drop_io("P1"))
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == STATE_OFF

    async def test_l3_turn_on_sends_on_command(
        self, hass: HomeAssistant, garage: dict[str, Any], mock_client: AsyncMock
    ):
        """L3 经 HA light.turn_on：下发恰一条单命令 (P1, 0x81, 1)，val 为 int，成功后
        状态为 on。

        〔基线〕p69 打开下发 type=0x81,val=1。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        assert _state(hass, entity_id).state == STATE_OFF

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, garage, [("P1", TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_ON

    async def test_l4_turn_off_sends_off_command(
        self, hass: HomeAssistant, garage: dict[str, Any], mock_client: AsyncMock
    ):
        """L4 经 HA light.turn_off：下发恰一条单命令 (P1, 0x80, 0)，val 为 int，成功后
        状态为 off。

        先推送 type 0x81 使状态为 on。〔基线〕p69 关闭下发 type=0x80,val=0。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        await _push_entity_update(hass, garage, "P1", {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _service_call(hass, LIGHT_DOMAIN, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, garage, [("P1", TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_l5_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        garage: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """L5 下发返回非 0：turn_on（先推送 type 0x80 为 off）与 turn_off（先推送 type
        0x81 为 on）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        await _push_entity_update(hass, garage, "P1", {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(hass, LIGHT_DOMAIN, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === P2 车库门状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestGarageStatus:
    """P2：type%2 判运行，运行时 val 最高位判方向，val&0x7F 为位置 [0,100]。"""

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_position"),
        STATUS_CASES,
        ids=STATUS_IDS,
    )
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_p1_entity_update(
        self,
        hass: HomeAssistant,
        garage: dict[str, Any],
        sub_key: str,
        io_data: dict[str, int],
        expected_state: str,
        expected_position: int | None,
    ):
        """P1 P2 逐实体信号推送：状态与位置按 STATUS_CASES 解码。

        先推送一个与期望不同的静止值（位置 30），确保每条用例都观察到一次变化。
        〔基线〕p69（type%2、val&0x80、val&0x7F∈[0,100]）；大于 100 → unknown 与静止
        0/非 0 映射为〔配置〕/〔推论〕（cover.py 的 _valid_position、_recompute_positional）。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, garage, sub_key)
        await _push_entity_update(hass, garage, "P2", {"type": 0x80, "val": 30})
        assert _state(hass, entity_id).state == CoverState.OPEN

        await _push_entity_update(hass, garage, "P2", io_data)

        state = _state(hass, entity_id)
        assert state.state == expected_state
        assert state.attributes.get(ATTR_CURRENT_POSITION) == expected_position

    @pytest.mark.parametrize(
        ("io_data", "expected_state", "expected_position"),
        STATUS_CASES,
        ids=STATUS_IDS,
    )
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_p2_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        garage: dict[str, Any],
        sub_key: str,
        io_data: dict[str, int],
        expected_state: str,
        expected_position: int | None,
    ):
        """P2 全局刷新：hub 整表替换，P2 按 STATUS_CASES 解码；装载时交给 hub 的
        设备列表（夹具对象）不变（仍为 {0x80, 0}）。

        〔基线〕p69（type%2、val&0x80、val&0x7F∈[0,100]）；大于 100 → unknown 与静止
        0/非 0 映射为〔配置〕/〔推论〕（cover.py 的 _valid_position、_recompute_positional）。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, garage, sub_key)

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io("P2", io_data)
        )

        state = _state(hass, entity_id)
        assert state.state == expected_state
        assert state.attributes.get(ATTR_CURRENT_POSITION) == expected_position
        assert garage["data"]["P2"] == {"type": 0x80, "val": 0}


# ============================================================================
# === P3 车库门控制 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestGarageCommands:
    """P3：全开 0xCF/100、全关 0xCF/0、停止 0xCE/0x80、开到百分比 0xCF/percent。"""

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
        garage: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        service: str,
        command_type: int,
        val: int,
    ):
        """M1 开/关/停各恰下发一条 P3 命令：(0xCF, 100)、(0xCF, 0)、(0xCE, 128)，val
        为 int。

        〔基线〕p69。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, garage, sub_key)

        await _service_call(hass, COVER_DOMAIN, service, entity_id)

        _assert_commands(mock_client, garage, [("P3", command_type, val)])

    @pytest.mark.parametrize("position", [35, 0, 100], ids=["35", "0", "100"])
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_m2_set_position_command(
        self,
        hass: HomeAssistant,
        garage: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        position: int,
    ):
        """M2 开到百分比：恰下发 P3 (0xCF, percent)，val 为 int，百分比 [0,100] 含端点
        0 与 100。

        〔基线〕p69 type=0xCF,val=percent。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, garage, sub_key)

        await _service_call(
            hass,
            COVER_DOMAIN,
            SERVICE_SET_COVER_POSITION,
            entity_id,
            **{ATTR_POSITION: position},
        )

        _assert_commands(mock_client, garage, [("P3", TYPE_SET_VAL, position)])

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
    @pytest.mark.parametrize("sub_key", COVER_KEYS)
    async def test_m3_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        garage: dict[str, Any],
        mock_client: AsyncMock,
        sub_key: str,
        service: str,
        service_data: dict[str, int],
    ):
        """M3 下发返回非 0：抛 command_failed，状态保持 closed、位置 0，属性不变。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, COVER_DOMAIN, garage, sub_key)
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _service_call(hass, COVER_DOMAIN, service, entity_id, **service_data)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state == CoverState.CLOSED
        assert after.attributes.get(ATTR_CURRENT_POSITION) == 0
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestGarageAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 P2 → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        garage: dict[str, Any],
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → light.P1、cover.P2 都
        unavailable；表恢复后全局刷新 → 回到工厂状态（light off，cover closed、位置
        0）。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        light_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        cover_ids = [_entity_id(hass, COVER_DOMAIN, garage, key) for key in COVER_KEYS]

        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        for entity_id in [light_id, *cover_ids]:
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, light_id).state == STATE_OFF
        for entity_id in cover_ids:
            state = _state(hass, entity_id)
            assert state.state == CoverState.CLOSED
            assert state.attributes.get(ATTR_CURRENT_POSITION) == 0

    async def test_a2_missing_device_p2_push_while_missing_cover(
        self, hass: HomeAssistant, entry: ConfigEntry, garage: dict[str, Any]
    ):
        """A2 缺设备后 P2 的逐实体推送不让 cover.P2 恢复可用；回到设备表后 cover.P2 可用并按推送值更新
        （正在开、位置 50），light.P1 仍 unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用；cover 订阅 P2 与 P3 的信号，
        light 只订阅 P1。
        """
        light_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        cover_ids = [_entity_id(hass, COVER_DOMAIN, garage, key) for key in COVER_KEYS]
        before = {
            other: hass.states.get(other).state for other in [light_id]
        }
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device)

        await _push_entity_update(hass, garage, "P2", {"type": 0x81, "val": 50 | 0x80})
        for entity_id in cover_ids:
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        for entity_id in cover_ids:
            state = _state(hass, entity_id)
            assert state.state == CoverState.OPENING
            assert state.attributes.get(ATTR_CURRENT_POSITION) == 50
        assert _state(hass, light_id).state == before[light_id]

    async def test_a3_missing_device_p1_push_while_missing_light(
        self, hass: HomeAssistant, entry: ConfigEntry, garage: dict[str, Any]
    ):
        """A3 缺设备后 P1 的逐实体推送不让 light.P1 恢复可用；回到设备表后 light.P1 可用并按推送值更新（on），
        cover 仍 unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        light_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        cover_ids = [_entity_id(hass, COVER_DOMAIN, garage, key) for key in COVER_KEYS]
        before = {
            other: hass.states.get(other).state for other in cover_ids
        }
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device)

        await _push_entity_update(hass, garage, "P1", {"type": TYPE_ON, "val": 1})
        assert hass.states.get(light_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        assert _state(hass, light_id).state == STATE_ON
        for entity_id in cover_ids:
            assert _state(hass, entity_id).state == before[entity_id]

    async def test_a4_missing_p2_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        garage: dict[str, Any],
    ):
        """A4 缺 P2：设备仍在表中但数据里没有 P2 → cover unknown 且没有位置
        （不是 unavailable），light 不受影响；P2 重新出现后全局刷新 → 回到 closed、
        位置 0。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        light_id = _entity_id(hass, LIGHT_DOMAIN, garage, "P1")
        cover_ids = [_entity_id(hass, COVER_DOMAIN, garage, key) for key in COVER_KEYS]

        await _global_refresh_with_replaced_table(hass, entry, _drop_io("P2"))
        for entity_id in cover_ids:
            state = _state(hass, entity_id)
            assert state.state == STATE_UNKNOWN
            assert ATTR_CURRENT_POSITION not in state.attributes
        assert _state(hass, light_id).state == STATE_OFF
        await _refresh_with_table(hass, entry, devices)

        for entity_id in cover_ids:
            assert _state(hass, entity_id).state == CoverState.CLOSED
