"""
规格基线 2.12 智能报警器(CoSS版)逐 IO 测试（SL_ALM）。

依据：规格基线 PDF v2.32 p70（2.12 表：P1 播放控制、P2 音量控制）、附录 3.1（p82
名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录名称；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B11 命名工厂（经 setup_integration_controllers_2_10_to_2_12 装载 10 台设备，
  本文件取 SL_ALM，共 2 个实体：switch.P1、switch.P2）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val)；
- 〔基线〕p70 P1 的 val 为 32 位值 0xAABBCCDD（AABB 为时间或循环次数、CC 为音量、DD
  为音频序号），P2 的 val 为音量，有效位为 0x000000F0；两者的开关状态只看 type 的
  奇偶，不看 val；
- 〔配置〕switch 实体只表达播放与静音的开关；P1 的时长、音量、音频与 P2 的音量由
  number、select 实体读写（见 test_spec_writable_settings.py）。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN, SwitchDeviceClass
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
# === 规格基线 2.12 参数表 ===
# ============================================================================

DEVTYPE = "SL_ALM"
IO_KEYS = ["P1", "P2"]
IO_IDS = ["p1-playback", "p2-volume"]

# 规格基线下发命令字面值。〔基线〕p70 P1 播放 type=0x81,val=1、停止 type=0x80,val=0、设置
# 值并播放 type=0xff、设置值并停止 type=0xfe；P2 取消静音 type=0x81,val=1、设置静音
# type=0x80,val=0；设置值并保持当前播放状态与设置音量都是 type=保持当前值。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_RAW_ON = 0xFF
TYPE_SET_RAW_OFF = 0xFE

# (IO 键, 工厂初始状态)。〔基线〕p70 type%2==1 P1 表示正在播放、P2 表示正常模式；工厂
# P1 为 type 0x80（没有播放）、P2 为 type 0x81（正常模式）。
INITIAL_STATES = [("P1", STATE_OFF), ("P2", STATE_ON)]
# (IO 键, 该 IO 的 32 位 val 例值)。〔基线〕p70 P1 的 0xAABBCCDD、P2 的音量位 0x000000F0。
IO_VALS = [("P1", 0xAABBCCDD), ("P2", 0x000000F0)]
# (IO 键, 工厂初始状态, val 例值)。
SWITCH_CASES = [
    (io_key, initial, val)
    for (io_key, initial), (_, val) in zip(INITIAL_STATES, IO_VALS, strict=True)
]
# type 奇偶决定开关状态，val 被忽略。〔基线〕p70 type%2==1 表示正在播放或正常模式，
# type%2==0 表示没有播放或静音模式。(type, 期望状态)
PARITY_CASES = [
    (TYPE_ON, STATE_ON),
    (TYPE_OFF, STATE_OFF),
    (1, STATE_ON),
    (0, STATE_OFF),
]
PARITY_IDS = ["type-0x81", "type-0x80", "odd-type-1", "even-type-0"]

# 缺设备期间发送的推送。〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
PUSH_ON = {"type": TYPE_ON, "val": 1}


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """在设备列表中取出唯一一台 SL_ALM。"""
    matched = [device for device in devices if device["devtype"] == DEVTYPE]
    assert len(matched) == 1, f"设备列表中应恰有一台 {DEVTYPE}"
    return matched[0]


def _unique_id(device: dict[str, Any], io_key: str) -> str:
    """按生产公式生成实体 unique_id（与 hub 逐实体信号名同源）。"""
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _entity_id(hass: HomeAssistant, device: dict[str, Any], io_key: str) -> str:
    """经实体注册表按 unique_id 取 switch 的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        SWITCH_DOMAIN, DOMAIN, _unique_id(device, io_key)
    )
    assert entity_id is not None, f"{device['me']} 的 switch.{io_key} 应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, entity_id: str) -> Any:
    """取已加载的 switch 实体对象。"""
    entity = hass.data["entity_components"][SWITCH_DOMAIN].get_entity(entity_id)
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


def _drop_ios(io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices)["data"]
        for io_key in io_keys:
            del data[io_key]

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


async def _switch_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 switch 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


@pytest.fixture
def devices(mock_controller_devices_2_10_to_2_12: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 10 台设备（夹具对象），本文件取其中 SL_ALM。"""
    return mock_controller_devices_2_10_to_2_12


@pytest.fixture
def entry(setup_integration_controllers_2_10_to_2_12: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_controllers_2_10_to_2_12


@pytest.fixture
def alarm(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_ALM 设备。"""
    return _find_device(devices)


# ============================================================================
# === 设备层：实体集合、model、实体描述 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAlarmDeviceLevel:
    """SL_ALM 一台：switch.P1、switch.P2 两个实体、设备注册表条目与命令声明。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, alarm: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 switch P1、P2 与 P1、P2 的设置实体，不多不少。

        〔基线〕p70 IO idx 列；平台归属〔配置〕。
        """
        assert _registry_entities(hass, alarm) == {
            (SWITCH_DOMAIN, _unique_id(alarm, "P1")),
            (SWITCH_DOMAIN, _unique_id(alarm, "P2")),
            ("select", _unique_id(alarm, "P1_duration_mode")),
            ("number", _unique_id(alarm, "P1_duration")),
            ("number", _unique_id(alarm, "P1_volume")),
            ("number", _unique_id(alarm, "P1_tone")),
            ("number", _unique_id(alarm, "P2_volume")),
        }

    async def test_g2_device_registry_model_and_name(
        self, hass: HomeAssistant, alarm: dict[str, Any]
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 SL_ALM，name 为设备名。

        〔推论〕model 取 devtype；name 取工厂设备名。
        """
        device_entry = _device_entry(hass, alarm)

        assert "fullCls" not in alarm
        assert device_entry.model == DEVTYPE
        assert device_entry.name == alarm["name"]

    @pytest.mark.parametrize(("io_key", "initial"), INITIAL_STATES, ids=IO_IDS)
    async def test_g3_description_and_initial_state(
        self, hass: HomeAssistant, alarm: dict[str, Any], io_key: str, initial: str
    ):
        """G3 switch 实体描述：key 为 IO 键、device_class switch、entity_category 为
        空（注册表与描述一致）、处理器 type_bit_0_switch；初始为工厂 type 的奇偶。

        〔基线〕p70 type%2==1 为正在播放（P1）或正常模式（P2）；设备类、实体类别与处理器
        〔配置〕。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        description = _entity_object(hass, entity_id).entity_description
        registry_entry = er.async_get(hass).async_get(entity_id)
        state = _state(hass, entity_id)

        assert description.key == io_key
        assert description.device_class == SwitchDeviceClass.SWITCH
        assert description.entity_category is None
        assert registry_entry is not None
        assert registry_entry.entity_category is None
        assert description.ios[io_key].processor_type == "type_bit_0_switch"
        assert state.state == initial
        assert state.attributes.get("device_class") == SwitchDeviceClass.SWITCH

    async def test_g4_p1_declared_commands(
        self, hass: HomeAssistant, alarm: dict[str, Any]
    ):
        """G4 P1 声明的命令恰为 on (0x81, 1)、off (0x80, 0)、set_config_on (0xFF)、
        set_config_off (0xFE)、set_config_keep（type 取该 IO 当前 type）；后三者的 val
        须由调用方给出。

        〔基线〕p70 播放 type=0x81,val=1，停止 type=0x80,val=0，设置值并播放
        type=0xff，设置值并停止 type=0xfe，设置值并保持当前播放状态 type=保持当前值。
        """
        entity_id = _entity_id(hass, alarm, "P1")
        commands = _entity_object(hass, entity_id).entity_description.ios["P1"].commands

        assert set(commands) == {
            "on",
            "off",
            "set_config_on",
            "set_config_off",
            "set_config_keep",
        }
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert commands["set_config_on"].cmd_type == TYPE_SET_RAW_ON
        assert commands["set_config_on"].val is None
        assert commands["set_config_off"].cmd_type == TYPE_SET_RAW_OFF
        assert commands["set_config_off"].val is None
        assert commands["set_config_keep"].type_from_state is True
        assert commands["set_config_keep"].cmd_type is None
        assert commands["set_config_keep"].val is None

    async def test_g5_p2_declared_commands(
        self, hass: HomeAssistant, alarm: dict[str, Any]
    ):
        """G5 P2 声明的命令恰为 on 与 unmute (0x81, 1)、off 与 mute (0x80, 0)、
        set_volume（type 取该 IO 当前 type）；set_volume 的 val 须由调用方给出。

        〔基线〕p70 取消静音 type=0x81,val=1，设置静音 type=0x80,val=0，设置音量
        type=保持当前值。
        """
        entity_id = _entity_id(hass, alarm, "P2")
        commands = _entity_object(hass, entity_id).entity_description.ios["P2"].commands

        assert set(commands) == {"on", "off", "unmute", "mute", "set_volume"}
        for name in ("on", "unmute"):
            assert (commands[name].cmd_type, commands[name].val) == (TYPE_ON, 1)
        for name in ("off", "mute"):
            assert (commands[name].cmd_type, commands[name].val) == (TYPE_OFF, 0)
        assert commands["set_volume"].type_from_state is True
        assert commands["set_volume"].cmd_type is None
        assert commands["set_volume"].val is None


# ============================================================================
# === P1 播放控制、P2 音量控制：开关状态 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAlarmSwitches:
    """P1、P2：type 为奇数表示打开，为偶数表示关闭，与 32 位 val 无关。"""

    @pytest.mark.parametrize(("io_type", "expected"), PARITY_CASES, ids=PARITY_IDS)
    @pytest.mark.parametrize(("io_key", "val"), IO_VALS, ids=IO_IDS)
    async def test_s1_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        alarm: dict[str, Any],
        io_key: str,
        val: int,
        io_type: int,
        expected: str,
    ):
        """S1 逐实体信号 {type, val}：type 为奇数 → on，为偶数 → off；val 取该 IO 的
        32 位例值（P1 为 0xAABBCCDD，P2 为 0x000000F0）与 0 都不影响状态。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p70
        type%2==1 与 type%2==0 的含义，val 只描述时间、音量与音频序号。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        seed_type = TYPE_OFF if expected == STATE_ON else TYPE_ON

        for pushed_val in (val, 0):
            await _push_entity_update(
                hass, alarm, io_key, {"type": seed_type, "val": pushed_val}
            )
            assert _state(hass, entity_id).state != expected
            await _push_entity_update(
                hass, alarm, io_key, {"type": io_type, "val": pushed_val}
            )
            assert _state(hass, entity_id).state == expected

    @pytest.mark.parametrize(("io_key", "initial", "val"), SWITCH_CASES, ids=IO_IDS)
    async def test_s2_global_refresh_and_missing_io(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        alarm: dict[str, Any],
        io_key: str,
        initial: str,
        val: int,
    ):
        """S2 全局刷新：hub 整表替换，IO 翻转为与初始相反的状态（带该 IO 的 32 位
        例值）；去掉该 IO → unknown（不是 unavailable）；换回原表 → 回到初始状态。
        装载时交给 hub 的设备列表（夹具对象）不变。

        〔基线〕p70 type%2==1 与 type%2==0 的含义；缺 IO 为未知〔配置〕。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        flipped_type = TYPE_OFF if initial == STATE_ON else TYPE_ON
        flipped_state = STATE_OFF if initial == STATE_ON else STATE_ON
        flipped_io = {"type": flipped_type, "val": val}

        await _global_refresh_with_replaced_table(
            hass, entry, _set_io(io_key, flipped_io)
        )
        assert _state(hass, entity_id).state == flipped_state
        assert alarm["data"][io_key] != flipped_io
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios((io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        assert _state(hass, entity_id).state == initial


# ============================================================================
# === 下发 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAlarmCommands:
    """P1、P2：打开下发 type=0x81,val=1，关闭下发 type=0x80,val=0。"""

    @pytest.mark.parametrize("io_key", IO_KEYS, ids=IO_IDS)
    async def test_m1_turn_on_sends_on_command(
        self,
        hass: HomeAssistant,
        alarm: dict[str, Any],
        mock_client: AsyncMock,
        io_key: str,
    ):
        """M1 经 HA switch.turn_on：下发恰一条单命令 (IO 键, 0x81, 1)，val 为 int，成功
        后状态为 on（P1 开始播放，P2 取消静音）。

        先推送 type 0x80 使状态为 off。〔基线〕p70 播放与取消静音都下发 type=0x81,
        val=1。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        await _push_entity_update(hass, alarm, io_key, {"type": TYPE_OFF, "val": 0})
        assert _state(hass, entity_id).state == STATE_OFF

        await _switch_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_commands(mock_client, alarm, [(io_key, TYPE_ON, 1)])
        assert _state(hass, entity_id).state == STATE_ON

    @pytest.mark.parametrize("io_key", IO_KEYS, ids=IO_IDS)
    async def test_m2_turn_off_sends_off_command(
        self,
        hass: HomeAssistant,
        alarm: dict[str, Any],
        mock_client: AsyncMock,
        io_key: str,
    ):
        """M2 经 HA switch.turn_off：下发恰一条单命令 (IO 键, 0x80, 0)，val 为 int，成
        功后状态为 off（P1 停止播放，P2 设置静音）。

        先推送 type 0x81 使状态为 on。〔基线〕p70 停止与设置静音都下发 type=0x80,
        val=0。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        await _push_entity_update(hass, alarm, io_key, {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _switch_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_commands(mock_client, alarm, [(io_key, TYPE_OFF, 0)])
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    @pytest.mark.parametrize("io_key", IO_KEYS, ids=IO_IDS)
    async def test_m3_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        alarm: dict[str, Any],
        mock_client: AsyncMock,
        io_key: str,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """M3 下发返回非 0：turn_on（先推送 type 0x80 为 off）与 turn_off（先推送 type
        0x81 为 on）都抛 command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        await _push_entity_update(hass, alarm, io_key, {"type": start_type, "val": 0})
        before = _state(hass, entity_id)
        assert before.state == start_state
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _switch_call(hass, service, entity_id)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === 可用性 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_controllers_2_10_to_2_12")
class TestAlarmAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        alarm: dict[str, Any],
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → P1、P2 两个实体都 unavailable；表恢复
        后全局刷新 → 回到工厂状态（P1 off、P2 on）。

        〔配置〕设备缺失即不可用，刷新恢复。
        """
        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        for io_key in IO_KEYS:
            entity_id = _entity_id(hass, alarm, io_key)
            assert _state(hass, entity_id).state == STATE_UNAVAILABLE
        await _refresh_with_table(hass, entry, devices)

        for io_key, initial in INITIAL_STATES:
            assert _state(hass, _entity_id(hass, alarm, io_key)).state == initial

    @pytest.mark.parametrize("io_key", IO_KEYS, ids=IO_IDS)
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        alarm: dict[str, Any],
        io_key: str,
    ):
        """A2 缺设备后该 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（on），另一个 IO
        仍 unavailable。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用；各 switch 只订阅自己的 IO。
        """
        entity_id = _entity_id(hass, alarm, io_key)
        other_key = "P2" if io_key == "P1" else "P1"
        before = {
            other: hass.states.get(other).state
            for other in [_entity_id(hass, alarm, "P1" if io_key == "P2" else "P2")]
        }
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device)
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, alarm, io_key, PUSH_ON)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        assert _state(hass, entity_id).state == STATE_ON
        other_id = _entity_id(hass, alarm, other_key)
        assert _state(hass, other_id).state == before[other_id]

    async def test_a3_missing_ios_are_unknown_and_stay_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        alarm: dict[str, Any],
    ):
        """A3 缺 IO：设备仍在表中但数据里没有 P1 与 P2 → 两个实体都 unknown（不是
        unavailable）；P1、P2 重新出现后全局刷新 → 回到工厂状态（P1 off、P2 on）。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(("P1", "P2"))
        )
        for io_key in IO_KEYS:
            entity_id = _entity_id(hass, alarm, io_key)
            assert _state(hass, entity_id).state == STATE_UNKNOWN
        await _refresh_with_table(hass, entry, devices)

        for io_key, initial in INITIAL_STATES:
            assert _state(hass, _entity_id(hass, alarm, io_key)).state == initial
