"""
规格基线 2.1 插座系列逐 IO 测试（2.1.1 传统插座系列、2.1.2 计量插座系列）。

依据：规格基线 2.1.1、2.1.2（经仓库规格 md），计划 tmp/2026-11-26-gen2-b1/plan-b1-v2.md 第 6 节。

每条用例的期望来源标在注释中：
- 〔基线〕规格基线字面值；
- 〔推论〕编排层或计划节点推论（PM 可否决），不计入 ADR-0002 验收证据的注明；
- 〔配置〕配置设计值，非规格来源。

通用做法：
- 设备取自测试工厂（经 setup_integration_outlets_2_1 装载 9 个型号各一台）；
- 状态解析覆盖三条路径：初始装载、逐实体推送信号 push_signal、全局刷新；
- 全局刷新一律模拟 hub 整表替换：hub.get_devices 返回深拷贝后改目标 IO 的新列表，
  装载时交给 hub 的设备列表（夹具对象）保持不动（对应 core/hub.py 中
  self.devices = new_devices 的整表替换）；
- 下发断言 mock_client.async_send_single_command 的 (agt, me, idx, type, val) 等于字面值。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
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
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    EntityCategory,
)
from homeassistant.core import HomeAssistant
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

from ..utils.helpers import get_attached_hub, get_loaded_entry_id

# 规格基线 2.1.1 的 O 口与 2.1.2 的 P1 口（开关），共 9 个 IO。
OUTLET_SWITCH_IOS = [
    ("SL_OL", "O"),
    ("SL_OL_3C", "O"),
    ("SL_OL_DE", "O"),
    ("SL_OL_UK", "O"),
    ("SL_OL_UL", "O"),
    ("OD_WE_OT1", "P1"),
    ("SL_OE_3C", "P1"),
    ("SL_OE_DE", "P1"),
    ("SL_OE_W", "P1"),
]
OUTLET_SWITCH_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in OUTLET_SWITCH_IOS]

# 规格基线 2.1.2 计量插座系列（Devtype/Cls 列合并单元格中的 3 个型号）。
METER_DEVTYPES = ["SL_OE_3C", "SL_OE_DE", "SL_OE_W"]

# 规格基线下发命令字面值。
TYPE_ON = 0x81  # 打开 / 使能：type=0x81,val=1
TYPE_OFF = 0x80  # 关闭 / 不使能：type=0x80,val=0
TYPE_ENABLE_AND_SET = 207  # 使能并且设置门限：type=207；val=门限值
TYPE_DISABLE_AND_SET = 206  # 不使能并且设置门限：type=206；val=门限值

# 规格基线 2.1.2 P2/P3 下发命令描述中的浮点例值：1024913643 表示 0.03685085。
SPEC_FLOAT_EXAMPLE_VAL = 1024913643
SPEC_FLOAT_EXAMPLE_VALUE = 0.03685085
# 例值给到小数点后 8 位，按末位半个单位比较。
SPEC_FLOAT_EXAMPLE_TOLERANCE = 5e-9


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
    ), f"{device['devtype']} 的 {domain}.{sub_key} 实体应已注册"
    return entity_id


def _entity_object(hass: HomeAssistant, domain: str, entity_id: str) -> Any:
    """取已加载的实体对象。"""
    entity = hass.data["entity_components"][domain].get_entity(entity_id)
    assert entity is not None, f"{entity_id} 实体对象应存在"
    return entity


def _float_state(hass: HomeAssistant, entity_id: str) -> float:
    """取实体状态并转为浮点数。"""
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} 应有状态"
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

    对应 core/hub.py 两处 ``self.devices = new_devices`` 之后的全局刷新：
    hub 当前表换成新列表（深拷贝后由 mutate 修改目标 IO），装载时交给 hub 的
    设备列表（夹具对象 loaded_devices）保持不动。返回该列表供断言。
    """
    hub = get_attached_hub(entry)

    new_devices = copy.deepcopy(hub.get_devices())
    mutate(new_devices)
    hub.get_devices.return_value = new_devices

    async_dispatcher_send(hass, refresh_signal(entry.entry_id))
    await hass.async_block_till_done()
    return loaded_devices


def _set_io(devtype: str, sub_key: str, io_data: dict[str, Any]):
    """返回 mutate 函数：把新表中目标设备的目标 IO 改为 io_data。"""

    def _mutate(devices: list[dict[str, Any]]) -> None:
        _find_device(devices, devtype)["data"][sub_key] = dict(io_data)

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


# ============================================================================
# === 6.1 O / P1 开关（9 个 IO） ===
# ============================================================================


class TestOutletSwitchIO:
    """2.1.1 的 O 口与 2.1.2 的 P1 口：type%2==1 打开、type%2==0 关闭，均忽略 val。"""

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), OUTLET_SWITCH_IOS, ids=OUTLET_SWITCH_IDS
    )
    async def test_a1_initial_state_on(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """A1 初始装载：工厂 type 0x81 → on。〔基线〕type%2==1,表示打开。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        assert hass.states.get(entity_id).state == STATE_ON

    @pytest.mark.parametrize(
        ("io_data", "expected_state"),
        [
            # A2〔基线〕type%2==0,表示关闭
            ({"type": 0x80, "val": 0}, STATE_OFF),
            # A3〔基线〕type%2==1,表示打开
            ({"type": 0x81, "val": 1}, STATE_ON),
            # A4〔基线〕打开时忽略val值
            ({"type": 0x81, "val": 0}, STATE_ON),
            # A5〔基线〕关闭时忽略val值
            ({"type": 0x80, "val": 1}, STATE_OFF),
            # A6〔推论〕按 type%2 规则构造的值：奇数 0x01 → 打开（val 0 被忽略）
            ({"type": 0x01, "val": 0}, STATE_ON),
            # A6〔推论〕按 type%2 规则构造的值：偶数 0x00 → 关闭（val 1 被忽略）
            ({"type": 0x00, "val": 1}, STATE_OFF),
        ],
        ids=[
            "A2-even-off",
            "A3-odd-on",
            "A4-ignore-val-on",
            "A5-ignore-val-off",
            "A6-type-0x01-on",
            "A6-type-0x00-off",
        ],
    )
    @pytest.mark.parametrize(
        ("devtype", "sub_key"), OUTLET_SWITCH_IOS, ids=OUTLET_SWITCH_IDS
    )
    async def test_a2_a6_entity_update_parity(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
        io_data: dict,
        expected_state: str,
    ):
        """A2–A6 逐实体信号：按 type 奇偶判定开关，忽略 val。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 1}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, sub_key, opposite_io)
        assert hass.states.get(entity_id).state == opposite_state

        await _push_entity_update(hass, device, sub_key, io_data)
        assert hass.states.get(entity_id).state == expected_state

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), OUTLET_SWITCH_IOS, ids=OUTLET_SWITCH_IDS
    )
    async def test_a7_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """A7 全局刷新：hub 整表替换，该 IO 改为 type 0x80 → off。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        assert hass.states.get(entity_id).state == STATE_ON

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            setup_integration_outlets_2_1,
            mock_outlet_devices_2_1,
            _set_io(devtype, sub_key, {"type": 0x80, "val": 0}),
        )

        assert hass.states.get(entity_id).state == STATE_OFF
        # 装载时交给 hub 的设备列表（夹具对象）未变：状态只可能来自 hub 当前表。
        assert _find_device(loaded_devices, devtype)["data"][sub_key]["type"] == 0x81

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), OUTLET_SWITCH_IOS, ids=OUTLET_SWITCH_IDS
    )
    async def test_a8_turn_on_command(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """A8 打开下发：type=0x81,val=1。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, sub_key, 0x81, 1)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), OUTLET_SWITCH_IOS, ids=OUTLET_SWITCH_IDS
    )
    async def test_a9_turn_off_command(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        sub_key: str,
    ):
        """A9 关闭下发：type=0x80,val=0。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, sub_key, 0x80, 0)

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), OUTLET_SWITCH_IOS, ids=OUTLET_SWITCH_IDS
    )
    async def test_a10_device_class_outlet(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """A10 设备类 outlet。〔配置〕RC19 显式声明值，非规格内容。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, sub_key)

        assert hass.states.get(entity_id).attributes.get("device_class") == "outlet"


# ============================================================================
# === 6.2 2.1.2 P2 用电量 / P3 功率（sensor） ===
# ============================================================================

# 每个 IO 的期望：初始值与单位〔基线〕；device_class、state_class〔配置〕；
# 无 v 浮点 type 的载荷 val 与解码结果〔基线〕IEEE 754 解码，type 3〔推论〕附录 3.4.1。
METER_SENSOR_IOS = {
    "P2": {
        "initial": 1.5,
        "unit": "kWh",  # 〔基线〕单位为度(kwh)
        "device_class": "energy",
        "state_class": "total_increasing",
        "float_val": 1069547520,  # 0x3FC00000
        "float_value": 1.5,
    },
    "P3": {
        "initial": 1200.0,
        "unit": "W",  # 〔基线〕单位为w
        "device_class": "power",
        "state_class": "measurement",
        "float_val": 1153142784,  # 0x44BB9000
        "float_value": 1500.5,
    },
}
METER_SENSOR_CASES = [
    (devtype, sub_key) for devtype in METER_DEVTYPES for sub_key in METER_SENSOR_IOS
]
METER_SENSOR_IDS = [f"{devtype}-{sub_key}" for devtype, sub_key in METER_SENSOR_CASES]


class TestMeterEnergyPowerSensorIO:
    """2.1.2 P2 用电量、P3 功率：val 为 IEEE 754 浮点数的 32 位整数表示，v 可直接使用。"""

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), METER_SENSOR_CASES, ids=METER_SENSOR_IDS
    )
    async def test_b1_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """B1 初始装载（有 v）：值与单位〔基线〕；device_class、state_class〔配置〕。"""
        spec = METER_SENSOR_IOS[sub_key]
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        state = hass.states.get(entity_id)
        assert float(state.state) == spec["initial"]
        assert state.attributes.get("unit_of_measurement") == spec["unit"]
        assert state.attributes.get("device_class") == spec["device_class"]
        assert state.attributes.get("state_class") == spec["state_class"]

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), METER_SENSOR_CASES, ids=METER_SENSOR_IDS
    )
    async def test_b2_no_v_float_type_decodes_ieee754(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """B2 无 v、浮点 type：按 IEEE 754 解码 val。

        〔基线〕若不存在v值，则需要手动转换；type 3〔推论〕附录 3.4.1 例值。
        P2 的解码结果与初始值相同，另以写状态次数确认更新确实被处理。
        """
        spec = METER_SENSOR_IOS[sub_key]
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)
        entity = _entity_object(hass, SENSOR_DOMAIN, entity_id)

        with patch.object(
            entity, "async_write_ha_state", wraps=entity.async_write_ha_state
        ) as write_spy:
            await _push_entity_update(
                hass, device, sub_key, {"type": 3, "val": spec["float_val"]}
            )

        write_spy.assert_called_once()
        assert _float_state(hass, entity_id) == spec["float_value"]

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), METER_SENSOR_CASES, ids=METER_SENSOR_IDS
    )
    async def test_b3_spec_example_value(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """B3 规格例值：1024913643 表示的是浮点值 0.03685085。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        await _push_entity_update(
            hass, device, sub_key, {"type": 3, "val": SPEC_FLOAT_EXAMPLE_VAL}
        )

        assert _float_state(hass, entity_id) == pytest.approx(
            SPEC_FLOAT_EXAMPLE_VALUE, abs=SPEC_FLOAT_EXAMPLE_TOLERANCE
        )

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), METER_SENSOR_CASES, ids=METER_SENSOR_IDS
    )
    async def test_b4_v_takes_precedence(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """B4 v 优先：v值可以直接使用。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        await _push_entity_update(
            hass, device, sub_key, {"type": 3, "v": 2.25, "val": 1069547520}
        )

        assert _float_state(hass, entity_id) == 2.25

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), METER_SENSOR_CASES, ids=METER_SENSOR_IDS
    )
    async def test_b5_no_v_no_type_decodes_ieee754(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """B5 无 v、无 type：仍按 IEEE 754 解码 val。

        〔基线〕p7-8 直接写明 P2、P3 的 val 是 IEEE 754 浮点数的 32 位整数表示，没有以
        type 为条件；不能把 1069547520 当成用电量。
        """
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        await _push_entity_update(hass, device, sub_key, {"val": 1069547520})

        assert _float_state(hass, entity_id) == 1.5

    @pytest.mark.parametrize(
        ("devtype", "sub_key"), METER_SENSOR_CASES, ids=METER_SENSOR_IDS
    )
    async def test_b6_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        sub_key: str,
    ):
        """B6 全局刷新：hub 整表替换，该 IO 改为规格例值 → 0.03685085。〔基线〕"""
        spec = METER_SENSOR_IOS[sub_key]
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, sub_key)

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            setup_integration_outlets_2_1,
            mock_outlet_devices_2_1,
            _set_io(devtype, sub_key, {"type": 3, "val": SPEC_FLOAT_EXAMPLE_VAL}),
        )

        assert _float_state(hass, entity_id) == pytest.approx(
            SPEC_FLOAT_EXAMPLE_VALUE, abs=SPEC_FLOAT_EXAMPLE_TOLERANCE
        )
        # 装载时交给 hub 的设备列表（夹具对象）未变：状态只可能来自 hub 当前表。
        assert (
            _find_device(loaded_devices, devtype)["data"][sub_key]["v"]
            == spec["initial"]
        )


# ============================================================================
# === 6.3 P4 功率门限（number） ===
# ============================================================================


class TestMeterPowerThresholdNumber:
    """2.1.2 P4 功率门限：值为整数，单位 w；设门限按当前 type 奇偶选 207/206。"""

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c1_initial_value_and_unit(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """C1 初始装载：工厂 val 3000 → 3000；单位 W。〔基线〕单位为w。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")

        state = hass.states.get(entity_id)
        assert float(state.state) == 3000
        assert state.attributes.get("unit_of_measurement") == "W"

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c2_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """C2 属性：device_class power〔配置〕；min 0、max 3500、step 1
        〔配置〕非规格来源，PM 裁定。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")

        attributes = hass.states.get(entity_id).attributes
        assert attributes.get("device_class") == "power"
        assert attributes.get("min") == 0
        assert attributes.get("max") == 3500
        assert attributes.get("step") == 1

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c3_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """C3 逐实体信号 {type: 0x81, val: 2000} → 2000。〔基线〕值为整数。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")

        await _push_entity_update(hass, device, "P4", {"type": 0x81, "val": 2000})

        assert _float_state(hass, entity_id) == 2000

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c4_global_refresh_reads_replaced_hub_table(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """C4 全局刷新：hub 整表替换，P4 改为 {type: 0x80, val: 2500} → 2500。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")

        loaded_devices = await _global_refresh_with_replaced_table(
            hass,
            setup_integration_outlets_2_1,
            mock_outlet_devices_2_1,
            _set_io(devtype, "P4", {"type": 0x80, "val": 2500}),
        )

        assert _float_state(hass, entity_id) == 2500
        # 装载时交给 hub 的设备列表（夹具对象）未变：状态只可能来自 hub 当前表。
        assert _find_device(loaded_devices, devtype)["data"]["P4"]["val"] == 3000

    @pytest.mark.parametrize(
        ("current_type", "expected_type"),
        [
            # C5 使能态（type 奇数 0x81）→ 使能并且设置门限 207
            # 207〔基线〕；按奇偶选择〔PM 答复〕
            (0x81, TYPE_ENABLE_AND_SET),
            # C6 设备上报 207（奇数）→ 207〔推论〕设备会上报 207 属推论
            (207, TYPE_ENABLE_AND_SET),
            # C7 不使能态（type 偶数 0x80）→ 不使能并且设置门限 206
            # 206〔基线〕；按奇偶选择〔PM 答复〕
            (0x80, TYPE_DISABLE_AND_SET),
            # C8 设备上报 206（偶数）→ 206〔推论〕
            (206, TYPE_DISABLE_AND_SET),
        ],
        ids=[
            "C5-type-0x81-207",
            "C6-type-207-207",
            "C7-type-0x80-206",
            "C8-type-206-206",
        ],
    )
    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c5_c8_set_threshold_command_by_parity(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        current_type: int,
        expected_type: int,
    ):
        """C5–C8 设门限：按当前 P4 type 奇偶选 207/206，val=门限值且为 int。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        await _push_entity_update(
            hass, device, "P4", {"type": current_type, "val": 3000}
        )
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 1500},
            blocking=True,
        )

        _assert_single_command(mock_client, device, "P4", expected_type, 1500)

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    @pytest.mark.parametrize(
        ("io_type", "command_type"),
        [("0x81", 207), ("129", 207), ("0x80", 206)],
        ids=["hex-on", "decimal-on", "hex-off"],
    )
    async def test_c8b_string_type_selects_command(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        io_type: str,
        command_type: int,
    ):
        """C8b 上报的 type 是字符串时归一后再选命令。〔基线〕p8 使能发 207、不使能发 206。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        await _push_entity_update(hass, device, "P4", {"type": io_type, "val": 3000})
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 2000},
            blocking=True,
        )

        _assert_single_command(mock_client, device, "P4", command_type, 2000)

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    @pytest.mark.parametrize(
        "io_data",
        [
            {"val": 3000},
            {"type": "bad", "val": 3000},
            # 〔基线〕p86：type 的 bit6-1 为 001111 是无效数据，不能当成不使能
            {"type": 0x1E, "val": 3000},
            {"type": 0x9F, "val": 3000},
        ],
        ids=["no-type", "bad-type", "invalid-0x1e", "invalid-0x9f"],
    )
    async def test_c9_unknown_enable_state_raises(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
        io_data: dict[str, Any],
    ):
        """C9 当前 P4 没有可用的 type：使能状态未知，报错不下发。〔PM 答复〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        await _push_entity_update(hass, device, "P4", io_data)
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(HomeAssistantError, match="no reported type"):
            await hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 1500},
                blocking=True,
            )

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c10_non_integer_threshold_raises(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C10 非整数门限 1500.5：报错不下发。〔基线〕值为整数 + I6。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        await _push_entity_update(hass, device, "P4", {"type": 0x81, "val": 3000})
        mock_client.async_send_single_command.reset_mock()

        with pytest.raises(HomeAssistantError, match="not an integer"):
            await hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 1500.5},
                blocking=True,
            )

        mock_client.async_send_single_command.assert_not_called()

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c11_clamp_to_max(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """C11 夹取：set 4000 → 下发 3500。〔配置〕上限 PM 裁定。

        HA 的 set_value 服务会先拒绝超出 min/max 的值，因此直接调用实体的
        async_set_native_value 验证实体自身的夹取。
        """
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)
        await _push_entity_update(hass, device, "P4", {"type": 0x81, "val": 3000})
        mock_client.async_send_single_command.reset_mock()

        await entity.async_set_native_value(4000)

        _assert_single_command(mock_client, device, "P4", TYPE_ENABLE_AND_SET, 3500)

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c12_missing_io_keeps_value(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """C12 缺 IO：hub 整表替换，该设备 data 去掉 P4 → 写一次状态、值为 unknown、
        实体保持可用。〔裁定〕D7b / PM 裁定 Problem 10 (A)，取代原 I7「值不变、不写状态」。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)

        def _drop_p4(devices: list[dict[str, Any]]) -> None:
            del _find_device(devices, devtype)["data"]["P4"]

        with patch.object(
            entity, "async_write_ha_state", wraps=entity.async_write_ha_state
        ) as write_spy:
            await _global_refresh_with_replaced_table(
                hass, setup_integration_outlets_2_1, mock_outlet_devices_2_1, _drop_p4
            )

        write_spy.assert_called_once()
        assert hass.states.get(entity_id).state == "unknown"
        assert entity.available is True
        assert entity.native_value is None

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_c13_missing_device_does_not_write(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """C13 缺设备：hub 整表替换，去掉该设备 → 写一次状态、状态为 unavailable、
        实体不可用。〔裁定〕D7b / PM 裁定 Problem 10 (A)，取代原「不写状态」。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        entity = _entity_object(hass, NUMBER_DOMAIN, entity_id)

        def _drop_device(devices: list[dict[str, Any]]) -> None:
            devices[:] = [
                candidate
                for candidate in devices
                if not (
                    candidate["agt"] == device["agt"]
                    and candidate["me"] == device["me"]
                )
            ]

        with patch.object(
            entity, "async_write_ha_state", wraps=entity.async_write_ha_state
        ) as write_spy:
            await _global_refresh_with_replaced_table(
                hass,
                setup_integration_outlets_2_1,
                mock_outlet_devices_2_1,
                _drop_device,
            )

        write_spy.assert_called_once()
        assert hass.states.get(entity_id).state == "unavailable"
        assert entity.available is False


# ============================================================================
# === 6.4 P4 门限使能（switch） ===
# ============================================================================


class TestMeterPowerThresholdEnableSwitch:
    """2.1.2 P4 门限使能：按 type 奇偶读使能状态（PM 答复），使能 0x81、不使能 0x80。"""

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_d1_initial_state_off(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """D1 初始装载：工厂 type 0x80 → off。〔推论〕奇偶语义（PM 答复）。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")

        assert hass.states.get(entity_id).state == STATE_OFF

    @pytest.mark.parametrize(
        ("report_type", "expected_state"),
        [
            (0x81, STATE_ON),
            (0x80, STATE_OFF),
            (207, STATE_ON),
            (206, STATE_OFF),
        ],
        ids=["D2-0x81-on", "D2-0x80-off", "D2-207-on", "D2-206-off"],
    )
    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_d2_entity_update_parity(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
        report_type: int,
        expected_state: str,
    ):
        """D2 逐实体信号：type 0x81/0x80/207/206 → on/off/on/off。〔推论〕奇偶语义（PM 答复）。

        先推送与期望相反的基线下发值，确保每条用例都观察到一次状态变化。
        """
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")

        opposite_io = (
            {"type": TYPE_OFF, "val": 0}
            if expected_state == STATE_ON
            else {"type": TYPE_ON, "val": 1}
        )
        opposite_state = STATE_OFF if expected_state == STATE_ON else STATE_ON
        await _push_entity_update(hass, device, "P4", opposite_io)
        assert hass.states.get(entity_id).state == opposite_state

        await _push_entity_update(
            hass, device, "P4", {"type": report_type, "val": 3000}
        )
        assert hass.states.get(entity_id).state == expected_state

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_d3_enable_command(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """D3 使能下发：type=0x81,val=1。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, "P4", 0x81, 1)

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_d4_disable_command(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        mock_client: AsyncMock,
        devtype: str,
    ):
        """D4 不使能下发：type=0x80,val=0。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")
        mock_client.async_send_single_command.reset_mock()

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

        _assert_single_command(mock_client, device, "P4", 0x80, 0)

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_d5_is_config_switch_not_outlet(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """D5 P4 是用电保护的使能，不是第二路插座：设备类 switch、配置类实体。

        〔基线〕p8 P4 为功率门限，0x81、0x80 是使能与不使能；按插座类别批量关闭时不能
        关掉用电保护。唯一标识不变。
        """
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")

        assert hass.states.get(entity_id).attributes.get("device_class") == "switch"
        entry = er.async_get(hass).async_get(entity_id)
        assert entry is not None
        assert entry.entity_category is EntityCategory.CONFIG

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_d6_single_signal_updates_all_p4_entities(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """D6 同信号联动：一次逐实体信号 {type: 0x81, val: 2000} 同时更新
        switch.P4 on、number.P4 2000、sensor.P4 2000。

        〔推论〕三者 unique_id 字符串相同，订阅同一信号。
        """
        device = _find_device(mock_outlet_devices_2_1, devtype)
        switch_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")
        number_id = _entity_id(hass, NUMBER_DOMAIN, device, "P4")
        sensor_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")

        await _push_entity_update(hass, device, "P4", {"type": 0x81, "val": 2000})

        assert hass.states.get(switch_id).state == STATE_ON
        assert _float_state(hass, number_id) == 2000
        assert _float_state(hass, sensor_id) == 2000


# ============================================================================
# === 6.5 P4 只读（sensor） ===
# ============================================================================


class TestMeterPowerThresholdSensor:
    """2.1.2 P4 功率门限只读显示：值为整数，单位 w。"""

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_e1_initial_value_and_attributes(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """E1 初始装载：3000；单位 W〔基线〕；无 device_class、state_class〔配置〕I2。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")

        state = hass.states.get(entity_id)
        assert float(state.state) == 3000
        assert state.attributes.get("unit_of_measurement") == "W"
        assert "device_class" not in state.attributes
        assert "state_class" not in state.attributes

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_e2_entity_update(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """E2 逐实体信号 {type: 0x81, val: 2000} → 2000。〔基线〕"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_id = _entity_id(hass, SENSOR_DOMAIN, device, "P4")

        await _push_entity_update(hass, device, "P4", {"type": 0x81, "val": 2000})

        assert _float_state(hass, entity_id) == 2000


# ============================================================================
# === 6.6 设备归属 ===
# ============================================================================


class TestMeterOutletDeviceGrouping:
    """同一台计量插座的全部实体属同一设备。"""

    @pytest.mark.parametrize("devtype", METER_DEVTYPES)
    async def test_f1_all_entities_share_one_device(
        self,
        hass: HomeAssistant,
        setup_integration_outlets_2_1: ConfigEntry,
        mock_outlet_devices_2_1: list,
        devtype: str,
    ):
        """F1 switch.P1、switch.P4、sensor.P2/P3/P4、number.P4 同属设备
        (lifesmart, agt, me)。〔推论〕I4。"""
        device = _find_device(mock_outlet_devices_2_1, devtype)
        entity_registry = er.async_get(hass)
        device_registry = dr.async_get(hass)

        device_ids = set()
        for domain, sub_key in [
            (SWITCH_DOMAIN, "P1"),
            (SWITCH_DOMAIN, "P4"),
            (SENSOR_DOMAIN, "P2"),
            (SENSOR_DOMAIN, "P3"),
            (SENSOR_DOMAIN, "P4"),
            (NUMBER_DOMAIN, "P4"),
        ]:
            entry = entity_registry.async_get(_entity_id(hass, domain, device, sub_key))
            assert entry is not None
            assert entry.device_id is not None, f"{domain}.{sub_key} 应关联设备"
            device_ids.add(entry.device_id)

        assert len(device_ids) == 1, f"{devtype} 的实体应属同一设备：{device_ids}"
        device_entry = device_registry.async_get(device_ids.pop())
        assert device_entry is not None
        assert (DOMAIN, device["agt"], device["me"]) in device_entry.identifiers
