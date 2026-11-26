"""Batch13 edge coverage for valve/siren/air_quality/event platforms."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
)


def _device(devtype="BATCH13_DEV", me="dev1", data=None, name="Batch13 Device"):
    return {
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: me,
        DEVICE_TYPE_KEY: devtype,
        DEVICE_NAME_KEY: name,
        "ver": "1.0",
        DEVICE_DATA_KEY: data or {},
    }


def _ready(entity, hass=None, entity_id="test.batch13"):
    if hass is not None:
        entity.hass = hass
    entity.entity_id = entity_id
    entity.async_write_ha_state = MagicMock()
    return entity


class TestBatch13ValveEdges:
    @pytest.mark.asyncio
    async def test_阀门缺少元数据时错误处理和刷新可用性(self, monkeypatch, hass):
        import custom_components.lifesmart.valve as valve_module
        from custom_components.lifesmart.valve import LifeSmartValve

        monkeypatch.setattr(LifeSmartValve, "_get_io_config", lambda self, metric: None)
        client = SimpleNamespace(async_send_single_command=AsyncMock())
        valve = _ready(
            LifeSmartValve(
                _device(data={"P1": {"type": 1, "val": "bad", "name": "P1"}}),
                client,
                "entry13",
                "P1",
                {"type": 1, "val": "bad", "name": "P1"},
            ),
            hass,
            "valve.batch13",
        )
        assert valve.name == "Batch13 Device Valve P1"
        assert valve.current_valve_position is None

        no_state = object.__new__(LifeSmartValve)
        no_state._sub_data = {"val": object()}
        no_state._get_io_config = lambda metric: None
        assert no_state._extract_position() is None

        assert valve.device_info["model"] == "BATCH13_DEV"

        client.async_send_single_command.side_effect = RuntimeError("close boom")
        with pytest.raises(Exception, match="No valve IO config found"):
            await valve.async_close_valve()
        with pytest.raises(Exception, match="No valve IO config found"):
            await valve.async_set_valve_position(-50)

        valve.async_write_ha_state.reset_mock()
        await valve._handle_update({})
        await valve._handle_update({"other": {}})
        await valve._handle_update({"type": CMD_TYPE_OFF})
        assert valve.is_closed is True
        await valve._handle_update({"type": object()})
        valve.async_write_ha_state.assert_called_once()

        hass.data.setdefault(DOMAIN, {})[valve._entry_id] = {
            "devices": [_device(data={})]
        }
        valve._attr_available = True
        await valve._handle_global_refresh()
        assert valve.available is False

        hass.data[DOMAIN][valve._entry_id] = {
            "devices": [_device(data={"P1": {"type": 1, "val": 25}})]
        }
        valve._attr_available = False
        await valve._handle_global_refresh()
        assert valve.available is True
        assert valve.current_valve_position is None

        def boom_safe_get(*args, **kwargs):
            raise RuntimeError("refresh boom")

        monkeypatch.setattr(valve_module, "safe_get", boom_safe_get)
        await valve._handle_global_refresh()

    def test_valve_real_io_config_resolver_paths(self, monkeypatch):
        import custom_components.lifesmart.valve as valve_module
        from custom_components.lifesmart.valve import LifeSmartValve

        io_config = {
            "metric": "position",
            "processor_type": "scaled",
            "scale_factor": 0.5,
            "unit": "%",
        }
        resolver = SimpleNamespace(
            get_platform_config=MagicMock(
                return_value={"io_configs": {"P1": io_config, "P2": {"metric": "x"}}}
            )
        )
        monkeypatch.setattr(valve_module, "get_device_resolver", lambda: resolver)
        valve = object.__new__(LifeSmartValve)
        valve._raw_device = _device()
        cfg = valve._get_io_config("position")
        assert cfg == {
            "processor_type": "scaled",
            "metric": "position",
            "scale_factor": 0.5,
            "unit": "%",
        }
        resolver.get_platform_config.return_value = None
        assert valve._get_io_config("position") is None


class TestBatch13SirenEdges:
    @pytest.mark.asyncio
    async def test_警报器自动关闭错误处理和刷新可用性(self, monkeypatch, hass):
        import custom_components.lifesmart.siren as siren_module
        from custom_components.lifesmart.siren import LifeSmartSiren

        client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=0),
            async_send_command=AsyncMock(
                side_effect=AssertionError("legacy siren send used")
            ),
        )
        resolver = SimpleNamespace(
            get_io_config=MagicMock(
                side_effect=lambda device, platform, io_key: {
                    "commands": {
                        "set_value": {"type": 902},
                        "on": {"type": 903, "val": 1},
                        "off": {"type": 904, "val": 0},
                    }
                }
            )
        )
        monkeypatch.setattr(
            "custom_components.lifesmart.core.command_dispatch.get_device_resolver",
            lambda: resolver,
        )
        siren = _ready(
            LifeSmartSiren(
                _device(data={"P1": {"type": 0, "name": "P1"}}),
                client,
                "entry13",
                "P1",
                {"type": 0, "name": "P1"},
            ),
            hass,
            "siren.batch13",
        )
        assert siren.name == "Batch13 Device Siren P1"
        assert siren.volume_level is None
        assert siren.device_info["model"] == "BATCH13_DEV"

        created = []
        siren.hass = SimpleNamespace(
            async_create_task=lambda coro: created.append(coro)
        )
        await siren.async_turn_on(duration=5, volume_level=3)
        assert created
        created[0].close()

        with monkeypatch.context() as sleep_patch:
            sleep_patch.setattr(
                "asyncio.sleep", AsyncMock(side_effect=RuntimeError("sleep boom"))
            )
            await siren._auto_turn_off(1)
        siren.hass = hass

        siren.async_write_ha_state.reset_mock()
        await siren._handle_update({})
        await siren._handle_update({"unknown": {}})
        await siren._handle_update({"type": object()})
        siren.async_write_ha_state.assert_not_called()

        hass.data.setdefault(DOMAIN, {})[siren._entry_id] = {"devices": []}
        siren._attr_available = True
        await siren._handle_global_refresh()
        assert siren.available is False

        hass.data[DOMAIN][siren._entry_id] = {
            "devices": [_device(data={"P1": {"type": 1, "val": 2}})]
        }
        siren._attr_available = False
        await siren._handle_global_refresh()
        assert siren.available is True
        assert siren.is_on is True

        def boom_safe_get(*args, **kwargs):
            raise RuntimeError("refresh boom")

        monkeypatch.setattr(siren_module, "safe_get", boom_safe_get)
        await siren._handle_global_refresh()

        client.async_send_single_command.side_effect = RuntimeError("on boom")
        # Production siren control logs and re-raises command failures; this
        # edge assertion must expect the raise instead of treating it as a
        # swallowed write failure.
        with pytest.raises(RuntimeError, match="on boom"):
            await siren.async_turn_on(duration=0, volume_level=3)


class TestBatch13AirQualityEdges:
    @pytest.mark.asyncio
    async def test_air_quality_real_config_error_setup_skips_and_refresh_edges(
        self, monkeypatch, hass, mock_config_entry
    ):
        import custom_components.lifesmart.air_quality as aq_module
        from custom_components.lifesmart.air_quality import (
            LifeSmartAirQuality,
            async_setup_entry,
        )

        monkeypatch.setattr(
            aq_module, "get_air_quality_subdevices", lambda device: ["P1"]
        )
        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=({"excluded"}, {"excluded_hub"})),
            get_devices=MagicMock(
                return_value=[
                    _device(me="excluded", data={"P1": {"val": 1}}),
                    _device(me="h", data={"P1": {"val": 1}})
                    | {HUB_ID_KEY: "excluded_hub"},
                    {
                        HUB_ID_KEY: "hub1",
                        DEVICE_ID_KEY: "missing_type",
                        DEVICE_DATA_KEY: {},
                    },
                    _device(me="no_sub", data={}),
                ]
            ),
            get_client=MagicMock(return_value=MagicMock()),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()
        await async_setup_entry(hass, mock_config_entry, add_entities)
        add_entities.assert_not_called()

        resolver = SimpleNamespace(
            get_platform_config=MagicMock(
                return_value={
                    "P1": {
                        "description": "Air Quality",
                        "metric": "aqi",
                        "processor_type": "direct_value",
                        "scale_factor": 1,
                        "unit": None,
                    }
                }
            )
        )
        monkeypatch.setattr(aq_module, "get_device_resolver", lambda: resolver)
        air = object.__new__(LifeSmartAirQuality)
        air._raw_device = _device(devtype="SL_AIR")
        air._sub_key = "P1"
        assert air._get_io_config("aqi")["metric"] == "aqi"
        assert air._get_io_config("pm25") is None

        resolver.get_platform_config.return_value = None
        with pytest.raises(aq_module.HomeAssistantError):
            air._get_io_config("aqi")

        monkeypatch.setattr(
            LifeSmartAirQuality, "_get_io_config", lambda self, metric: None
        )
        entity = _ready(
            LifeSmartAirQuality(
                _device(devtype="SL_AIR", data={"P1": {"val": 125}}),
                MagicMock(),
                "entry13",
                "P1",
                {"val": 125},
            ),
            hass,
            "air_quality.batch13",
        )
        assert entity.device_info["model"] == "SL_AIR"
        assert entity._attr_air_quality is None
        assert entity._attr_air_quality_index is None

        entity.async_write_ha_state.reset_mock()
        await entity._handle_update({})
        await entity._handle_update({"msg": {"P1": {}}})
        await entity._handle_update({"raw": 1})
        entity.async_write_ha_state.assert_not_called()

        hass.data[DOMAIN][entity._entry_id] = {
            "devices": [_device(devtype="SL_AIR", data={})]
        }
        entity._attr_available = True
        await entity._handle_global_refresh()
        assert entity.available is False

        hass.data[DOMAIN][entity._entry_id] = {
            "devices": [_device(devtype="SL_AIR", data={"P1": {"val": 10}})]
        }
        entity._attr_available = False
        await entity._handle_global_refresh()
        assert entity.available is True

        def boom_safe_get(*args, **kwargs):
            raise RuntimeError("refresh boom")

        monkeypatch.setattr(aq_module, "safe_get", boom_safe_get)
        await entity._handle_global_refresh()


class TestBatch13EventEdges:
    @pytest.mark.asyncio
    async def test_event_setup_no_event_invalid_class_and_added_to_hass(
        self, monkeypatch, hass, mock_config_entry
    ):
        import custom_components.lifesmart.event as event_module
        import custom_components.lifesmart.core.entity as entity_module
        from custom_components.lifesmart.event import LifeSmartEvent, async_setup_entry

        monkeypatch.setattr(
            event_module,
            "get_device_platform_mapping",
            lambda device: (
                {} if device.get(DEVICE_ID_KEY) == "no_event" else {"event": ["P1"]}
            ),
        )
        monkeypatch.setattr(
            event_module,
            "get_device_resolver",
            lambda: SimpleNamespace(
                get_platform_config=lambda device, platform: {"P1": {"enabled": True}}
            ),
        )
        monkeypatch.setattr(
            event_module, "LifeSmartEvent", lambda *args: SimpleNamespace(args=args)
        )
        hub = SimpleNamespace(
            get_exclude_config=MagicMock(return_value=(set(), set())),
            get_client=MagicMock(return_value=MagicMock()),
            get_devices=MagicMock(
                return_value=[
                    _device(me="no_event", data={"P1": {"val": 1}}),
                    _device(me="yes_event", data={"P1": {"val": 1}}),
                ]
            ),
        )
        hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {"hub": hub}
        add_entities = MagicMock()
        await async_setup_entry(hass, mock_config_entry, add_entities)
        assert len(add_entities.call_args[0][0]) == 1

        monkeypatch.setattr(event_module, "LifeSmartEvent", LifeSmartEvent)

        class FakeEventDeviceClass:
            GENERIC = "generic"

            def __new__(cls, value):
                if value == "button":
                    return "button"
                raise ValueError(value)

        monkeypatch.setattr(event_module, "EventDeviceClass", FakeEventDeviceClass)
        invalid = LifeSmartEvent(
            _device(data={"P1": {"val": 1}}),
            "P1",
            {"device_class": "not_real"},
            MagicMock(),
            mock_config_entry.entry_id,
        )
        assert invalid._attr_device_class == "generic"
        assert invalid._raw_device is invalid._device
        assert invalid._sub_key == "P1"

        monkeypatch.setattr(
            entity_module.LifeSmartEntity, "async_added_to_hass", AsyncMock()
        )
        connected = []

        def fake_dispatcher_connect(hass_arg, signal, target):
            connected.append((hass_arg, signal, target))
            return "remove"

        monkeypatch.setattr(
            event_module, "async_dispatcher_connect", fake_dispatcher_connect
        )
        invalid.hass = hass
        invalid.async_on_remove = MagicMock()
        await invalid.async_added_to_hass()
        assert connected == [
            (
                hass,
                f"{LIFESMART_SIGNAL_UPDATE_ENTITY}_{invalid.unique_id}",
                invalid._handle_update,
            ),
            (hass, LIFESMART_SIGNAL_UPDATE_ENTITY, invalid._handle_global_refresh),
        ]
        assert invalid.async_on_remove.call_count == 2
