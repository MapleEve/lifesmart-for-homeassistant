"""
规格 PDF v2.32 没有 IO 表的型号（D1-9）。

依据：
- SL_DF_KP：DEFED Keypad 键盘 PDF 第 5 页 2.1.1 的 IO 表；
- V_SI：DEFED 本地 Web 接口 PDF 第 15 页 2.5.1 的 IO 表（P 属性不做）；
- V_IND_S：没有规格依据，依据是 main 的行为（L 口与 P 口开关，命令 0x81/1、0x80/0，
  点动 0x89、val 为时长除以 100 毫秒）；issue #137 的设备清单里有这个型号，但没有
  IO 数据；
- LSSSMINIV1、SL_SC_B1、SL_P_B：规格 PDF 没有 IO 表，只核对已声明的口取 v，以及
  LSSSMINIV1 的 P2 移动检测按 motion_sensor 处理。
"""

import logging
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EntityCategory,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart_iot.core.const import DOMAIN
from custom_components.lifesmart_iot.core.helpers import generate_unique_id, push_signal

from ..utils.helpers import patched_hub_setup
from ..utils.typed_factories import create_mock_config_data

AGT = "AGT_D19"


def _device(devtype: str, data: dict) -> dict:
    return {
        "agt": AGT,
        "me": devtype.lower(),
        "devtype": devtype,
        "name": devtype,
        "data": data,
    }


def _unique_id(device: dict, io_key: str) -> str:
    return generate_unique_id(device["devtype"], device["agt"], device["me"], io_key)


def _entity_id(hass: HomeAssistant, platform: str, device: dict, io_key: str):
    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, _unique_id(device, io_key)
    )


def _state(hass: HomeAssistant, platform: str, device: dict, io_key: str) -> str:
    return hass.states.get(_entity_id(hass, platform, device, io_key)).state


@asynccontextmanager
async def _loaded(hass: HomeAssistant, devices: list[dict]):
    """经真实 async_setup_entry 装载，期间客户端补丁一直有效。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=0)
    entry = MockConfigEntry(domain=DOMAIN, data=create_mock_config_data())
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, client):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry.entry_id, client


async def _push(
    hass: HomeAssistant, entry_id: str, device: dict, io_key: str, io: dict
) -> None:
    async_dispatcher_send(hass, push_signal(entry_id, _unique_id(device, io_key)), io)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_hub_for_testing")
class TestDefedKeypad:
    """键盘 PDF 第 5 页：EVT、T、V、TR、V_DC。"""

    @staticmethod
    def _keypad() -> dict:
        return _device(
            "SL_DF_KP",
            {
                "EVT": {"type": 0, "val": 7},
                "T": {"type": 0, "val": 253},
                "V": {"type": 1, "val": 300, "v": 12},
                "TR": {"type": 0, "val": 0},
                "V_DC": {"type": 0, "val": 1},
                "KY": {"type": 1, "val": 1},
            },
        )

    async def test_states(self, hass: HomeAssistant):
        device = self._keypad()
        async with _loaded(hass, [device]):
            assert _state(hass, SENSOR_DOMAIN, device, "EVT") == "7"
            # val 是实际温度的 10 倍
            assert _state(hass, SENSOR_DOMAIN, device, "T") == "25.3"
            # 电量取 v；type%2==1 为低电
            assert float(_state(hass, SENSOR_DOMAIN, device, "V")) == 12
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V") == STATE_ON
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "TR") == STATE_OFF
            # PDF 没有 KY
            assert _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "KY") is None
            entry = er.async_get(hass).async_get(
                _entity_id(hass, SENSOR_DOMAIN, device, "V_DC")
            )
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION

    async def test_push_without_v_or_type(self, hass: HomeAssistant):
        device = self._keypad()
        async with _loaded(hass, [device]) as (entry_id, _):
            await _push(hass, entry_id, device, "V", {"type": 0, "val": 300})
            # val 是原始电压，没有 v 时电量未知
            assert _state(hass, SENSOR_DOMAIN, device, "V") == STATE_UNKNOWN
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V") == STATE_OFF

            await _push(hass, entry_id, device, "T", {"val": "abc"})
            assert _state(hass, SENSOR_DOMAIN, device, "T") == STATE_UNKNOWN
            await _push(hass, entry_id, device, "TR", {"type": "abc", "val": "x"})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "TR") == STATE_UNKNOWN


@pytest.mark.usefixtures("mock_hub_for_testing")
class TestGatewayStatusIndicator:
    """V_SI：DEFED 本地 Web PDF §2.5 第 15 页 10 个只读 IO，按需建诊断实体。"""

    _BINARY_SPECS = {
        "C": ("battery_charging", "gateway_charging"),
        "TR": ("tamper", "gateway_tamper"),
        "V_BAT": ("battery", "gateway_low_battery"),
        "V_POE": ("problem", "gateway_poe_power_loss"),
        "V_DC": ("problem", "gateway_dc_power_loss"),
        "S_CON": ("problem", "gateway_connection_fault"),
        "S_ETH0": ("problem", "gateway_ethernet_fault"),
        "S_WLAN0": ("problem", "gateway_wifi_fault"),
        "S_CEL0": ("problem", "gateway_cellular_fault"),
        "S_ETH1": ("problem", "gateway_secondary_ethernet_fault"),
    }

    @staticmethod
    def _v_si(data: dict, devtype: str = "V_SI") -> dict:
        return {
            "agt": AGT,
            "me": "0020",
            "devtype": devtype,
            "name": "Gateway Status",
            "data": data,
        }

    @staticmethod
    def _full_data() -> dict:
        return {
            "C": {"type": 1, "val": 0},
            "TR": {"type": 0, "val": 0},
            "V_BAT": {"type": 1, "val": 296, "v": 80},
            "V_POE": {"type": 1, "val": 0},
            "V_DC": {"type": 0, "val": 0},
            "S_CON": {"type": 0, "val": 0},
            "S_ETH0": {"type": 0, "val": 0},
            "S_WLAN0": {"type": 1, "val": 0},
            "S_CEL0": {"type": 0, "val": 0},
            "S_ETH1": {"type": 1, "val": 0},
        }

    async def test_full_ios_and_voltage_ignores_v(self, hass: HomeAssistant):
        device = self._v_si(self._full_data())
        expected_binary = {
            "C": STATE_ON,
            "TR": STATE_OFF,
            "V_BAT": STATE_ON,
            "V_POE": STATE_ON,
            "V_DC": STATE_OFF,
            "S_CON": STATE_OFF,
            "S_ETH0": STATE_OFF,
            "S_WLAN0": STATE_ON,
            "S_CEL0": STATE_OFF,
            "S_ETH1": STATE_ON,
        }
        registry = er.async_get(hass)
        async with _loaded(hass, [device]):
            for io_key, expected_state in expected_binary.items():
                eid = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key)
                assert eid is not None, io_key
                state = hass.states.get(eid)
                reg_entry = registry.async_get(eid)
                device_class, trans_key = self._BINARY_SPECS[io_key]
                assert state.state == expected_state, io_key
                assert state.attributes.get("device_class") == device_class
                assert reg_entry.entity_category is EntityCategory.DIAGNOSTIC
                assert reg_entry.translation_key == trans_key

            # V_BAT 传感器只取 val/100（单位 V），忽略 v 字段（如电量百分比 80）
            volt_eid = _entity_id(hass, SENSOR_DOMAIN, device, "V_BAT")
            assert volt_eid is not None
            volt_state = hass.states.get(volt_eid)
            volt_entry = registry.async_get(volt_eid)
            assert volt_state.state == "2.96"
            assert volt_state.attributes.get("unit_of_measurement") == "V"
            assert volt_state.attributes.get("device_class") == "voltage"
            assert volt_entry.entity_category is EntityCategory.DIAGNOSTIC
            assert volt_entry.translation_key == "gateway_battery_voltage"

    async def test_only_reported_ios_are_created(self, hass: HomeAssistant):
        device = self._v_si(
            {"V_DC": {"type": 0, "val": 0}, "S_ETH0": {"type": 1, "val": 0}}
        )
        async with _loaded(hass, [device]):
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_DC") == STATE_OFF
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "S_ETH0") == STATE_ON
            for io_key in self._BINARY_SPECS:
                if io_key in ("V_DC", "S_ETH0"):
                    continue
                assert _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key) is None
            assert _entity_id(hass, SENSOR_DOMAIN, device, "V_BAT") is None

    async def test_empty_data_resolves_without_warning_or_entities(
        self, hass: HomeAssistant, caplog: pytest.LogCaptureFixture
    ):
        device = self._v_si({})
        caplog.set_level(logging.WARNING)
        async with _loaded(hass, [device]):
            for io_key in self._BINARY_SPECS:
                assert _entity_id(hass, BINARY_SENSOR_DOMAIN, device, io_key) is None
            assert _entity_id(hass, SENSOR_DOMAIN, device, "V_BAT") is None
        skip_warnings = [
            r
            for r in caplog.records
            if r.name.startswith("custom_components.lifesmart_iot")
            and r.levelno >= logging.WARNING
            and "Skipping unresolvable" in r.getMessage()
        ]
        assert skip_warnings == []

    async def test_v_si_v1_resolves_as_v_si(self, hass: HomeAssistant):
        device = self._v_si(
            {"V_BAT": {"type": 0, "val": 412}, "V_POE": {"type": 1, "val": 0}},
            devtype="V_SI_V1",
        )
        async with _loaded(hass, [device]):
            assert _state(hass, SENSOR_DOMAIN, device, "V_BAT") == "4.12"
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_BAT") == STATE_OFF
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_POE") == STATE_ON

    async def test_push_updates_and_invalid_inputs(self, hass: HomeAssistant):
        device = self._v_si(
            {
                "C": {"type": 0, "val": 0},
                "V_BAT": {"type": 0, "val": 300},
                "V_POE": {"type": 0, "val": 0},
            }
        )
        async with _loaded(hass, [device]) as (entry_id, _):
            await _push(
                hass, entry_id, device, "V_BAT", {"type": "0x0B", "val": 315, "v": 90}
            )
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_BAT") == STATE_ON
            assert _state(hass, SENSOR_DOMAIN, device, "V_BAT") == "3.15"

            await _push(hass, entry_id, device, "V_BAT", {"type": 0x1E, "val": 315})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_BAT") == STATE_UNKNOWN
            assert _state(hass, SENSOR_DOMAIN, device, "V_BAT") == STATE_UNKNOWN

            await _push(hass, entry_id, device, "V_BAT", {"type": 0, "val": "bad"})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_BAT") == STATE_OFF
            assert _state(hass, SENSOR_DOMAIN, device, "V_BAT") == STATE_UNKNOWN

            await _push(hass, entry_id, device, "V_BAT", {"type": 0, "val": True})
            assert _state(hass, SENSOR_DOMAIN, device, "V_BAT") == STATE_UNKNOWN

            await _push(hass, entry_id, device, "C", {"val": 1})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "C") == STATE_UNKNOWN
            await _push(hass, entry_id, device, "C", {"type": "bad", "val": 1})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "C") == STATE_UNKNOWN

            await _push(hass, entry_id, device, "V_POE", {"type": 1, "val": 0})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_POE") == STATE_ON
            await _push(hass, entry_id, device, "V_POE", {"type": 0, "val": 0})
            assert _state(hass, BINARY_SENSOR_DOMAIN, device, "V_POE") == STATE_OFF


@pytest.mark.usefixtures("mock_hub_for_testing")
class TestIndustrialSwitches:
    """V_IND_S：按上报的 L 口与 P 口建开关。"""

    @staticmethod
    def _ind() -> dict:
        data = {f"P{i}": {"type": "0x80", "val": 0} for i in range(1, 9)}
        data["P2"] = {"type": "0x81", "val": 1}
        data.update({f"L{i}": {"type": "0x80", "val": 0} for i in range(1, 4)})
        data["L2"] = {"type": "0x81", "val": 1}
        return _device("V_IND_S", data)

    async def test_reported_ports_become_switches(self, hass: HomeAssistant):
        device = self._ind()
        async with _loaded(hass, [device]):
            for index in range(1, 9):
                expected = STATE_ON if index == 2 else STATE_OFF
                assert _state(hass, SWITCH_DOMAIN, device, f"P{index}") == expected
            assert _entity_id(hass, SWITCH_DOMAIN, device, "P9") is None
            assert _entity_id(hass, SENSOR_DOMAIN, device, "P1") is None
            for index in range(1, 4):
                expected = STATE_ON if index == 2 else STATE_OFF
                assert _state(hass, SWITCH_DOMAIN, device, f"L{index}") == expected
            assert _entity_id(hass, SWITCH_DOMAIN, device, "L4") is None

    async def test_unreported_ports_are_not_created(self, hass: HomeAssistant):
        device = _device("V_IND_S", {"L1": {"type": 0x80, "val": 0}})
        async with _loaded(hass, [device]):
            assert _state(hass, SWITCH_DOMAIN, device, "L1") == STATE_OFF
            for io_key in ("L2", "L3", "P1"):
                assert _entity_id(hass, SWITCH_DOMAIN, device, io_key) is None

    @pytest.mark.parametrize("io_key", ["L1", "P4"])
    @pytest.mark.parametrize(
        "service_data", [{"duration": 1000}, {}], ids=["1000ms", "default"]
    )
    async def test_press(
        self, hass: HomeAssistant, io_key: str, service_data: dict
    ):
        """点动没有规格依据，依据是 main 的行为；缺省时长为 1000 毫秒。"""
        device = self._ind()
        async with _loaded(hass, [device]) as (_, client):
            await hass.services.async_call(
                DOMAIN,
                "press_switch",
                {ATTR_ENTITY_ID: _entity_id(hass, SWITCH_DOMAIN, device, io_key)}
                | service_data,
                blocking=True,
            )
            client.async_send_single_command.assert_called_once_with(
                AGT, device["me"], io_key, 0x89, 10
            )

    async def test_commands_and_push(self, hass: HomeAssistant):
        device = self._ind()
        async with _loaded(hass, [device]) as (entry_id, client):
            entity_id = _entity_id(hass, SWITCH_DOMAIN, device, "P4")

            for service, command in (
                (SERVICE_TURN_ON, (0x81, 1)),
                (SERVICE_TURN_OFF, (0x80, 0)),
            ):
                await hass.services.async_call(
                    SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
                )
                client.async_send_single_command.assert_called_with(
                    AGT, device["me"], "P4", *command
                )

            await _push(hass, entry_id, device, "P4", {"type": "0x81", "val": "x"})
            assert hass.states.get(entity_id).state == STATE_ON
            await _push(hass, entry_id, device, "P4", {"val": 1})
            assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.usefixtures("mock_hub_for_testing")
async def test_devices_without_table_take_v(hass: HomeAssistant):
    """声明取 v 的口以 v 为准；电量没有 v 时未知。"""
    alarm = _device(
        "LSSSMINIV1",
        {"P3": {"type": 0, "val": 1, "v": 120}, "P4": {"type": 0, "val": 3000}},
    )
    env = _device(
        "SL_SC_B1",
        {"CO2": {"type": 0, "val": 1, "v": 800}, "V": {"val": 95, "v": 80}},
    )
    button = _device("SL_P_B", {"V": {"val": 3000, "v": 60}})
    async with _loaded(hass, [alarm, env, button]):
        assert float(_state(hass, SENSOR_DOMAIN, alarm, "P3")) == 120
        assert _state(hass, SENSOR_DOMAIN, alarm, "P4") == STATE_UNKNOWN
        assert float(_state(hass, SENSOR_DOMAIN, env, "CO2")) == 800
        assert float(_state(hass, SENSOR_DOMAIN, env, "V")) == 80
        assert float(_state(hass, SENSOR_DOMAIN, button, "V")) == 60


@pytest.mark.usefixtures("mock_hub_for_testing")
async def test_lsssminiv1_motion_binary_sensor_uses_motion_sensor(
    hass: HomeAssistant,
):
    """P2 移动检测：val 非 0 为 on；非数值与无效数据 type 为 unknown。"""
    device = _device("LSSSMINIV1", {"P2": {"type": 0, "val": 0}})
    async with _loaded(hass, [device]) as (entry_id, _):
        entity_id = _entity_id(hass, BINARY_SENSOR_DOMAIN, device, "P2")
        entity = hass.data["entity_components"][BINARY_SENSOR_DOMAIN].get_entity(
            entity_id
        )
        assert entity.entity_description.ios["P2"].processor_type == "motion_sensor"
        assert hass.states.get(entity_id).state == STATE_OFF

        for io_data, expected in (
            ({"type": 0, "val": 1}, STATE_ON),
            ({"type": 0, "val": "bad"}, STATE_UNKNOWN),
            ({"type": 0, "val": 0}, STATE_OFF),
            ({"type": 0x1E, "val": 1}, STATE_UNKNOWN),
        ):
            await _push(hass, entry_id, device, "P2", io_data)
            assert hass.states.get(entity_id).state == expected, io_data
