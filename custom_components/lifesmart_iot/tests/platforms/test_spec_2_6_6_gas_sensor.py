"""
规格基线 2.6.6 气体感应器（燃气）逐 IO 测试（SL_SC_CP）。

依据：规格基线 PDF v2.32 p39（2.6.6 表）、附录 3.1（p80 名称）。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线 PDF 字面值；
- 〔附录〕规格基线附录（3.5.1 IO 实际值）；
- 〔推论〕编排层推论（PM 可否决）；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自 B7 命名工厂（经 setup_integration_sensors_2_6_1_to_2_6_6 装载 12 个型号
  各一台，本文件取 2.6.6 的 SL_SC_CP）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动；
- number 的下发走 HA 的 number.set_value 服务，夹取直调 async_set_native_value
  （HA 服务层会拦截越界值）；switch 的下发走 switch.turn_on 与 switch.turn_off；
- 下发断言 mock_client 的 async_send_single_command；
- PDF p39 的 P2 门限三档，读侧写作低灵敏度 150、中灵敏度 120、高灵敏度 90；下发侧
  说明文字把低灵敏度写作 val=120，与中灵敏度重复，疑似 PDF 笔误，本文件按读侧三档
  90、120、150 断言。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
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
# === 规格基线 2.6.6 参数表 ===
# ============================================================================

DEVTYPE = "SL_SC_CP"

# 实体 (domain, IO 键)。〔基线〕IO idx 列；平台归属与设备类〔配置〕。
SPEC_ENTITIES: tuple[tuple[str, str], ...] = (
    (SENSOR_DOMAIN, "P1"),
    (BINARY_SENSOR_DOMAIN, "P1"),
    (NUMBER_DOMAIN, "P2"),
    (SWITCH_DOMAIN, "P3"),
)

# 规格基线下发命令字面值。〔基线〕p39
TYPE_ON = 0x81  # 手工触发报警音：type=0x81,val=1
TYPE_OFF = 0x80  # 手动消除报警音：type=0x80,val=0
TYPE_SET_SENSITIVITY = 0xDF  # 设置报警器灵敏度：type=0xDF,val=告警门限

# P2 告警门限三档：高灵敏 90、中灵敏 120、低灵敏 150。〔基线〕p39
THRESHOLD_LEVELS = [90, 120, 150]
THRESHOLD_IDS = ["high-90", "medium-120", "low-150"]
# 三档之外的区间内取值也可经 HA 下发。〔基线〕p39 取值不在三档之列时自行判断
THRESHOLD_VALUES = [*THRESHOLD_LEVELS, 105]
THRESHOLD_VALUE_IDS = [*THRESHOLD_IDS, "in-range-105"]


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
    """取 sensor 状态并转成 float（状态字符串可能为 90 或 90.0）。"""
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
def devices(mock_sensor_devices_2_6_1_to_2_6_6: list) -> list[dict[str, Any]]:
    """装载时交给 hub 的 12 台设备（夹具对象）。"""
    return mock_sensor_devices_2_6_1_to_2_6_6


@pytest.fixture
def entry(setup_integration_sensors_2_6_1_to_2_6_6: ConfigEntry) -> ConfigEntry:
    """装载完成的 config entry。"""
    return setup_integration_sensors_2_6_1_to_2_6_6


@pytest.fixture
def device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """装载的 SL_SC_CP 设备。"""
    return _find_device(devices, DEVTYPE)


# ============================================================================
# === 设备层：实体集合与 model ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGasDeviceLevel:
    """SL_SC_CP 一台：实体注册表集合、设备注册表 model。"""

    async def test_g1_entity_registry_set(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """G1 实体注册表集合恰为 SPEC_ENTITIES：sensor 与 binary_sensor P1、number P2、switch P3，
        不多不少。

        〔基线〕p39 IO idx 列；平台归属〔配置〕。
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


# ============================================================================
# === sensor P1：燃气浓度 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGasConcentration:
    """P1：val 为当前燃气浓度值；type 奇偶表示是否超过告警门限（超限状态见 binary_sensor P1）。"""

    async def test_c1_description_and_initial_value(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """C1 实体描述：key P1、无设备类、无单位、state_class measurement、处理器
        direct_value；初始：工厂 val 30 → 30。

        〔基线〕p39 val 为当前燃气浓度值；设备类、单位与状态类〔配置〕（PDF 没有给出
        燃气浓度的单位与设备类）。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P1")
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)
        description = entity.entity_description
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P1"
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.state_class == "measurement"
        assert description.ios["P1"].processor_type == "direct_value"
        assert _float_state(hass, entity_id) == 30
        assert "device_class" not in attributes
        assert ATTR_UNIT_OF_MEASUREMENT not in attributes
        assert attributes.get("state_class") == "measurement"

    @pytest.mark.parametrize("val", [0, 30, 200], ids=["val-0", "val-30", "val-200"])
    async def test_c2_entity_update(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """C2 逐实体信号 P1 {val}：状态等于 val（0 也是有效浓度）。

        先推送 50 使状态不同于期望。〔基线〕p39 val 为当前燃气浓度值。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"val": 50})
        assert _float_state(hass, entity_id) == 50

        await _push_entity_update(hass, device, "P1", {"val": val})

        assert _float_state(hass, entity_id) == val

    @pytest.mark.parametrize(
        "io_data",
        [{"val": "bad"}, {"val": True}, {"val": None}, {"type": 0}],
        ids=["string", "bool", "none", "no-val"],
    )
    async def test_c3_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """C3 逐实体信号 P1 的 val 为非数值（字符串、bool）、None 或缺失：状态为
        unknown，不当作 0。

        〔推论〕非数值与缺值不伪造为 0。
        """
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P1")
        await _push_entity_update(hass, device, "P1", {"val": 30})
        assert _float_state(hass, entity_id) == 30

        await _push_entity_update(hass, device, "P1", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_c4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """C4 全局刷新：hub 整表替换，P1 改为 {val 200} → 200。装载时交给 hub 的设备
        列表（夹具对象）不变（val 仍为 30）。〔基线〕p39 val 为当前燃气浓度值。"""
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P1")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"P1": {"val": 200}})
        )

        assert _float_state(hass, entity_id) == 200
        assert device["data"]["P1"]["val"] == 30


# ============================================================================
# === number P2：燃气浓度告警门限 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGasThreshold:
    """P2：val 越大则灵敏度越低、门限越高；三档为高灵敏 90、中灵敏 120、低灵敏 150。"""

    async def test_t1_description_and_attributes(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """T1 实体描述与属性：key P2；min 90、max 150、step 1、mode box；无设备类、
        无单位；处理器 direct_value；写命令只有 set_sensitivity，type 0xDF 且不固定
        val；初始：工厂 val 120 → 120。

        〔基线〕p39 三档 90、120、150 与 type=0xDF；min、max、step、mode 为〔配置〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)
        description = entity.entity_description
        commands = description.ios["P2"].commands
        attributes = _state(hass, entity_id).attributes

        assert description.key == "P2"
        assert description.native_min_value == 90
        assert description.native_max_value == 150
        assert description.native_step == 1
        assert description.mode == NumberMode.BOX
        assert description.device_class is None
        assert description.native_unit_of_measurement is None
        assert description.ios["P2"].processor_type == "direct_value"
        assert set(commands) == {"set_sensitivity"}
        assert commands["set_sensitivity"].cmd_type == TYPE_SET_SENSITIVITY
        assert commands["set_sensitivity"].val is None
        assert attributes.get("min") == 90
        assert attributes.get("max") == 150
        assert attributes.get("step") == 1
        assert attributes.get("mode") == "box"
        assert ATTR_UNIT_OF_MEASUREMENT not in attributes
        assert _float_state(hass, entity_id) == 120

    @pytest.mark.parametrize("val", THRESHOLD_VALUES, ids=THRESHOLD_VALUE_IDS)
    async def test_t2_entity_update(
        self, hass: HomeAssistant, device: dict[str, Any], val: int
    ):
        """T2 逐实体信号 P2 {val}：三档 90、120、150 与区间内取值 105 都原样读出。

        先推送 140 使状态不同于期望。〔基线〕p39 三档；取值不在三档之列时自行判断，
        本集成直接透传设备上报的数值〔推论〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        await _push_entity_update(hass, device, "P2", {"val": 140})
        assert _float_state(hass, entity_id) == 140

        await _push_entity_update(hass, device, "P2", {"val": val})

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
    async def test_t3_non_numeric_or_missing_val_is_unknown(
        self, hass: HomeAssistant, device: dict[str, Any], io_data: dict[str, Any]
    ):
        """T3 逐实体信号 P2 的 val 为布尔、字符串、None 或缺失：状态为 unknown，不当作
        0。

        〔推论〕布尔与非数值不是数值，缺值不伪造为 0；先推送 val 120 使状态为 120。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        await _push_entity_update(hass, device, "P2", {"val": 120})
        assert _float_state(hass, entity_id) == 120

        await _push_entity_update(hass, device, "P2", io_data)

        assert _state(hass, entity_id).state == STATE_UNKNOWN

    async def test_t4_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """T4 全局刷新：hub 整表替换，P2 改为 {val 150} → 150。装载时交给 hub 的
        设备列表（夹具对象）不变（val 仍为 120）。〔基线〕p39 低灵敏度 val=150。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"P2": {"val": 150}})
        )

        assert _float_state(hass, entity_id) == 150
        assert device["data"]["P2"]["val"] == 120

    @pytest.mark.parametrize("val", THRESHOLD_VALUES, ids=THRESHOLD_VALUE_IDS)
    async def test_t5_set_value_command(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        val: int,
    ):
        """T5 经 HA number.set_value 设置门限：三档 90、120、150 与区间内取值 105
        各下发恰一条单命令 (P2, 0xDF, val)，val 为 int。

        〔基线〕p39 设置报警器灵敏度 type=0xDF，val 越大灵敏度越低；区间内取值
        〔推论〕。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")

        await _number_set(hass, entity_id, val)

        _assert_single_command(mock_client, device, "P2", TYPE_SET_SENSITIVITY, val)

    @pytest.mark.parametrize(
        ("value", "expected_val"),
        [(10, 90), (300, 150)],
        ids=["below-min", "above-max"],
    )
    async def test_t6_set_value_is_clamped(
        self,
        hass: HomeAssistant,
        device: dict[str, Any],
        mock_client: AsyncMock,
        value: float,
        expected_val: int,
    ):
        """T6 越界值夹取到 [90,150] 后下发：10 → 90，300 → 150。

        HA 的 number.set_value 服务层会拦截越界值，所以这里直接调实体的
        async_set_native_value，覆盖生产代码的夹取。〔基线〕p39 门限取值 90 至 150。
        """
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)

        await entity.async_set_native_value(value)

        _assert_single_command(
            mock_client, device, "P2", TYPE_SET_SENSITIVITY, expected_val
        )

    async def test_t7_command_failure_keeps_state(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """T7 下发返回非 0：抛 command_failed，状态与属性保持原值（不回滚也不伪造
        乐观更新）。〔配置〕命令成功之后才更新本地状态。"""
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P2")
        before = _state(hass, entity_id)
        mock_client.async_send_single_command.return_value = 1

        with pytest.raises(HomeAssistantError) as exc_info:
            await _number_set(hass, entity_id, 150)

        assert exc_info.value.translation_key == "command_failed"
        after = _state(hass, entity_id)
        assert after.state == before.state
        assert dict(after.attributes) == dict(before.attributes)


# ============================================================================
# === switch P3：警报音 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGasAlarmSound:
    """P3：type 为奇数表示报警音正在响，为偶数表示没有报警音。"""

    async def test_s1_description_and_initial_state(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """S1 实体描述：key P3、device_class switch、处理器 type_bit_0_switch；命令 on
        为 (0x81, 1)，off 为 (0x80, 0)；初始：工厂 type 0x80 → off。

        〔基线〕p39 手工触发 type=0x81,val=1，手动消除 type=0x80,val=0；设备类与处理器
        〔配置〕。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P3")
        entity = _entity_object(hass, SWITCH_DOMAIN, entity_id)
        description = entity.entity_description
        commands = description.ios["P3"].commands
        state = _state(hass, entity_id)

        assert description.key == "P3"
        assert description.device_class == "switch"
        assert description.ios["P3"].processor_type == "type_bit_0_switch"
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
        """S2 逐实体信号 P3 {type, val}：type 为奇数 → on（报警音正在响），type 为
        偶数 → off，与 val 无关。

        先推送与期望相反的 type，确保每条用例都观察到一次状态变化。〔基线〕p39
        type%2==1 指示报警音正在响，反之没有。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P3")
        seed_type = TYPE_OFF if expected_state == STATE_ON else TYPE_ON
        await _push_entity_update(hass, device, "P3", {"type": seed_type, "val": 0})
        assert _state(hass, entity_id).state != expected_state

        await _push_entity_update(hass, device, "P3", {"type": io_type, "val": val})

        assert _state(hass, entity_id).state == expected_state

    async def test_s3_global_refresh_reads_replaced_hub_table(
        self, hass: HomeAssistant, entry: ConfigEntry, device: dict[str, Any]
    ):
        """S3 全局刷新：hub 整表替换，P3 改为 {type 0x81, val 1} → on。装载时交给 hub
        的设备列表（夹具对象）不变（type 仍为 0x80）。〔基线〕p39 type%2==1。"""
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P3")

        await _global_refresh_with_replaced_table(
            hass, entry, _set_ios(DEVTYPE, {"P3": {"type": TYPE_ON, "val": 1}})
        )

        assert _state(hass, entity_id).state == STATE_ON
        assert device["data"]["P3"]["type"] == TYPE_OFF

    async def test_s4_turn_on_sends_trigger_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """S4 经 HA switch.turn_on 手工触发报警音：下发恰一条单命令
        (P3, 0x81, 1)，val 为 int，成功后状态为 on。〔基线〕p39 type=0x81,val=1。"""
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P3")

        await _switch_call(hass, SERVICE_TURN_ON, entity_id)

        _assert_single_command(mock_client, device, "P3", TYPE_ON, 1)
        assert _state(hass, entity_id).state == STATE_ON

    async def test_s5_turn_off_sends_clear_command(
        self, hass: HomeAssistant, device: dict[str, Any], mock_client: AsyncMock
    ):
        """S5 经 HA switch.turn_off 手动消除报警音：下发恰一条单命令
        (P3, 0x80, 0)，val 为 int，成功后状态为 off。

        〔基线〕p39 type=0x80,val=0；先推送 type 0x81 使状态为 on。
        """
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P3")
        await _push_entity_update(hass, device, "P3", {"type": TYPE_ON, "val": 1})
        assert _state(hass, entity_id).state == STATE_ON

        await _switch_call(hass, SERVICE_TURN_OFF, entity_id)

        _assert_single_command(mock_client, device, "P3", TYPE_OFF, 0)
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
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P3")
        await _push_entity_update(hass, device, "P3", {"type": start_type, "val": 0})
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


# 缺设备推送用例：(domain, IO 键, 推送值, 期望状态)。P1 推送 val 200，P2 推送 150，P3
# 推送 type 0x81。
PUSH_CASES = [
    (SENSOR_DOMAIN, "P1", {"val": 200}, "200"),
    (NUMBER_DOMAIN, "P2", {"val": 150}, "150"),
    (SWITCH_DOMAIN, "P3", {"type": TYPE_ON, "val": 1}, STATE_ON),
]
AVAILABILITY_CASES = [case[:2] for case in PUSH_CASES]
AVAILABILITY_IDS = ["sensor-p1", "number-p2", "switch-p3"]


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGasAvailability:
    """缺设备 → unavailable，只有刷新恢复，推送不恢复；缺 IO → unknown 但保持可用。"""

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
    async def test_a2_missing_device_push_while_missing(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: dict[str, Any],
        domain: str,
        io_key: str,
        io_data: dict[str, Any],
        expected_state: str,
    ):
        """A2 缺设备后该实体 IO 的逐实体推送不让它恢复可用；回到设备表后它可用并按推送值更新（sensor P1
        为 200，number P2 为 150，switch P3 为 on）。

        〔配置〕缺设备期间的推送只更新值，设备回到表里才可用。
        """
        entity_id = _entity_id(hass, domain, device, io_key)
        table = current_table(hass)
        await _global_refresh_with_replaced_table(hass, entry, _drop_device(DEVTYPE))
        assert _state(hass, entity_id).state == STATE_UNAVAILABLE

        await _push_entity_update(hass, device, io_key, io_data)
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
        await async_return_to_table(hass, table)

        actual = _state(hass, entity_id).state
        if domain == SWITCH_DOMAIN:
            assert actual == expected_state
        else:
            assert float(actual) == float(expected_state)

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


# ============================================================================
# === binary_sensor P1：燃气超标 ===
# ============================================================================


@pytest.mark.usefixtures("setup_integration_sensors_2_6_1_to_2_6_6")
class TestGasAlarm:
    """P1 的 type%2==1 表示超过告警门限；数值传感器不受影响。"""

    async def test_b1_type_parity_drives_alarm(
        self, hass: HomeAssistant, device: dict[str, Any]
    ):
        """B1 type 奇数 → on、偶数 → off；type 缺失或为无效数据 → unknown；val 不是
        数字时照样按 type 判定。

        〔基线〕p39 type%2==1；p86 无效数据；设备类〔配置〕。
        """
        alarm = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P1")
        value = _entity_id(hass, SENSOR_DOMAIN, device, "P1")
        assert _state(hass, alarm).attributes["device_class"] == "gas"

        await _push_entity_update(hass, device, "P1", {"type": 0x81, "val": 100})
        assert _state(hass, alarm).state == STATE_ON
        assert _state(hass, value).state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)

        await _push_entity_update(hass, device, "P1", {"type": 0x80, "val": "x"})
        assert _state(hass, alarm).state == STATE_OFF

        for io_data in ({"val": 100}, {"type": 0x1F, "val": 100}, {"type": "x"}):
            await _push_entity_update(hass, device, "P1", io_data)
            assert _state(hass, alarm).state == STATE_UNKNOWN
