"""
规格基线 2.7 空气净化器逐 IO 测试（OD_MFRESH_M8088）。

依据：规格基线 PDF v2.32 p49（2.7 表）、附录 3.1（p82 名称）、附录 3.5.1
（p86-88 IO 实际值 v 的取值规则与 Java、Python 换算样例）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B8 命名工厂（经 setup_integration_sensors_2_6_7_to_2_7 装载 11 个型号
  各一台，本文件取 2.7 的 OD_MFRESH_M8088）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- 带实际值 v 的 sensor（T、H、PM）有 v 取 v（0 也算存在）；没有 v 时 T、H 的 val 除以
  10（设备表写明，不看 type），PM 按附录 3.5.1 由 type、val 换算，换算不出取 val；
- number 的下发走 HA 的 number.set_value 服务，夹取直调 async_set_native_value
  （HA 服务层会拦截越界值）；switch 的下发走 switch.turn_on 与 switch.turn_off；
- 下发断言 mock_client 的 async_send_single_command；
- 〔配置〕设备配置的 category 为 fan，但没有 fan 平台映射，本设备只出 switch、
  number、sensor 共 7 个实体，不出 fan 实体；
- 〔推论〕PDF p49 的 PM 单位写作 ug/m³，本集成用 HA 的标准写法，微符号为希腊字母
  mu（U+03BC），不是 U+00B5 的微符号；
- 〔配置〕PDF p49 的 RM 只写了取值（0 为 auto，1 至 3 为风量 1 至 3，4 为风量最大，5
  为睡眠模式）、没有写下发命令，本集成按 type 0xCF（设置值）下发。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.number import NumberMode
from homeassistant.components.number.const import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.lifesmart.core.const import (
    DOMAIN,
)
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)

from ..utils.helpers import get_attached_hub, get_loaded_entry_id

# ============================================================================
# === 规格基线 2.7 参数表 ===
# ============================================================================

DEVTYPE = "OD_MFRESH_M8088"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: tuple[tuple[str, str], ...] = (
    (SWITCH_DOMAIN, "O"),
    (NUMBER_DOMAIN, "RM"),
    (SENSOR_DOMAIN, "T"),
    (SENSOR_DOMAIN, "H"),
    (SENSOR_DOMAIN, "PM"),
    (SENSOR_DOMAIN, "FL"),
    (SENSOR_DOMAIN, "UV"),
)

# 规格基线下发命令字面值。〔基线〕p49 O 打开 type=0x81,val=1，关闭 type=0x80,val=0；
# RM 的命令 type 0xCF〔配置〕。
TYPE_ON = 0x81
TYPE_OFF = 0x80
TYPE_SET_VAL = 0xCF

# RM 运行模式。〔基线〕p49 0 为 auto，1 至 3 为风量 1 至 3，4 为风量最大，5 为睡眠模式。
MODE_VALUES = [0, 1, 2, 3, 4, 5]
MODE_IDS = ["auto", "level-1", "level-2", "level-3", "level-max", "sleep"]

# PM2.5 单位用 HA 标准写法：希腊字母 mu（U+03BC）加 g/m³。
PM_UNIT = "\u03bcg/m\u00b3"

# 带实际值 v 的 sensor (devtype, IO 键, 设备类, 单位, 工厂 v)。〔基线〕p49 T 与 H 的 val
# 为实际值乘 10、v 为实际值，PM 的 v 为实际值；设备类、单位与状态类〔配置〕。
V_CASES = [
    (DEVTYPE, "T", "temperature", "°C", 23.5),
    (DEVTYPE, "H", "humidity", "%", 55.0),
    (DEVTYPE, "PM", "pm25", PM_UNIT, 35),
]
V_KEY_CASES = [case[:2] for case in V_CASES]
V_IDS = ["t", "h", "pm"]

# 各设备类对应的处理器。〔基线〕p49：温湿度 val 是实际值乘 10。
V_PROCESSORS = {
    "temperature": "val_div_10",
    "humidity": "val_div_10",
    "pm25": "v_field",
}
PLAIN_KEY_CASES = [case[:2] for case in V_CASES if case[2] == "pm25"]
# 没有 v 时 val 要除以的倍数 (devtype, IO 键, 倍数)。
V_DIVISORS = {"temperature": 10, "humidity": 10}
SCALED_CASES = [
    (case[0], case[1], V_DIVISORS[case[2]]) for case in V_CASES if case[2] in V_DIVISORS
]
SCALED_IDS = [f"{case[0]}-{case[1]}".lower() for case in SCALED_CASES]


# ============================================================================
# === 辅助函数 ===
# ============================================================================


def _find_device(devices: list[dict[str, Any]], devtype: str) -> dict[str, Any]:
    """按 devtype 在设备列表中取出唯一一台设备。"""
    matched = [device for device in devices if device["devtype"] == devtype]
    assert len(matched) == 1, f"设备列表中应恰有一台 {devtype}"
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
    assert entity_id is not None, f"{device['devtype']} 的 {domain}.{io_key} 应已注册"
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
    """取 sensor 或 number 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
    return float(_state(hass, entity_id).state)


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


def _set_ios(devtype: str, io_map: dict[str, dict[str, Any]]):
    """返回 mutate 函数：把新表中目标设备的若干 IO 整个替换为 io_map 给的值。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, devtype)["data"]
        for io_key, io_data in io_map.items():
            data[io_key] = dict(io_data)

    return _mutate


def _drop_ios(devtype: str, io_keys: tuple[str, ...]):
    """返回 mutate 函数：从新表中去掉目标设备的若干 IO。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        data = _find_device(devices, devtype)["data"]
        for io_key in io_keys:
            del data[io_key]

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


def _assert_single_command(
    mock_client: AsyncMock,
    device: dict[str, Any],
    io_key: str,
    command_type: int,
    val: int,
) -> None:
    """断言恰好下发一条单命令，且 (agt, me, idx, type, val) 等于字面值、val 为 int；
    多命令接口未被调用。"""
    mock_client.async_send_single_command.assert_called_once_with(
        device["agt"], device["me"], io_key, command_type, val
    )
    sent_val = mock_client.async_send_single_command.call_args.args[4]
    assert type(sent_val) is int, f"下发 val 应为 int，实际为 {type(sent_val)!r}"
    mock_client.async_send_multi_command.assert_not_called()


async def _number_set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """调用 number.set_value 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


async def _switch_call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """调用 switch 服务（阻塞到执行完成）。"""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


@pytest.fixture
def devices(mock_sensor_devices_2_6_7_to_2_7: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 11 台设备（夹具对象）。"""
    return mock_sensor_devices_2_6_7_to_2_7


@pytest.fixture
def entry(setup_integration_sensors_2_6_7_to_2_7: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_sensors_2_6_7_to_2_7


@pytest.fixture
def device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 OD_MFRESH_M8088 设备。"""
    return _find_device(devices, DEVTYPE)


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierDeviceLevel:
    """OD_MFRESH_M8088 一台：实体注册表集合、设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：switch O、number RM、sensor T、H、PM、FL、UV 共 7 个，不多不少。

        〔基线〕p49 IO idx 列；平台归属〔配置〕。
        """
        expected = {
            (domain, _unique_id(device, io_key)) for domain, io_key in SPEC_ENTITIES
        }

        assert _registry_entities(hass, device) == expected

    async def test_g2_device_registry_model_is_devtype(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G2 装载设备无 fullCls，设备注册表 model 为 devtype。〔推论〕。"""
        assert "fullCls" not in device
        assert _device_entry(hass, device).model == DEVTYPE

    async def test_g3_no_fan_entity_despite_fan_category(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G3 配置的 category 虽为 fan，没有 fan 平台映射：设备条目下不出 fan 实体，
        状态机里也没有 fan 实体。

        〔配置〕只出 switch、number、sensor 三个平台。
        """
        domains = {domain for domain, _ in _registry_entities(hass, device)}

        assert "fan" not in domains
        assert domains == {SWITCH_DOMAIN, NUMBER_DOMAIN, SENSOR_DOMAIN}
        assert hass.states.async_entity_ids("fan") == []


# ============================================================================
# === switch O：开关 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierSwitch:
    """O：type 为奇数表示打开，为偶数表示关闭，与 val 无关。"""

    async def test_s1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S1 实体描述：key O、device_class switch、处理器 type_bit_0_switch；
        命令只有 on 为 (0x81, 1)、off 为 (0x80, 0)；初始：工厂 type 0x80 → off。

        〔基线〕p49 on 下发 type=0x81,val=1，off 下发 type=0x80,val=0；设备类与
        处理器〔配置〕。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        entity = _entity_object(hass, SWITCH_DOMAIN, entity_id)
        description = entity.entity_description
        commands = description.ios["O"].commands
        state = _state(hass, entity_id)

        assert description.key == "O"
        assert description.device_class == "switch"
        assert description.ios["O"].processor_type == "type_bit_0_switch"
        assert set(commands) == {"on", "off"}
        assert (commands["on"].cmd_type, commands["on"].val) == (TYPE_ON, 1)
        assert (commands["off"].cmd_type, commands["off"].val) == (TYPE_OFF, 0)
        assert state.state == STATE_OFF
        assert state.attributes.get("device_class") == "switch"

    @pytest.mark.parametrize(
        ("io_type", "val", "expected_state"),
        [
            (TYPE_ON, 1, STATE_ON),
            (TYPE_OFF, 0, STATE_OFF),
            (1, 0, STATE_ON),
            (0, 1, STATE_OFF),
        ],
        ids=["type-0x81", "type-0x80", "odd-val-0", "even-val-1"],
    )
    async def test_s2_entity_update_follows_type_parity(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        io_type: int,
        val: int,
        expected_state: str,
    ):
        """S2 逐实体信号 O {type, val}：type 为奇数 → on，type 为偶数 → off，
        与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p49
        type%2==1 表示打开，type%2==0 表示关闭，忽略 val。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        seed_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, "O", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "O", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected_state

    async def test_s3_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """S3 全局刷新：hub 整表替换，O 改为 {type 0x81, val 1} → on。装载时交给
        hub 的设备列表（夹具对象）不变（type 仍为 0x80）。〔基线〕p49 type%2==1。"""
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"O": {"type": TYPE_ON, "val": 1}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"]["O"]["type"] == TYPE_OFF

    async def test_s4_turn_on_sends_on_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """S4 经 HA switch.turn_on：下发恰一条单命令 (O, 0x81, 1)，val 为
        int，成功后状态为 on。〔基线〕p49 type=0x81,val=1。"""
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")

        await _switch_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "O", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    async def test_s5_turn_off_sends_off_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """S5 经 HA switch.turn_off：下发恰一条单命令 (O, 0x80, 0)，val 为
        int，成功后状态为 off。

        〔基线〕p49 type=0x80,val=0；先推送 type 0x81 使状态为 on。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        await _push_entity_update(hass, device, "O", {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _switch_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "O", TYPE_OFF, 0)
        assert _state(hass, entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("service", "start_type", "start_state"),
        [
            (SERVICE_TURN_ON, TYPE_OFF, STATE_OFF),
            (SERVICE_TURN_OFF, TYPE_ON, STATE_ON),
        ],
        ids=["turn-on-from-off", "turn-off-from-on"],
    )
    async def test_s6_command_failure_keeps_state(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        service: str,
        start_type: int,
        start_state: str,
    ):
        """S6 下发返回非 0：turn_on（初始 off）与 turn_off（初始 on）都抛
        command_failed，状态与属性保持原值（不伪造乐观更新）。

        〔配置〕命令成功之后才更新本地状态。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "O")
        await _push_entity_update(hass, device, "O", {"type": start_type, "val": 0})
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
# === number RM：运行模式 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierMode:
    """RM：val 为运行模式，0 为 auto，1 至 3 为风量 1 至 3，4 为风量最大，5 为
    睡眠模式。"""

    async def test_n1_description_and_attributes(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """N1 实体描述与属性：key RM；min 0、max 5、step 1、mode box；无设备类、
        无单位；处理器 direct_value；写命令只有 set_value，type 0xCF 且不固定
        val；初始：工厂 val 0 → 0。

        〔基线〕p49 RM val 为运行模式 0 至 5；min、max、step、mode、单位与命令名〔配置〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)
        description = entity.entity_description
        commands = description.ios["RM"].commands
        attributes = _state(hass, entity_id).attributes

        assert description.key == "RM"
        assert description.native_min_value == 0
        assert description.native_max_value == 5
        assert description.native_step == 1
        assert description.mode == NumberMode.BOX
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.ios["RM"].processor_type == "direct_value"
        assert set(commands) == {"set_value"}
        assert commands["set_value"].cmd_type == TYPE_SET_VAL
        assert commands["set_value"].val is None
        assert attributes.get("min") == 0
        assert attributes.get("max") == 5
        assert attributes.get("step") == 1
        assert attributes.get("mode") == "box"
        assert ATTR_UNIT_OF_MEASUREMENT not in attributes
        assert _float_state(hass, entity_id) == 0

    @pytest.mark.parametrize("val", MODE_VALUES, ids=MODE_IDS)
    async def test_n2_entity_update(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """N2 逐实体信号 RM {val}：六种模式 0 至 5 都原样读出。

        先推送 9 使状态不同于期望。〔基线〕p49 RM val 为运行模式 0 至 5。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")
        await _push_entity_update(hass, device, "RM", {"val": 9})
        assert _float_state(hass, entity_id) == 9

        await _push_entity_update(hass, device, "RM", {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize(
        "io_data",
        [
            {"val": True},
            {"val": False},
            {"val": "bad"},
            {"val": None},
            {"type": 0},
        ],
        ids=["bool-true", "bool-false", "string", "none", "no-val"],
    )
    async def test_n3_non_numeric_or_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """N3 逐实体信号 RM 的 val 为布尔、字符串、None 或缺失：状态为 unknown，不
        当作 0。

        〔推论〕布尔与非数值不是数值，缺值不伪造为 0；先推送 val 9 使状态为
        9。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")
        await _push_entity_update(hass, device, "RM", {"val": 9})
        assert _float_state(hass, entity_id) == 9

        await _push_entity_update(hass, device, "RM", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_n4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """N4 全局刷新：hub 整表替换，RM 改为 {val 5} → 5。装载时
        交给 hub 的设备列表（夹具对象）不变（val 仍为 0）。
        〔基线〕p49 RM val 为运行模式 0 至 5。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"RM": {"val": 5}})
        )

        assert _float_state(hass, entity_id) == 5
        assert device["data"]["RM"]["val"] == 0

    @pytest.mark.parametrize("val", MODE_VALUES, ids=MODE_IDS)
    async def test_n5_set_value_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        val: int,
    ):
        """N5 经 HA number.set_value 设置：六种模式 0 至 5 各下发恰一条单命令
        (RM, 0xCF, val)，val 为 int。

        〔基线〕p49 RM 取值 0 至 5；下发 type 0xCF 为〔配置〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")

        await _number_set(hass, entity_id, val)

        _assert_single_command(mock_client, device, "RM", TYPE_SET_VAL, val)

    @pytest.mark.parametrize(
        ("value", "expected_val"),
        [(-1, 0), (6, 5)],
        ids=["below-min", "above-max"],
    )
    async def test_n6_set_value_is_clamped(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        value: float,
        expected_val: int,
    ):
        """N6 越界值夹取到 [0,5] 后下发：-1 → 0，6 → 5。

        HA 的 number.set_value 服务层会拦截越界值，所以这里直接调实体的
        async_set_native_value，覆盖生产代码的夹取。〔基线〕p49 RM 取值 0 至 5。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)

        await entity.async_set_native_value(value)

        _assert_single_command(mock_client, device, "RM", TYPE_SET_VAL, expected_val)

    async def test_n7_command_failure_keeps_state(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """N7 下发返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "RM")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _number_set(hass, entity_id, 3)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === sensor T、H、PM：温度、湿度与 PM2.5 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierVField:
    """带实际值 v 的 sensor：有 v 取 v（含 0）；没有 v 时温湿度的 val 除以 10，PM2.5 按
    附录 3.5.1 由 type、val 换算，换算不出取 val。"""

    @pytest.mark.parametrize(
        ("devtype", "io_key", "device_class", "unit", "factory_v"),
        V_CASES,
        ids=V_IDS,
    )
    async def test_v1_description_and_initial_value(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        device_class: str,
        unit: str,
        factory_v: float,
    ):
        """V1 实体描述：key 为 IO 键、device_class、单位、state_class
        measurement、处理器与 PDF 的 val 含义一致；初始值取工厂 v。

        〔基线〕p49 v 为实际值；设备类、单位与状态类〔配置〕。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == io_key
        assert description.device_class == device_class
        assert description.native_unit_of_measurement == unit
        assert description.state_class == "measurement"
        assert description.ios[io_key].processor_type == V_PROCESSORS[device_class]
        assert _float_state(hass, entity_id) == factory_v
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit
        assert attributes.get("device_class") == device_class
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    @pytest.mark.parametrize("v", [0, 37, 100], ids=["v-0", "v-37", "v-100"])
    async def test_v2_entity_update_prefers_v(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        v: int,
    ):
        """V2 逐实体信号：有 v 时取 v（0 也算存在），忽略 val。

        〔附录〕3.5.1：IO 存在实际值 v 时不需要转换（v=0 也算存在）。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(
            hass, device, io_key, {"type": 0, "val": 3900, "v": 50}
        )
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(
            hass, device, io_key, {"type": 0, "val": 4100, "v": v}
        )

        assert _float_state(hass, entity_id) == v

    @pytest.mark.parametrize(
        ("devtype", "io_key", "divisor"), SCALED_CASES, ids=SCALED_IDS
    )
    @pytest.mark.parametrize(
        ("io_data", "scaled_val"),
        [
            ({"type": 0, "val": 3000}, 3000),
            # 实机样本：温湿度的 type 是 95，附录算法对它不缩放
            ({"type": 95, "val": 197}, 197),
            ({"type": 136, "val": 250}, 250),
            # 倍数只看设备表，不看 type 的精度位
            ({"type": 0x0A, "val": 2350}, 2350),
            # 〔附录〕p88：val 大于 0x7FFF 先减 0x10000
            ({"type": 95, "val": 65486}, -50),
            ({"val": 235}, 235),
            # 〔推论〕v 存在但不是数值时按 v 不存在处理
            ({"type": 0, "val": 3000, "v": "bad"}, 3000),
        ],
        ids=[
            "type-0",
            "type-95-live",
            "type-136",
            "type-0x0a",
            "signed-16-bit",
            "no-type",
            "bad-v",
        ],
    )
    async def test_v3_without_v_divides_by_table_scale(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        divisor: int,
        io_data: dict[str, Any],
        scaled_val: int,
    ):
        """V3 逐实体信号：没有 v 时 val 除以设备表写明的倍数，与 type 无关。

        〔基线〕p49：温湿度的 val 是实际值乘 10；〔附录〕p88 负数按 16 位补码。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _float_state(hass, entity_id) == pytest.approx(scaled_val / divisor)

    @pytest.mark.parametrize(
        ("devtype", "io_key", "divisor"), SCALED_CASES, ids=SCALED_IDS
    )
    async def test_v3_without_v_float32_type_decodes_ieee754(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        divisor: int,
    ):
        """V3b type 是 Float32 时 val 是位布局而不是放大后的整数，按 IEEE 754 解码。

        〔附录〕p84：(type & 0x7e) == 0x2 的 val 才是浮点类型数据。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(
            hass, device, io_key, {"type": 0x02, "val": 0x41C80000}
        )

        assert _float_state(hass, entity_id) == 25.0

    @pytest.mark.parametrize(("devtype", "io_key"), PLAIN_KEY_CASES)
    @pytest.mark.parametrize(
        ("io_data", "expected"),
        [
            # 〔附录〕3.5.1：type 0 精度为 1，val 原样换算。
            ({"type": 0, "val": 3000}, 3000.0),
            # 〔附录〕p88 样例：type 136 即 0x88，(type & 0x78) == 0x08 精度 10，
            # IO.v = getIoFriendVal(136, 250) 返回 25.0
            ({"type": 136, "val": 250}, 25.0),
            # 〔附录〕p88：(type & 0x06) / 2 取 0 至 3，精度 10、100、1000、10000
            ({"type": 0x0A, "val": 2350}, 23.5),
            ({"type": 0x0C, "val": 23500}, 23.5),
            ({"type": 0x0E, "val": 23500}, 2.35),
            # 〔附录〕p88：type 0x04 不满足 (type & 0x78) == 0x08，精度为 1
            ({"type": 0x04, "val": 235}, 235.0),
            # 〔附录〕p88：val 大于 0x7FFF 按 16 位有符号数减 0x10000
            ({"type": 0x08, "val": 0xFFF6}, -1.0),
            # 〔附录〕p86 与 p88：(type & 0x7e) == 0x2 为 Float32，val 按 IEEE754 解码
            ({"type": 0x02, "val": 0x41C80000}, 25.0),
            # 〔附录〕p87：缺 type 无法换算，取 val
            ({"val": 235}, 235.0),
            # 〔推论〕v 存在但不是数值时按 v 不存在处理
            ({"type": 0, "val": 3000, "v": "bad"}, 3000.0),
        ],
        ids=[
            "type-0",
            "pdf-sample-136-250",
            "precision-100",
            "precision-1000",
            "precision-10000",
            "type-0x04-precision-1",
            "signed-16-bit",
            "ieee754-float32",
            "no-type-uses-val",
            "bad-v-uses-val",
        ],
    )
    async def test_v3_entity_update_without_v_falls_back_to_appendix(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
        expected: float,
    ):
        """V3 逐实体信号：缺 v 时按附录 3.5.1 由 type、val 换算，换算不出取 val。

        〔附录〕3.5.1：伪代码 IO.v = getIoFriendVal(type, val)，换算结果非法时
        IO.v = IO_VAL；精度位看 (type & 0x78) == 0x08，不是 type 右移。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)

        await _push_entity_update(hass, device, io_key, io_data)

        assert _float_state(hass, entity_id) == expected

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"type": 0},
            {"v": None},
            {"v": "bad"},
            {"type": 0x1E, "val": 3000},
            {"type": 0x1F, "val": 3000},
            {"type": 0x9E, "val": 3000},
            {"type": 0x9F, "val": 3000},
        ],
        ids=[
            "no-v-no-val",
            "none-v",
            "bad-v-no-val",
            "invalid-0x1e",
            "invalid-0x1f",
            "invalid-0x9e",
            "invalid-0x9f",
        ],
    )
    async def test_v4_without_v_and_val_is_unknown(
        self,
        hass: HomeAssistant,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
        io_data: dict[str, Any],
    ):
        """V4 没有可用的 v 也没有可用的 val → unknown，不当作 0。

        〔附录〕p86：type 的 bit6-1 为 001111 是无效数据，VAL 长度为 0，数据里带 val
        也不取；先推送 v 50 使状态为 50。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        await _push_entity_update(hass, device, io_key, {"type": 0, "v": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, io_key, io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    @pytest.mark.parametrize(("devtype", "io_key"), V_KEY_CASES, ids=V_IDS)
    async def test_v5_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        devtype: str,
        io_key: str,
    ):
        """V5 全局刷新：hub 整表替换，先 {v 42} → 42；再去掉 v → 按设备表
        由 val 换算。装载时交给 hub 的设备列表（夹具对象）不变（v 仍为工厂值）。

        〔基线〕p49 的 val 含义。
        """
        device = _find_device(devices, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, io_key)
        factory_v = device["data"][io_key]["v"]
        device_class = next(
            case[2] for case in V_CASES if case[:2] == (devtype, io_key)
        )

        await _global_refresh_with_replaced_table(
            hass,
            entry,
            _set_ios(devtype, {io_key: {"type": 0, "val": 3000, "v": 42}}),
        )
        assert _float_state(hass, entity_id) == 42

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(devtype, {io_key: {"type": 0, "val": 3000}})
        )
        assert _float_state(hass, entity_id) == 3000 / V_DIVISORS.get(device_class, 1)
        assert device["data"][io_key]["v"] == factory_v


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierPm25Unit:
    """PM：单位是 HA 标准写法，希腊字母 mu（U+03BC）加 g/m³。"""

    async def test_u1_pm25_unit_uses_greek_mu(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """U1 PM 的单位逐字符等于 PM_UNIT：首字符码点 0x03BC（希腊字母 mu），后面
        是 g/m³；实体状态属性里的单位同。

        〔推论〕PDF p49 写作 ug/m³，HA 的 pm25 设备类单位用希腊字母 mu。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "PM")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        unit = entity.entity_description.native_unit_of_measurement
        attributes = _state(hass, entity_id).attributes

        assert unit == PM_UNIT
        assert ord(unit[0]) == 0x03BC
        assert unit[1:] == "g/m\u00b3"
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == PM_UNIT


# ============================================================================
# === sensor FL：滤芯寿命 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierFilterLife:
    """FL：val 为滤芯寿命，范围 0 至 4800，单位小时；状态直取 val。"""

    async def test_f1_description_and_initial_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """F1 实体描述：key FL、无设备类、单位 h、state_class measurement、处理器
        direct_value；初始：工厂 val 3200 → 3200。

        〔基线〕p49 val 为滤芯寿命，范围 0 至 4800，单位 h；状态类〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "FL")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "FL"
        assert description.device_class is None
        assert description.native_unit_of_measurement == "h"
        assert description.state_class == "measurement"
        assert description.ios["FL"].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == 3200
        assert attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "h"
        assert "device_class" not in attributes
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize(
        "val", [0, 3200, 4800], ids=["val-0", "val-3200", "val-4800"]
    )
    async def test_f2_entity_update(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """F2 逐实体信号 FL {val}：状态等于 val（0 与上限 4800 都是有效读数）。

        先推送 100 使状态不同于期望。〔基线〕p49 范围 0 至 4800。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "FL")
        await _push_entity_update(hass, device, "FL", {"val": 100})
        assert _float_state(hass, entity_id) == 100

        await _push_entity_update(hass, device, "FL", {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}],
        ids=["string", "bool", "none", "no-val"],
    )
    async def test_f3_non_numeric_or_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """F3 逐实体信号 FL 的 val 为非数值（字符串、bool）、None 或缺失：状态为
        unknown，不当作 0。

        〔推论〕数值型 sensor 不伪造缺值；先推送 val 3200 使状态为 3200。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "FL")
        await _push_entity_update(hass, device, "FL", {"val": 3200})
        assert _float_state(hass, entity_id) == 3200

        await _push_entity_update(hass, device, "FL", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_f4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """F4 全局刷新：hub 整表替换，FL 改为 {val 4800} → 4800。装载时交给 hub 的
        设备列表（夹具对象）不变（val 仍为 3200）。〔基线〕p49 范围 0 至 4800。"""
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "FL")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"FL": {"val": 4800}})
        )

        assert _float_state(hass, entity_id) == 4800
        assert device["data"]["FL"]["val"] == 3200


# ============================================================================
# === sensor UV：紫外线指数 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierUvIndex:
    """UV：val 为紫外线指数；没有单位、设备类与状态类，按非数值 sensor 处理，val 原样
    作为状态。"""

    async def test_u1_description_and_initial_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """U1 实体描述：key UV、无设备类、无单位、无状态类、处理器 direct_value；
        初始：工厂 val 2 → 状态 2。

        〔基线〕p49 val 为紫外线指数；其余〔配置〕。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "UV")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        state = _state(hass, entity_id)

        assert description.key == "UV"
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.state_class is None
        assert description.ios["UV"].processor_type == "direct_value"
        assert state.state == "2"
        assert "device_class" not in state.attributes
        assert ATTR_UNIT_OF_MEASUREMENT not in state.attributes
        assert "state_class" not in state.attributes

    @pytest.mark.parametrize("val", [0, 3, 11], ids=["val-0", "val-3", "val-11"])
    async def test_u2_entity_update(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """U2 逐实体信号 UV {val}：状态为 val 的整数写法（0 也是有效读数）。

        先推送 7 使状态不同于期望。〔基线〕p49 val 为紫外线指数。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "UV")
        await _push_entity_update(hass, device, "UV", {"val": 7})
        assert _state(hass, entity_id).state == "7"

        await _push_entity_update(hass, device, "UV", {"val": val})

        assert _state(hass, entity_id).state == str(val)

    async def test_u3_string_value_passes_through(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """U3 逐实体信号 UV 的 val 为字符串：非数值 sensor 不过滤，原样作为状态。

        〔配置〕无单位、设备类与状态类的 sensor 不要求数值，val 原样透传。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "UV")

        await _push_entity_update(hass, device, "UV", {"val": "strong"})

        assert _state(hass, entity_id).state == "strong"

    @pytest.mark.parametrize(
        "io_data", [{"val": None}, {"type": 0}], ids=["none", "no-val"]
    )
    async def test_u4_none_or_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """U4 逐实体信号 UV 的 val 为 None 或缺失：状态为 unknown，不当作 0。

        〔推论〕缺值不伪造为 0；先推送 val 3 使状态为 3。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "UV")
        await _push_entity_update(hass, device, "UV", {"val": 3})
        assert _state(hass, entity_id).state == "3"

        await _push_entity_update(hass, device, "UV", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_u5_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """U5 全局刷新：hub 整表替换，UV 改为 {val 11} → 11。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为 2）。〔基线〕p49 val 为紫外线指数。"""
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "UV")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"UV": {"val": 11}})
        )

        assert _state(hass, entity_id).state == "11"
        assert device["data"]["UV"]["val"] == 2


# ============================================================================
# === 可用性 ===
# ============================================================================


# 推送恢复用例：(domain, IO 键, 推送值, 期望状态)。O 推送 type 0x81，RM 推送 3，T、H、
# PM 推送带 v 的新值，FL 推送 4800，UV 推送 3。
PUSH_CASES = [
    (SWITCH_DOMAIN, "O", {"type": TYPE_ON, "val": 1}, STATE_ON),
    (NUMBER_DOMAIN, "RM", {"val": 3}, "3"),
    (SENSOR_DOMAIN, "T", {"val": 250, "v": 25.0}, "25.0"),
    (SENSOR_DOMAIN, "H", {"val": 600, "v": 60.0}, "60.0"),
    (SENSOR_DOMAIN, "PM", {"type": 0, "val": 50, "v": 50}, "50"),
    (SENSOR_DOMAIN, "FL", {"val": 4800}, "4800"),
    (SENSOR_DOMAIN, "UV", {"val": 3}, "3"),
]
AVAILABILITY_CASES = [case[:2] for case in PUSH_CASES]
AVAILABILITY_IDS = [
    "switch-o",
    "number-rm",
    "sensor-t",
    "sensor-h",
    "sensor-pm",
    "sensor-fl",
    "sensor-uv",
]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_7_to_2_7")
class TestAirPurifierAvailability:
    """缺设备 → unavailable，刷新或推送恢复；缺 IO → unknown 但保持可用。"""

    @pytest.mark.parametrize(
        ("domain", "io_key"), AVAILABILITY_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a1_missing_device_unavailable_and_refresh_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
        domain: str,
        io_key: str,
    ):
        """A1 缺设备：hub 整表替换去掉该设备 → 实体 unavailable；表恢复后全局刷新 →
        回到工厂状态。〔配置〕设备缺失即不可用，刷新恢复。"""
        entity_id = _entity_id(hass, domain, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(hass, entry, _drop_device(DEVTYPE))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
        assert io_key in device["data"]

    @pytest.mark.parametrize(
        ("domain", "io_key", "io_data", "expected_state"),
        PUSH_CASES,
        ids=AVAILABILITY_IDS,
    )
    async def test_a2_missing_device_push_recovery(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        domain: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送让它恢复可用并按推送值更新（数值实体取
        推送的数值，开关量实体取推送值对应的 on 或 off）。

        〔配置〕_handle_push 先置可用再更新。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(DEVTYPE))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)

        actual = _state(hass, entity_id).state
        if domain in (SENSOR_DOMAIN, NUMBER_DOMAIN):
            assert float(actual) == float(expected_state)
        else:
            assert actual == expected_state

    @pytest.mark.parametrize(
        ("domain", "io_key"), AVAILABILITY_CASES, ids=AVAILABILITY_IDS
    )
    async def test_a3_missing_io_is_unknown_and_stays_available(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        devices: list[dict[str, Any]],
        device: dict[str, Any],
        domain: str,
        io_key: str,
    ):
        """A3 缺 IO：设备仍在表中但数据里没有该实体的 IO → unknown（不是
        unavailable）；IO 重新出现后全局刷新 → 回到工厂状态。

        〔配置〕IO 缺失值为未知，实体保持可用。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        initial = _state(hass, entity_id).state

        await _global_refresh_with_replaced_table(
            hass, entry, _drop_ios(DEVTYPE, (io_key,))
        )
        assert _state(hass, entity_id).state == STATE_UNKNOWN

        await _refresh_with_table(hass, entry, devices)
        assert _state(hass, entity_id).state == initial
