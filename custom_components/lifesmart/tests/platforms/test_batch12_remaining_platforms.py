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
            def __init__(self, device, event_key, event_cfg, hub, entry_id):
                created.append((device, event_key, event_cfg, hub, entry_id))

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
        assert created[0][4] == mock_config_entry.entry_id

    def test_event_properties_trigger_value_map_and_signal_paths(self, caplog):
        import custom_components.lifesmart.event as event_module
        from custom_components.lifesmart.core.resolver import get_device_resolver
        from custom_components.lifesmart.event import LifeSmartEvent

        from ..utils.typed_factories import create_gen2_devices

        device = create_gen2_devices(["SL_SC_BB"])[0]
        event_cfg = get_device_resolver().get_platform_config(device, "event")["B"]
        # 规格基线 2.2.4 SL_SC_BB B 按键状态：val 0 未按下按键，1 按下按键。
        assert event_cfg["event_value_map"] == {1: "button_press"}

        event = _ready(
            LifeSmartEvent(device, "B", event_cfg, MagicMock(), "entry1"),
            entity_id="event.button_switch_b",
        )
        assert event._attr_device_class == event_module.EventDeviceClass.BUTTON
        assert event._raw_device is event._device
        assert event._sub_key == "B"
        assert event._entry_id == "entry1"
        assert event.unique_id == "sl_sc_bb_a3eaaabgaewqrzmonjg1na_sl_sc_bb_b"
        assert event.name == "Button Switch B"
        assert event.available is True
        assert event.device_info["model"] == "SL_SC_BB"
        named = LifeSmartEvent(
            device, "B", {**event_cfg, "name": "Button"}, MagicMock(), "entry1"
        )
        assert named.name == "Button Switch Button"
        # 构造时设备数据里已有 B val=1，启动不补发按键事件。
        assert event.state is None

        # _trigger_event：支持的事件类型交给 EventEntity 记录，不支持的类型丢弃。
        event._trigger_event("button_press", {"value": 1})
        assert event.state is not None
        assert event.state_attributes == {"event_type": "button_press", "value": 1}
        event._trigger_event("unsupported", {"value": 2})
        assert event.state_attributes == {"event_type": "button_press", "value": 1}

        event._trigger_event = MagicMock(wraps=event._trigger_event)
        flat = {
            DEVICE_TYPE_KEY: "SL_SC_BB",
            HUB_ID_KEY: device[HUB_ID_KEY],
            DEVICE_ID_KEY: device[DEVICE_ID_KEY],
            "idx": "B",
            "type": 129,
        }

        # map 内的值触发对应事件，event_data 带 value/device_type/sub_key。
        event._handle_update({**flat, "val": 1})
        event._trigger_event.assert_called_once_with(
            "button_press", {"value": 1, "device_type": "SL_SC_BB", "sub_key": "B"}
        )
        assert event.state_attributes == {
            "event_type": "button_press",
            "value": 1,
            "device_type": "SL_SC_BB",
            "sub_key": "B",
        }
        event.async_write_ha_state.assert_called_once()

        # 0 未按下：不触发；1→0→1 触发两次；连发两次 1 也触发两次（不按值去重）。
        event._handle_update({**flat, "val": 0})
        assert event._trigger_event.call_count == 1
        event._handle_update({**flat, "val": 1})
        assert event._trigger_event.call_count == 2
        event._handle_update({**flat, "val": 1})
        assert event._trigger_event.call_count == 3
        assert event.async_write_ha_state.call_count == 3

        # map 以外的值、None、非整数都不触发。
        event._handle_update({**flat, "val": 2})
        event._handle_update(dict(flat))
        event._handle_update({**flat, "val": 1.5})
        event._handle_update({**flat, "val": "pressed"})
        event._handle_update({})
        event._handle_update({"msg": {"V": {"type": 129, "val": 1}}})
        assert event._trigger_event.call_count == 3
        assert event.async_write_ha_state.call_count == 3

        # msg 包装、sub_key 包装两种载荷同样解析。
        event._handle_update({"msg": {"B": {"type": 129, "val": 1}}})
        event._handle_update({"B": {"type": 129, "val": 1}})
        assert event._trigger_event.call_count == 5

        # 全局刷新只按 hub 当前设备表更新可用性，不触发事件；
        # 不读装载时存入的 devices 列表。
        stale_device = {**device, DEVICE_DATA_KEY: dict(device[DEVICE_DATA_KEY])}
        hub_devices = [{**device, DEVICE_DATA_KEY: dict(device[DEVICE_DATA_KEY])}]
        hub = SimpleNamespace(get_devices=MagicMock(side_effect=lambda: hub_devices))
        event.hass = SimpleNamespace(
            data={DOMAIN: {"entry1": {"hub": hub, "devices": [stale_device]}}}
        )
        event.async_write_ha_state.reset_mock()

        event._handle_global_refresh()
        assert event.available is True
        hub_devices[0][DEVICE_DATA_KEY] = {"V": {"val": 95}}
        event._handle_global_refresh()
        assert event.available is False
        hub_devices[0][DEVICE_DATA_KEY] = {"B": {"val": 1}, "V": {"val": 95}}
        event._handle_global_refresh()
        assert event.available is True
        hub_devices.clear()
        event._handle_global_refresh()
        assert event.available is False
        assert event.async_write_ha_state.call_count == 4
        assert event._trigger_event.call_count == 5

        # 缺 event_value_map 的配置：记录配置错误日志，推送不触发。
        no_map_cfg = {k: v for k, v in event_cfg.items() if k != "event_value_map"}
        with caplog.at_level("ERROR", logger=event_module.__name__):
            no_map = _ready(LifeSmartEvent(device, "B", no_map_cfg, MagicMock(), "e1"))
        assert "no event_value_map" in caplog.text
        no_map._trigger_event = MagicMock()
        no_map._handle_update({**flat, "val": 1})
        no_map._trigger_event.assert_not_called()
        no_map.async_write_ha_state.assert_not_called()
        assert no_map.state is None
