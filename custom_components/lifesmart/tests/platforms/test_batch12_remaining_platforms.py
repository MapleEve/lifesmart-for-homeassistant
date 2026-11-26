"""Batch12 remaining platform modules coverage.

These tests exercise setup, command dispatch, entity state parsing, update handlers,
and event determination without a live Home Assistant instance or LifeSmart network.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_VAL,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.command_dispatch import (
    get_io_command,
    get_io_command_with_value,
)


def _device(devtype="BATCH12_DEV", me="dev1", data=None, name="Batch12 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


def _ready(entity, hass=None, entity_id="test.batch12"):
    if hass is not None:
        entity.hass = hass
    entity.entity_id = entity_id
    entity.async_write_ha_state = MagicMock()
    return entity


def _patch_io_command_resolver(monkeypatch, commands: dict):
    """PURE UNIT/SYNTHETIC command resolver patch，不作为 release-positive 元数据。"""
    resolver = SimpleNamespace(
        get_io_config=MagicMock(
            side_effect=lambda device, platform, io_key: {"commands": commands}
        )
    )
    monkeypatch.setattr(
        "custom_components.lifesmart.core.command_dispatch.get_device_resolver",
        lambda: resolver,
    )
    return resolver


def _expected_io_command_args(device, platform, io_key, command_name, *, value=None):
    """Return async_send_single_command args resolved from Gen2 command metadata."""
    if value is None:
        expected = get_io_command(device, platform, io_key, command_name)
    else:
        expected = get_io_command_with_value(
            device,
            platform,
            io_key,
            command_name,
            value,
        )
    return (
        device[HUB_ID_KEY],
        device[DEVICE_ID_KEY],
        expected.idx,
        expected.command_type,
        expected.val,
    )


class TestBatch12ValveRuntime:
    @pytest.mark.asyncio
    async def test_valve_setup_does_not_create_without_strict_valve_block(
        self, hass, mock_config_entry
    ):
        from custom_components.lifesmart.valve import async_setup_entry

        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=(set(), set())),
            get_devices=MagicMock(
                return_value=[
                    _device(
                        devtype="SL_CP_AIR",
                        data={"P1": {"val": 1}, "P2": {"type": CMD_TYPE_ON}},
                    )
                ]
            ),
            get_client=MagicMock(
                return_value=SimpleNamespace(async_send_single_command=AsyncMock())
            ),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_valve_setup_commands_updates_refresh_and_position_processing(
        self, monkeypatch, hass, mock_config_entry
    ):
        import custom_components.lifesmart.valve as valve_module
        import custom_components.lifesmart.core.entity as entity_module
        from custom_components.lifesmart.valve import LifeSmartValve, async_setup_entry

        monkeypatch.setattr(
            LifeSmartValve,
            "_get_io_config",
            lambda self, metric: (
                {
                    "metric": "position",
                    "processor_type": "direct_value",
                }
                if metric == "position"
                else None
            ),
        )
        monkeypatch.setattr(
            valve_module, "get_valve_subdevices", lambda device: ["P1", "P2"]
        )
        _patch_io_command_resolver(
            monkeypatch,
            {
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
                "set_value": {"type": CMD_TYPE_SET_VAL},
            },
        )
        client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
        valve_device = _device(
            data={"P1": {"type": CMD_TYPE_OFF, "val": 10, "name": "Valve"}}
        )
        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=({"excluded"}, {"excluded_hub"})),
            get_devices=MagicMock(
                return_value=[
                    valve_device,
                    _device(me="excluded", data={"P1": {"val": 1}}),
                    _device(me="excluded_hub", data={"P1": {"val": 1}})
                    | {HUB_ID_KEY: "excluded_hub"},
                    {
                        HUB_ID_KEY: "hub1",
                        DEVICE_ID_KEY: "missing_type",
                        DEVICE_DATA_KEY: {},
                    },
                    _device(me="no_data", data={}),
                ]
            ),
            get_client=MagicMock(return_value=client),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        valve = _ready(add_entities.call_args[0][0][0], hass, "valve.batch12")
        assert valve.name == "Batch12 Device Valve"
        assert valve.is_closed is True
        assert valve.current_valve_position == 10
        assert valve.extra_state_attributes["valve_state"] == "closed"
        assert valve.extra_state_attributes["position_percentage"] == 10

        await valve.async_open_valve()
        client.async_send_single_command.assert_awaited_with(
            *_expected_io_command_args(valve_device, "valve", "P1", "on")
        )
        assert valve.is_closed is False
        assert valve.current_valve_position == 100

        await valve.async_close_valve()
        client.async_send_single_command.assert_awaited_with(
            *_expected_io_command_args(valve_device, "valve", "P1", "off")
        )
        assert valve.is_closed is True
        assert valve.current_valve_position == 0

        await valve.async_set_valve_position(150)
        client.async_send_single_command.assert_awaited_with(
            *_expected_io_command_args(
                valve_device, "valve", "P1", "set_value", value=100
            )
        )
        assert valve.is_closed is False
        assert valve.current_valve_position == 100

        valve.async_write_ha_state.reset_mock()
        await valve._handle_update({"msg": {"P1": {"type": CMD_TYPE_ON, "val": 37}}})
        assert valve.is_closed is False
        assert valve.current_valve_position == 37
        valve.async_write_ha_state.assert_called_once()

        valve.async_write_ha_state.reset_mock()
        await valve._handle_update({"P1": {"val": "bad"}})
        valve.async_write_ha_state.assert_not_called()

        hass.data[DOMAIN][valve._entry_id] = {
            "devices": [_device(data={"P1": {"type": CMD_TYPE_OFF, "val": 0}})]
        }
        await valve._handle_global_refresh()
        assert valve.available is True
        assert valve.is_closed is True
        assert valve.current_valve_position == 0

        valve._attr_available = True
        hass.data[DOMAIN][valve._entry_id] = {"devices": []}
        await valve._handle_global_refresh()
        assert valve.available is False

        # Configured position path uses the platform processor boundary.
        monkeypatch.setattr(
            LifeSmartValve,
            "_get_io_config",
            lambda self, metric: {"processor_type": "direct_value"},
        )
        monkeypatch.setattr(valve_module, "process_io_data", lambda cfg, data: 123)
        processed = LifeSmartValve(
            _device(data={"P9": {"type": CMD_TYPE_ON, "val": 77}}),
            client,
            "entry",
            "P9",
            {"type": CMD_TYPE_ON, "val": 77},
        )
        assert processed.current_valve_position == 100

        monkeypatch.setattr(LifeSmartValve, "_get_io_config", lambda self, metric: None)
        missing_metadata = LifeSmartValve(
            _device(data={"P8": {"type": CMD_TYPE_ON, "val": 77}}),
            client,
            "entry",
            "P8",
            {"type": CMD_TYPE_ON, "val": 77},
        )
        assert missing_metadata.current_valve_position is None

        client.async_send_single_command.side_effect = RuntimeError("boom")
        with pytest.raises(RuntimeError, match="boom"):
            await processed.async_open_valve()

        monkeypatch.setattr(
            entity_module.LifeSmartEntity, "async_added_to_hass", AsyncMock()
        )
        monkeypatch.setattr(
            valve_module, "async_dispatcher_connect", lambda *args: "remove"
        )
        processed.hass = hass
        processed.async_on_remove = MagicMock()
        await processed.async_added_to_hass()
        assert processed.async_on_remove.call_count == 2


class TestBatch12SirenRuntime:
    @pytest.mark.asyncio
    async def test_siren_setup_does_not_create_without_strict_siren_block(
        self, hass, mock_config_entry
    ):
        """SL_DF_SR.P1 creates siren; a non-siren device without block does not."""
        from custom_components.lifesmart.siren import async_setup_entry

        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=(set(), set())),
            get_devices=MagicMock(
                return_value=[
                    _device(
                        devtype="SL_DF_SR",
                        data={"P1": {"type": CMD_TYPE_ON}, "SR": {"type": CMD_TYPE_ON}},
                    ),
                    _device(
                        devtype="SL_CP_AIR",
                        me="not_siren",
                        data={"P1": {"val": 1}, "P2": {"type": CMD_TYPE_ON}},
                    ),
                ]
            ),
            get_client=MagicMock(
                return_value=SimpleNamespace(async_send_single_command=AsyncMock())
            ),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        entities = add_entities.call_args[0][0]
        assert len(entities) == 1
        assert entities[0]._devtype == "SL_DF_SR"
        assert entities[0]._sub_key == "P1"

    @pytest.mark.asyncio
    async def test_siren_setup_commands_updates_auto_off_and_refresh(
        self, monkeypatch, hass, mock_config_entry
    ):
        import custom_components.lifesmart.siren as siren_module
        import custom_components.lifesmart.core.entity as entity_module
        from custom_components.lifesmart.siren import async_setup_entry

        monkeypatch.setattr(
            siren_module, "get_siren_subdevices", lambda device: ["P1", "P2"]
        )
        _patch_io_command_resolver(
            monkeypatch,
            {
                "set_value": {"type": CMD_TYPE_SET_VAL},
                "on": {"type": CMD_TYPE_ON, "val": 1},
                "off": {"type": CMD_TYPE_OFF, "val": 0},
            },
        )
        client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=0),
            async_send_command=AsyncMock(
                side_effect=AssertionError("legacy siren send used")
            ),
        )
        siren_device = _device(
            data={"P1": {"type": CMD_TYPE_ON, "val": 2, "name": "Alarm"}}
        )
        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=(set(), {"excluded_hub"})),
            get_devices=MagicMock(
                return_value=[
                    siren_device,
                    _device(me="excluded_hub", data={"P1": {"val": 1}})
                    | {HUB_ID_KEY: "excluded_hub"},
                    _device(me="no_type", data={"P1": {"val": 1}})
                    | {DEVICE_TYPE_KEY: None},
                    _device(me="no_data", data={}),
                ]
            ),
            get_client=MagicMock(return_value=client),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        siren = _ready(add_entities.call_args[0][0][0], hass, "siren.batch12")
        assert siren.name == "Batch12 Device Alarm"
        assert siren.is_on is True
        assert siren.volume_level == 2

        await siren.async_turn_on(duration=0, volume_level=4)
        expected_volume_args = _expected_io_command_args(
            siren_device, "siren", "P1", "set_value", value=4
        )
        expected_on_args = _expected_io_command_args(siren_device, "siren", "P1", "on")
        assert (
            client.async_send_single_command.await_args_list[-2].args
            == expected_volume_args
        )
        assert (
            client.async_send_single_command.await_args_list[-1].args
            == expected_on_args
        )
        assert siren.volume_level == 4
        assert siren.is_on is True

        await siren.async_set_volume_level(99)
        assert siren.volume_level == len(siren_module.SIREN_VOLUME_LEVELS)
        await siren.async_turn_off()
        client.async_send_single_command.assert_awaited_with(
            *_expected_io_command_args(siren_device, "siren", "P1", "off")
        )
        client.async_send_command.assert_not_awaited()
        assert siren.is_on is False

        monkeypatch.setattr("asyncio.sleep", AsyncMock())
        siren._attr_is_on = True
        await siren._auto_turn_off(1)
        assert siren.is_on is False

        siren.async_write_ha_state.reset_mock()
        await siren._handle_update({"msg": {"P1": {"type": CMD_TYPE_ON, "val": 1}}})
        assert siren.is_on is True
        assert siren.volume_level == 1
        siren.async_write_ha_state.assert_called_once()

        hass.data[DOMAIN][siren._entry_id] = {
            "devices": [_device(data={"P1": {"type": CMD_TYPE_OFF, "val": 3}})]
        }
        await siren._handle_global_refresh()
        assert siren.is_on is False
        assert siren.volume_level == 3

        siren._attr_available = True
        hass.data[DOMAIN][siren._entry_id] = {"devices": [_device(data={})]}
        await siren._handle_global_refresh()
        assert siren.available is False

        client.async_send_single_command.side_effect = RuntimeError("boom")
        with pytest.raises(RuntimeError, match="boom"):
            await siren.async_turn_off()
        with pytest.raises(RuntimeError, match="boom"):
            await siren.async_set_volume_level(2)

        monkeypatch.setattr(
            entity_module.LifeSmartEntity, "async_added_to_hass", AsyncMock()
        )
        monkeypatch.setattr(
            siren_module, "async_dispatcher_connect", lambda *args: "remove"
        )
        siren.async_on_remove = MagicMock()
        await siren.async_added_to_hass()
        assert siren.async_on_remove.call_count == 2


class TestBatch12AirQualityRuntime:
    @pytest.mark.asyncio
    async def test_air_quality_setup_values_updates_and_refresh(
        self, monkeypatch, hass, mock_config_entry
    ):
        import custom_components.lifesmart.air_quality as aq_module
        import custom_components.lifesmart.core.entity as entity_module
        from custom_components.lifesmart.air_quality import (
            LifeSmartAirQuality,
            async_setup_entry,
        )

        configs = {
            metric: {"metric": metric, "processor_type": "direct_value"}
            for metric in ("aqi", "pm25", "pm10", "co2", "voc")
        }
        monkeypatch.setattr(
            LifeSmartAirQuality,
            "_get_io_config",
            lambda self, metric: configs.get(metric),
        )
        monkeypatch.setattr(
            aq_module,
            "process_io_data",
            lambda cfg, data: data.get(cfg["metric"], data.get("val")),
        )
        monkeypatch.setattr(
            aq_module, "get_air_quality_subdevices", lambda device: ["P1", "P2"]
        )
        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=(set(), set())),
            get_devices=MagicMock(
                return_value=[
                    _device(
                        devtype="SL_AIR",
                        data={
                            "P1": {
                                "name": "AQI",
                                "val": 80,
                                "pm25": 12,
                                "pm10": 20,
                                "co2": 500,
                                "voc": 0.2,
                            }
                        },
                    ),
                    _device(me="no_data", data={}),
                ]
            ),
            get_client=MagicMock(return_value=MagicMock()),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        air = _ready(add_entities.call_args[0][0][0], hass, "air_quality.batch12")
        assert air.name == "Batch12 Device AQI"
        assert air._attr_air_quality_index == 80
        assert air._attr_particulate_matter_2_5 == 12
        assert air._attr_particulate_matter_10 == 20
        assert air._attr_carbon_dioxide == 500
        assert air._attr_volatile_organic_compounds == 0.2
        assert air._attr_air_quality == "good"

        air.async_write_ha_state.reset_mock()
        await air._handle_update({"P1": {"val": 175, "pm25": 30, "pm10": 40}})
        assert air._attr_air_quality_index == 175
        assert air._attr_air_quality == "poor"
        air.async_write_ha_state.assert_called_once()

        hass.data[DOMAIN][air._entry_id] = {
            "devices": [_device(devtype="SL_AIR", data={"P1": {"val": 250}})]
        }
        await air._handle_global_refresh()
        assert air._attr_air_quality_index == 250
        assert air._attr_air_quality == "very_poor"

        air._attr_available = True
        hass.data[DOMAIN][air._entry_id] = {"devices": []}
        await air._handle_global_refresh()
        assert air.available is False

        monkeypatch.setattr(
            LifeSmartAirQuality, "_get_io_config", lambda self, metric: None
        )
        fallback = _ready(
            LifeSmartAirQuality(
                _device(devtype="SL_AIR", data={"P9": {"val": 45, "pm25": 1}}),
                MagicMock(),
                "entry",
                "P9",
                {"val": 45, "pm25": 1},
            )
        )
        assert fallback._attr_air_quality_index is None
        assert fallback._attr_particulate_matter_2_5 is None
        assert fallback._attr_air_quality is None

        monkeypatch.setattr(
            entity_module.LifeSmartEntity, "async_added_to_hass", AsyncMock()
        )
        monkeypatch.setattr(
            aq_module, "async_dispatcher_connect", lambda *args: "remove"
        )
        fallback.hass = hass
        fallback.async_on_remove = MagicMock()
        await fallback.async_added_to_hass()
        assert fallback.async_on_remove.call_count == 2


class TestBatch12EventRuntime:
    @pytest.mark.asyncio
    async def test_event_setup_filters_enabled_event_configs(
        self, monkeypatch, hass, mock_config_entry
    ):
        import custom_components.lifesmart.event as event_module
        from custom_components.lifesmart.event import async_setup_entry

        created = []

        class FakeEvent:
            def __init__(self, device, event_key, event_cfg, hub):
                created.append((device, event_key, event_cfg, hub))

        monkeypatch.setattr(event_module, "LifeSmartEvent", FakeEvent)
        event_platform_config = {
            "P1": {"enabled": True, "name": "Button"},
            "P2": {"enabled": False, "name": "Disabled"},
            "P3": {"enabled": False, "name": "Disabled Alt"},
        }
        monkeypatch.setattr(
            event_module,
            "get_device_platform_mapping",
            lambda device: (
                {"event": event_platform_config} if device.get(DEVICE_TYPE_KEY) else {}
            ),
        )
        resolver = SimpleNamespace(
            get_platform_config=MagicMock(return_value=event_platform_config)
        )
        # PURE UNIT/SYNTHETIC resolver 元数据仅用于 event setup 分支隔离；
        # release-positive 必须走真实 DEVICE_SPECS_DATA/production resolver。
        monkeypatch.setattr(event_module, "get_device_resolver", lambda: resolver)
        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=({"excluded"}, set())),
            get_client=MagicMock(return_value=MagicMock()),
            get_devices=MagicMock(
                return_value=[
                    _device(devtype="SL_SW_B", data={"P1": {"val": 1}}),
                    _device(me="excluded", data={"P1": {"val": 1}}),
                    {
                        HUB_ID_KEY: "hub1",
                        DEVICE_ID_KEY: "missing_type",
                        DEVICE_DATA_KEY: {},
                    },
                ]
            ),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()

        await async_setup_entry(hass, mock_config_entry, add_entities)

        add_entities.assert_called_once()
        assert len(add_entities.call_args[0][0]) == 1
        assert created[0][1] == "P1"

    def test_event_properties_trigger_determine_and_coordinator_update(
        self, monkeypatch
    ):
        import custom_components.lifesmart.event as event_module
        from custom_components.lifesmart.event import LifeSmartEvent

        initialized = LifeSmartEvent(
            _device(devtype="SL_SW_B", data={"P1": {"val": 1}}),
            "P1",
            {"event_types": ["button_press"], "device_class": "button"},
            MagicMock(),
        )
        assert initialized._attr_device_class == event_module.EventDeviceClass.BUTTON
        assert initialized._raw_device is initialized._device
        assert initialized._sub_key == "P1"

        event = object.__new__(LifeSmartEvent)
        event._device = _device(devtype="SL_DOOR", data={"P1": {"val": 1}})
        event._sub_key = "P1"
        event._event_config = {
            "name": "Door Event",
            "event_types": [
                "door_opened",
                "door_closed",
                "button_press",
                "data_updated",
            ],
        }
        event._attr_event_types = event._event_config["event_types"]
        event._last_event_data = None
        event._trigger_event_with_data = MagicMock()
        event.async_write_ha_state = MagicMock()

        assert event.unique_id == "sl_door_hub1_dev1_p1"
        assert event.name == "Batch12 Device Door Event"
        assert event.available is True
        assert event.device_info["model"] == "SL_DOOR"

        event._trigger_event("door_opened", {"value": 1})
        event._trigger_event_with_data.assert_called_once_with(
            "door_opened", {"value": 1}
        )
        event._trigger_event("unsupported", {"value": 2})
        event._trigger_event_with_data.assert_called_once()

        assert event._determine_event(
            {"event_type": "door_opened", "event_data": {"x": 1}}
        ) == (
            "door_opened",
            {"x": 1, "device_type": "SL_DOOR", "sub_key": "P1"},
        )
        assert event._determine_event(True)[0] == "button_press"
        assert event._determine_event(False)[0] is None
        assert event._determine_event(1)[0] == "door_opened"
        assert event._determine_event(2)[0] == "door_closed"
        event._device[DEVICE_TYPE_KEY] = "SL_PIR"
        assert event._determine_event(1)[0] == "motion_detected"
        event._device[DEVICE_TYPE_KEY] = "SL_SENSOR"
        assert event._determine_event(1)[0] == "sensor_triggered"
        assert event._determine_event(0)[0] is None
        assert event._determine_event("raw")[0] == "data_updated"

        processed = iter([True, True])
        process_calls = []

        def fake_process_io_data(cfg, raw_data):
            process_calls.append((cfg, raw_data))
            return next(processed)

        monkeypatch.setattr(event_module, "process_io_data", fake_process_io_data)
        event._device[DEVICE_TYPE_KEY] = "SL_SW_B"
        event._device[DEVICE_DATA_KEY] = {"P1": {"val": 1}}
        event._handle_coordinator_update()
        assert event._last_event_data is True
        assert process_calls[0] == (event._event_config, {"val": 1})
        event.async_write_ha_state.assert_called_once()

        # Unchanged processed data should still write HA state but not retrigger.
        event._trigger_event_with_data.reset_mock()
        event._handle_coordinator_update()
        event._trigger_event_with_data.assert_not_called()

        event._device[DEVICE_DATA_KEY] = {}
        event._handle_coordinator_update()
