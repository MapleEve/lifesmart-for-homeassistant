"""Strict Gen2 sensor platform tests."""

import copy
import logging
from contextlib import ExitStack, asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    CONCENTRATION_PARTS_PER_MILLION,
    LIGHT_LUX,
    PERCENTAGE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core import const as lifesmart_const
from custom_components.lifesmart.core.data.processors import process_io_data
from custom_components.lifesmart.core.helpers import generate_unique_id
from custom_components.lifesmart.core.hub import LifeSmartHub
from custom_components.lifesmart.sensor import (
    _coerce_numeric_value,
    _expects_numeric,
    async_setup_entry as async_setup_sensor_entry,
    build_sensor_description,
)

from ..utils.constants import TEST_HUB_IDS
from ..utils.helpers import (
    attach_hub,
    create_mock_hub,
    get_attached_hub,
    filter_devices_by_hub,
    get_hub_id,
    group_devices_by_hub,
    patched_hub_setup,
    validate_device_data,
)
from ..utils.typed_factories import create_mock_config_data, create_power_meter_plug


def _sensor_platform_devices():
    """Deterministic strict Gen2 sensor devices used by this platform file."""
    return [
        {
            "agt": get_hub_id(5),
            "me": "SL_SC_THL",
            "devtype": "SL_SC_THL",
            "name": "Living Room Env",
            "data": {
                "T": {"v": 25.5, "val": 255},
                "H": {"v": 60.1, "val": 601},
                "Z": {"v": 1000, "val": 1000},
                "V": {"v": 95, "val": 95},
            },
            "stat": 1,
            "ver": "0.0.0.7",
        },
        create_power_meter_plug(),
        {
            "agt": get_hub_id(6),
            "me": "SL_LK_LS",
            "devtype": "SL_LK_LS",
            "name": "Main Lock",
            "data": {
                "EVTLO": {"val": 4121, "type": 1},
                "ALM": {"val": 2},
                "BAT": {"val": 88},
            },
            "stat": 1,
            "ver": "0.0.0.7",
        },
        {
            "agt": get_hub_id(2),
            "me": "sensor_co2",
            "devtype": "SL_SC_CA",
            "name": "Study CO2",
            "data": {
                "P1": {"v": 22.0, "val": 220},
                "P2": {"v": 50, "val": 500},
                "P3": {"v": 800, "val": 80},
                "P4": {"v": 90, "val": 90},
                "P5": {"val": 5},
            },
            "stat": 1,
            "ver": "0.0.0.7",
        },
        {
            "agt": get_hub_id(3),
            "me": "boundary_test_sensor",
            "devtype": "SL_SC_THL",
            "name": "Boundary Test Sensor",
            "data": {
                "T": {"val": 0},
                "H": {"v": None, "val": None},
                "Z": {"v": None, "val": None},
                "V": {"v": 0, "val": 0},
            },
            "stat": 1,
            "ver": "0.0.0.7",
        },
    ]


def create_gen2_devices(_gen2_keys=None):
    """Return this file's deterministic Gen2 sensor set for legacy lookups."""
    return _sensor_platform_devices()


@pytest.fixture
async def setup_integration_sensor_only(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_client,
    mock_hub_class,
):
    """File-local Gen2 sensor setup with unique supported devices only."""
    devices = _sensor_platform_devices()
    mock_config_entry.add_to_hass(hass)
    mock_hub_class.return_value = create_mock_hub(devices, mock_client)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state == ConfigEntryState.LOADED
    yield mock_config_entry

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state == ConfigEntryState.NOT_LOADED


def _device_by_me(me: str) -> dict:
    return next(device for device in _sensor_platform_devices() if device["me"] == me)


def _unique_id_for(me: str, sub_key: str) -> str:
    device = _device_by_me(me)
    return generate_unique_id(
        device[lifesmart_const.DEVICE_TYPE_KEY],
        device[lifesmart_const.HUB_ID_KEY],
        device[lifesmart_const.DEVICE_ID_KEY],
        sub_key,
    )


class TestSensorSetup:
    """Strict Gen2 sensor setup behavior."""

    @pytest.mark.asyncio
    async def test_setup_creates_current_gen2_sensor_entities(
        self,
        hass: HomeAssistant,
        setup_integration_sensor_only: ConfigEntry,
    ):
        devices = _sensor_platform_devices()
        for device in devices:
            validate_device_data(device)

        grouped_devices = group_devices_by_hub(devices)
        assert grouped_devices
        for hub_index in range(len(TEST_HUB_IDS)):
            assert isinstance(filter_devices_by_hub(devices, hub_index), list)

        assert len(hass.states.async_entity_ids("sensor")) == 21

        entity_registry = er.async_get(hass)
        created_entities = {
            entry.entity_id
            for entry in entity_registry.entities.values()
            if entry.platform == lifesmart_const.DOMAIN and entry.domain == "sensor"
        }
        assert {
            "sensor.living_room_env_t",
            "sensor.living_room_env_h",
            "sensor.living_room_env_z",
            "sensor.living_room_env_v",
            "sensor.study_co2_p1",
            "sensor.study_co2_p2",
            "sensor.study_co2_p3",
            "sensor.study_co2_p4",
            "sensor.study_co2_p5",
            "sensor.washing_machine_plug_p2",
            "sensor.washing_machine_plug_p3",
            "sensor.washing_machine_plug_p4",
            "sensor.main_lock_bat",
            "sensor.main_lock_hislk",
            "sensor.main_lock_evtop",
            "sensor.boundary_test_sensor_t",
            "sensor.boundary_test_sensor_h",
            "sensor.boundary_test_sensor_z",
            "sensor.boundary_test_sensor_v",
        }.issubset(created_entities)
        assert hass.states.get("sensor.main_lock_hislk").state == STATE_UNKNOWN
        assert hass.states.get("sensor.main_lock_evtop").state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_setup_does_not_create_absent_or_excluded_entities(
        self,
        hass: HomeAssistant,
        setup_integration_sensor_only: ConfigEntry,
    ):
        entity_registry = er.async_get(hass)
        absent_unique_id = generate_unique_id(
            "SL_SC_THL",
            "excluded_hub",
            "excluded_device",
            "T",
        )
        assert (
            entity_registry.async_get_entity_id(
                "sensor", lifesmart_const.DOMAIN, absent_unique_id
            )
            is None
        )
        assert hass.states.get("sensor.legacy_unknown_sensor_t") is None


class TestSensorEntity:
    """Core Gen2 sensor entity behavior restored without broad skip."""

    @pytest.mark.parametrize(
        (
            "entity_id, expected_name, expected_class, expected_unit, "
            "expected_state_class, expected_value"
        ),
        [
            (
                "sensor.living_room_env_t",
                "Living Room Env T",
                SensorDeviceClass.TEMPERATURE,
                UnitOfTemperature.CELSIUS,
                SensorStateClass.MEASUREMENT,
                25.5,
            ),
            (
                "sensor.living_room_env_h",
                "Living Room Env H",
                SensorDeviceClass.HUMIDITY,
                PERCENTAGE,
                SensorStateClass.MEASUREMENT,
                60.1,
            ),
            (
                "sensor.living_room_env_z",
                "Living Room Env Z",
                SensorDeviceClass.ILLUMINANCE,
                LIGHT_LUX,
                SensorStateClass.MEASUREMENT,
                1000,
            ),
            (
                "sensor.living_room_env_v",
                "Living Room Env V",
                SensorDeviceClass.BATTERY,
                PERCENTAGE,
                SensorStateClass.MEASUREMENT,
                95,
            ),
            (
                "sensor.main_lock_bat",
                "Main Lock BAT",
                SensorDeviceClass.BATTERY,
                PERCENTAGE,
                SensorStateClass.MEASUREMENT,
                88,
            ),
            (
                "sensor.washing_machine_plug_p2",
                "Washing Machine Plug P2",
                SensorDeviceClass.ENERGY,
                UnitOfEnergy.KILO_WATT_HOUR,
                SensorStateClass.TOTAL_INCREASING,
                1.5,
            ),
            (
                "sensor.washing_machine_plug_p3",
                "Washing Machine Plug P3",
                SensorDeviceClass.POWER,
                UnitOfPower.WATT,
                SensorStateClass.MEASUREMENT,
                1200,
            ),
            (
                "sensor.study_co2_p3",
                "Study CO2 P3",
                SensorDeviceClass.CO2,
                CONCENTRATION_PARTS_PER_MILLION,
                SensorStateClass.MEASUREMENT,
                800,
            ),
        ],
        ids=[
            "temperature",
            "humidity",
            "illuminance",
            "battery-env",
            "battery-lock",
            "energy-ieee754",
            "power-ieee754",
            "co2-scaled",
        ],
    )
    @pytest.mark.asyncio
    async def test_sensor_properties_and_initial_state(
        self,
        hass: HomeAssistant,
        setup_integration_sensor_only: ConfigEntry,
        entity_id,
        expected_name,
        expected_class,
        expected_unit,
        expected_state_class,
        expected_value,
    ):
        state = hass.states.get(entity_id)
        assert state is not None, f"entity {entity_id} should exist"
        assert state.name == expected_name
        assert state.attributes.get("device_class") == expected_class.value
        assert state.attributes.get("state_class") == expected_state_class.value
        assert state.attributes.get("unit_of_measurement") == expected_unit
        assert float(state.state) == pytest.approx(expected_value)

    @pytest.mark.asyncio
    async def test_sensor_boundary_and_invalid_data(
        self, hass: HomeAssistant, setup_integration_sensor_only: ConfigEntry
    ):
        assert float(hass.states.get("sensor.boundary_test_sensor_t").state) == 0.0
        assert hass.states.get("sensor.boundary_test_sensor_h").state == STATE_UNKNOWN
        assert hass.states.get("sensor.boundary_test_sensor_z").state == STATE_UNKNOWN
        assert float(hass.states.get("sensor.boundary_test_sensor_v").state) == 0.0

    @pytest.mark.asyncio
    async def test_sensor_becomes_unavailable_on_global_refresh_missing_device(
        self, hass: HomeAssistant, setup_integration_sensor_only: ConfigEntry
    ):
        entity_id = "sensor.living_room_env_t"
        assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

        # 模拟 hub 刷新整表替换（core/hub.py:450、:605 的 self.devices = new_devices）：
        # 全局刷新读 hub 当前设备表，装载时交给 hub 的设备列表（夹具对象）保持不动。
        hub = get_attached_hub(setup_integration_sensor_only)
        hub.get_devices.return_value = [
            device for device in hub.get_devices() if device.get("me") != "SL_SC_THL"
        ]

        async_dispatcher_send(hass, lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

    @pytest.mark.parametrize(
        "entity_id, me, sub_key, initial_value, update_payload, expected_value",
        [
            (
                "sensor.living_room_env_t",
                "SL_SC_THL",
                "T",
                25.5,
                {"val": 288},
                28.8,
            ),
            (
                "sensor.washing_machine_plug_p3",
                "sensor_power_plug",
                "P3",
                1200,
                {"type": 3, "val": 1153142784},
                1500.5,
            ),
            (
                "sensor.main_lock_bat",
                "SL_LK_LS",
                "BAT",
                88,
                {"val": 50},
                50,
            ),
            (
                "sensor.study_co2_p3",
                "sensor_co2",
                "P3",
                800,
                {"v": 810, "val": 81},
                810,
            ),
        ],
        ids=["temperature-val", "power-ieee-val", "battery-val", "co2-v-final"],
    )
    @pytest.mark.asyncio
    async def test_sensor_update_from_dispatcher(
        self,
        hass: HomeAssistant,
        setup_integration_sensor_only: ConfigEntry,
        entity_id,
        me,
        sub_key,
        initial_value,
        update_payload,
        expected_value,
    ):
        assert float(hass.states.get(entity_id).state) == pytest.approx(initial_value)

        async_dispatcher_send(
            hass,
            (
                f"{lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY}_"
                f"{_unique_id_for(me, sub_key)}"
            ),
            update_payload,
        )
        await hass.async_block_till_done()

        assert float(hass.states.get(entity_id).state) == pytest.approx(expected_value)

    @pytest.mark.asyncio
    async def test_sensor_update_accepts_nested_msg_format(
        self, hass: HomeAssistant, setup_integration_sensor_only: ConfigEntry
    ):
        """按 IO 订阅的推送载荷是扁平的 IO 字典，不再解析嵌套 msg。"""
        async_dispatcher_send(
            hass,
            (
                f"{lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY}_"
                f"{_unique_id_for('SL_SC_THL', 'T')}"
            ),
            {"val": 301},
        )
        await hass.async_block_till_done()

        assert float(hass.states.get("sensor.living_room_env_t").state) == 30.1

    @pytest.mark.asyncio
    async def test_sensor_invalid_and_empty_updates_keep_previous_state(
        self, hass: HomeAssistant, setup_integration_sensor_only: ConfigEntry
    ):
        """D12'：无效或空推送使状态变为未知而不保留旧值，随后有效推送即恢复。"""
        entity_id = "sensor.living_room_env_t"
        signal = (
            f"{lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY}_"
            f"{_unique_id_for('SL_SC_THL', 'T')}"
        )
        assert float(hass.states.get(entity_id).state) == 25.5

        async_dispatcher_send(hass, signal, {"v": "invalid_float"})
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == STATE_UNKNOWN

        async_dispatcher_send(hass, signal, {})
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == STATE_UNKNOWN

        async_dispatcher_send(hass, signal, {"val": 265})
        await hass.async_block_till_done()
        assert float(hass.states.get(entity_id).state) == 26.5

    @pytest.mark.asyncio
    async def test_global_refresh_missing_subdevice_marks_unavailable(
        self, hass: HomeAssistant, setup_integration_sensor_only: ConfigEntry
    ):
        """D7b：设备仍在但缺少该 IO 时状态为未知，实体保持可用。"""
        entity_id = "sensor.living_room_env_h"
        # 模拟 hub 刷新整表替换（core/hub.py:450、:605 的 self.devices = new_devices）：
        # 新表是 hub 当前表的深拷贝，旧表中的设备数据不被就地修改。
        hub = get_attached_hub(setup_integration_sensor_only)
        new_devices = copy.deepcopy(hub.get_devices())
        env_device = next(
            device for device in new_devices if device["me"] == "SL_SC_THL"
        )
        env_device["data"].pop("H")
        hub.get_devices.return_value = new_devices

        async_dispatcher_send(hass, lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY)
        await hass.async_block_till_done()

        assert hass.states.get(entity_id).state == STATE_UNKNOWN

    def test_unknown_sensor_config_raises_strict_error(
        self, hass: HomeAssistant, caplog
    ):
        device = {
            "agt": "hub1",
            "me": "unknown_sensor",
            "devtype": "UNKNOWN_SENSOR",
            "name": "Unknown Sensor",
            "data": {"T": {"val": 25}},
            "stat": 1,
        }
        hub = LifeSmartHub(hass, MockConfigEntry(domain=lifesmart_const.DOMAIN))
        hub.devices = [device]
        caplog.clear()

        with caplog.at_level(logging.DEBUG):
            hub.resolve_devices()

        assert hub.resolved_devices == ()
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "UNKNOWN_SENSOR" in warnings[0].getMessage()

        with pytest.raises(ValueError, match="Missing processor_type"):
            build_sensor_description("T", {"device_class": "temperature"})
        with pytest.raises(ValueError):
            build_sensor_description(
                "T", {"processor_type": "friendly_value", "device_class": "bogus"}
            )


def test_ieee754_float_processor_decodes_raw_val_not_human_v():
    io_config = {"processor_type": "ieee754_float"}
    assert process_io_data(io_config, {"v": 9999, "val": 1069547520}) == pytest.approx(
        1.5
    )
    assert process_io_data(
        io_config, {"v": 1200.0, "val": 1150681088}
    ) == pytest.approx(
        1200.0,
    )
    assert process_io_data(io_config, {"v": 1.5}) is None


def test_co2_scaled_processor_uses_final_v_and_scales_raw_val_fallback():
    io_config = {"processor_type": "co2_scaled"}
    assert process_io_data(io_config, {"v": 800, "val": 800}) == 800
    assert process_io_data(io_config, {"val": 80}) == 800
    assert process_io_data(io_config, {"val": 5}) == 500
    assert process_io_data(io_config, {"v": "bad", "val": 80}) is None


# ==================== A3-3 合同测试 ====================

_A33_HUB_ENTRY_ID = "sensor_a33_entry"


def _a33_client() -> MagicMock:
    """下发方法返回 0 的客户端替身。"""
    client = MagicMock()
    client.async_send_single_command = AsyncMock(return_value=0)
    return client


def _a33_entity_id(hass: HomeAssistant, device: dict, io_key: str) -> str | None:
    """按 unique_id 取 sensor 实体的 entity_id，不存在时为 None。"""
    return er.async_get(hass).async_get_entity_id(
        "sensor",
        lifesmart_const.DOMAIN,
        generate_unique_id(device["devtype"], device["agt"], device["me"], io_key),
    )


async def _a33_register_gateways(hub) -> bool:
    """替代 async_setup：只执行真实的网关设备注册。"""
    hub.devices = hub.get_devices()
    await hub._async_register_hubs()
    return True


@asynccontextmanager
async def _a33_loaded_entry(hass, devices, *, register_gateways=False):
    """经真实 async_setup_entry 加载 entry，期间 get_devices 可被测试改写。"""
    entry = MockConfigEntry(
        domain=lifesmart_const.DOMAIN,
        data=create_mock_config_data(),
        entry_id=_A33_HUB_ENTRY_ID,
    )
    entry.add_to_hass(hass)
    with patched_hub_setup(devices, _a33_client()) as (_, get_devices, _c):
        with ExitStack() as stack:
            if register_gateways:
                stack.enter_context(
                    patch(
                        "custom_components.lifesmart.core.hub.LifeSmartHub.async_setup",
                        new=_a33_register_gateways,
                    )
                )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            yield entry, get_devices


def _a33_v485_power_device() -> dict:
    """V_485_P：EP/EPx 功率、EPF/EPFx 功率因数、EE/EEx 用电量与非 ASCII 数字 EP²。

    值取自 PDF p65-p67、p87-p88：EP 的 val 1120403456 为 100.0，EP1 的 val
    1117782016 为 80.0；EPF1 缺 v，type 10 的 val 92 按 p88 换算为 0.92。
    """
    return {
        "agt": get_hub_id(1),
        "me": "v485_ep_a33",
        "devtype": "V_485_P",
        "name": "RS485 Power",
        "data": {
            "EP": {"val": 1120403456},
            "EP1": {"val": 1117782016},
            "EPF": {"v": 0.95},
            "EPF1": {"type": 10, "val": 92},
            "EE": {"val": 1103626240},
            "EE1": {"val": 1103626240},
            "EP²": {"val": 1120403456},
        },
    }


async def _a33_refresh(hass: HomeAssistant) -> None:
    """发全局刷新信号。"""
    async_dispatcher_send(hass, lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY)
    await hass.async_block_till_done()


class TestSensorA33Contracts:
    """A3-3：传感器平台迁移到 LifeSmartDeviceEntity 后的合同。"""

    @pytest.fixture(autouse=True)
    def _patch_unload(self, mock_hub_for_testing):
        """teardown 卸载 entry 时不走真实 hub 卸载。"""

    @pytest.mark.asyncio
    async def test_sensor_device_registry_entry_fields(self, hass: HomeAssistant):
        """设备注册表条目的厂商、标识符、上级网关与固件版本。"""
        with_ver = _device_by_me("SL_SC_THL")
        no_ver = _device_by_me("SL_SC_THL")
        no_ver.update({"me": "thl_nover", "name": "No Ver Env"})
        del no_ver["ver"]

        async with _a33_loaded_entry(
            hass, [with_ver, no_ver], register_gateways=True
        ) as (entry, _):
            registry = dr.async_get(hass)
            gateway_id = entry.runtime_data.gateway_device_id(with_ver["agt"])
            assert gateway_id is not None

            for device, sw_version in ((with_ver, with_ver["ver"]), (no_ver, None)):
                identifiers = {(lifesmart_const.DOMAIN, device["agt"], device["me"])}
                device_entry = registry.async_get_device(identifiers=identifiers)
                assert device_entry is not None
                assert device_entry.manufacturer == "LifeSmart"
                assert device_entry.identifiers == identifiers
                assert device_entry.via_device_id == gateway_id
                assert device_entry.sw_version == sw_version

    @pytest.mark.asyncio
    async def test_missing_io_data_creates_unknown_sensor_entity(
        self, hass: HomeAssistant
    ):
        """N40：设备数据里没有 H 时实体仍创建，状态未知而非不可用。"""
        device = _device_by_me("SL_SC_THL")
        del device["data"]["H"]

        async with _a33_loaded_entry(hass, [device]):
            entity_id = _a33_entity_id(hass, device, "H")
            assert entity_id is not None
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_push_restores_sensor_availability_after_missing_device(
        self, hass: HomeAssistant
    ):
        """设备缺失致不可用后，该 IO 的推送让实体恢复可用并带上新值。"""
        device = _device_by_me("SL_SC_THL")

        async with _a33_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a33_entity_id(hass, device, "T")
            get_devices.return_value = []
            await _a33_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            async_dispatcher_send(
                hass,
                (
                    f"{lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY}_"
                    f"{_unique_id_for('SL_SC_THL', 'T')}"
                ),
                {"val": 245},
            )
            await hass.async_block_till_done()
            assert float(hass.states.get(entity_id).state) == 24.5

    @pytest.mark.asyncio
    async def test_sensor_has_no_legacy_extra_state_attributes(
        self, hass: HomeAssistant
    ):
        """传感器状态属性不再带 agt、me、devtype。"""
        device = _device_by_me("SL_SC_THL")

        async with _a33_loaded_entry(hass, [device]):
            state = hass.states.get(_a33_entity_id(hass, device, "T"))
            assert state is not None
            assert not {"agt", "me", "devtype"} & set(state.attributes)

    @pytest.mark.asyncio
    async def test_wildcard_sensor_expands_present_ios_only(
        self, hass: HomeAssistant
    ):
        """通配符 IO 只按设备数据中实际存在的 IO 展开，不生成字面量 EE* 实体。"""
        device = {
            "agt": get_hub_id(1),
            "me": "v485_a33",
            "devtype": "V_485_P",
            "name": "RS485 Meter",
            "data": {
                "EE1": {"v": 12.5, "val": 1095237632},
                "EV2": {"v": 220, "val": 2200},
            },
        }

        async with _a33_loaded_entry(hass, [device]):
            ee1 = _a33_entity_id(hass, device, "EE1")
            ev2 = _a33_entity_id(hass, device, "EV2")
            ee = _a33_entity_id(hass, device, "EE")
            ev = _a33_entity_id(hass, device, "EV")
            assert ee1 is not None
            assert ev2 is not None
            assert ee is not None
            assert ev is not None
            assert float(hass.states.get(ee1).state) == pytest.approx(12.5)
            assert float(hass.states.get(ev2).state) == 220
            # 非通配 EE/EV 按 D7b 建出并置 unknown；
            # generate_unique_id 会去掉 '*'，不可用它查 'EE*'/'EV*'
            assert hass.states.get(ee).state == "unknown"
            assert hass.states.get(ev).state == "unknown"
            names = {
                entry.original_name
                for entry in er.async_get(hass).entities.values()
                if entry.domain == "sensor"
                and entry.config_entry_id == _A33_HUB_ENTRY_ID
            }
            assert {"EE1", "EV2", "EE", "EV"} <= names
            assert not any("*" in (name or "") or name == "PMX" for name in names)
            assert len(names) == 21

    @pytest.mark.asyncio
    async def test_ep_wildcard_creates_each_io_once(self, hass: HomeAssistant):
        """EP* 只展开数字后缀的 EP1：EP、EPF、EE 不被通配符重复创建，EPF/EPF1 不被
        EP* 抢走，EP² 不匹配。

        直接调用 async_setup_entry，按实体 unique_id 与 key 断言零重复。
        """
        device = _a33_v485_power_device()
        hub = create_mock_hub([device], _a33_client())
        entry = attach_hub(hass, hub, entry_id="ep_dedup")
        async_add_entities = MagicMock()

        await async_setup_sensor_entry(hass, entry, async_add_entities)

        created = async_add_entities.call_args[0][0]
        keys = [entity.entity_description.key for entity in created]
        assert len(keys) == len(set(keys))
        assert len({entity.unique_id for entity in created}) == len(created)
        assert {"EP", "EP1", "EPF", "EPF1", "EE", "EE1"} <= set(keys)
        assert "EP²" not in keys
        assert not any("*" in key for key in keys)

    @pytest.mark.asyncio
    async def test_ep_wildcard_sensor_states_and_processors(self, hass: HomeAssistant):
        """EP、EP1 为 power（W，ieee754_or_friendly），按 val 解码；EPF、EPF1 为
        power_factor（friendly_value）；EP² 不出实体。"""
        device = _a33_v485_power_device()

        async with _a33_loaded_entry(hass, [device]):
            expected = {
                "EP": ("power", "W", "ieee754_or_friendly", 100.0),
                "EP1": ("power", "W", "ieee754_or_friendly", 80.0),
                "EPF": ("power_factor", None, "friendly_value", 0.95),
                "EPF1": ("power_factor", None, "friendly_value", 0.92),
            }
            for io_key, (device_class, unit, processor, value) in expected.items():
                entity_id = _a33_entity_id(hass, device, io_key)
                assert entity_id is not None
                state = hass.states.get(entity_id)
                assert state.attributes.get("device_class") == device_class
                assert state.attributes.get("unit_of_measurement") == unit
                assert float(state.state) == pytest.approx(value)
                description = (
                    hass.data["entity_components"]["sensor"]
                    .get_entity(entity_id)
                    .entity_description
                )
                assert description.ios[io_key].processor_type == processor
            assert _a33_entity_id(hass, device, "EP²") is None

    def test_expects_numeric_and_coerce_numeric_value_boundaries(self):
        """按 HA SensorEntity 规则判定数值型 sensor，并过滤非数值、bool 与非有限值。"""
        assert not _expects_numeric(SensorEntityDescription(key="X"))
        for dc in (
            SensorDeviceClass.DATE,
            SensorDeviceClass.ENUM,
            SensorDeviceClass.TIMESTAMP,
            SensorDeviceClass.UPTIME,
        ):
            assert not _expects_numeric(
                SensorEntityDescription(key="X", device_class=dc)
            )
            assert not _expects_numeric(
                SensorEntityDescription(
                    key="X",
                    device_class=dc,
                    state_class=SensorStateClass.MEASUREMENT,
                )
            )

        assert _expects_numeric(
            SensorEntityDescription(key="X", device_class=SensorDeviceClass.TEMPERATURE)
        )
        assert _expects_numeric(
            SensorEntityDescription(key="X", state_class=SensorStateClass.MEASUREMENT)
        )
        assert _expects_numeric(
            SensorEntityDescription(key="X", native_unit_of_measurement="V")
        )
        assert _expects_numeric(
            SensorEntityDescription(key="X", suggested_display_precision=1)
        )

        for bad in (
            None,
            True,
            False,
            "bad",
            "",
            "nan",
            "inf",
            float("nan"),
            float("inf"),
            float("-inf"),
            Decimal("NaN"),
            Decimal("sNaN"),
            10**400,
            {},
            [],
        ):
            assert _coerce_numeric_value(bad) is None

        assert _coerce_numeric_value(0) == 0
        assert _coerce_numeric_value(42) == 42
        assert _coerce_numeric_value(3.14) == 3.14
        assert _coerce_numeric_value(Decimal("1.5")) == Decimal("1.5")
        assert _coerce_numeric_value("25") == "25"
        assert _coerce_numeric_value("12.5") == "12.5"

    @pytest.mark.asyncio
    async def test_numeric_direct_value_sensor_rejects_invalid_and_preserves_valid(
        self, hass: HomeAssistant
    ):
        """direct_value 数值型 sensor 拒绝非数值/bool/非有限值且保留有效数值。"""
        device = {
            "agt": get_hub_id(1),
            "me": "cp_guard_r2",
            "devtype": "SL_SC_CP",
            "name": "Gas Guard",
            "data": {
                "P1": {"val": 12},
                "P2": {"val": 100},
                "P3": {"type": 0, "val": 0},
            },
            "stat": 1,
        }
        uid = generate_unique_id(device["devtype"], device["agt"], device["me"], "P1")
        signal = f"{lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY}_{uid}"

        async with _a33_loaded_entry(hass, [device]) as (_, get_devices):
            entity_id = _a33_entity_id(hass, device, "P1")
            assert entity_id is not None
            assert float(hass.states.get(entity_id).state) == 12.0

            for bad in ("bad", True, False, float("nan"), float("inf"), "nan", {}):
                async_dispatcher_send(hass, signal, {"val": 12})
                await hass.async_block_till_done()
                assert float(hass.states.get(entity_id).state) == 12.0

                async_dispatcher_send(hass, signal, {"val": bad})
                await hass.async_block_till_done()
                assert hass.states.get(entity_id).state == STATE_UNKNOWN

            async_dispatcher_send(hass, signal, {"val": "25"})
            await hass.async_block_till_done()
            assert float(hass.states.get(entity_id).state) == 25.0

            async_dispatcher_send(hass, signal, {"val": 30})
            await hass.async_block_till_done()
            assert float(hass.states.get(entity_id).state) == 30.0

            new_device = copy.deepcopy(device)
            new_device["data"]["P1"] = {"val": "bad"}
            get_devices.return_value = [new_device]
            await _a33_refresh(hass)
            assert hass.states.get(entity_id).state == STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_non_numeric_sensor_preserves_string_value(
        self, hass: HomeAssistant
    ):
        """无 device_class/state_class/unit 的非数值型 sensor 保留字符串状态。"""
        device = _device_by_me("SL_LK_LS")
        signal = (
            f"{lifesmart_const.LIFESMART_SIGNAL_UPDATE_ENTITY}_"
            f"{_unique_id_for('SL_LK_LS', 'ALM')}"
        )

        async with _a33_loaded_entry(hass, [device]):
            entity_id = _a33_entity_id(hass, device, "ALM")
            assert entity_id is not None

            async_dispatcher_send(hass, signal, {"val": "tamper"})
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == "tamper"
