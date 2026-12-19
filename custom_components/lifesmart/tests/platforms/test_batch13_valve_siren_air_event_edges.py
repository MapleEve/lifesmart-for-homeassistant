"""Batch13 edge coverage for siren/air_quality/event platforms."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.lifesmart.core.const import (
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_NAME_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
    LIFESMART_SIGNAL_UPDATE_ENTITY,
)
from ..utils.helpers import attach_hub, create_mock_hub, set_hub_devices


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


class TestBatch13SirenEdges:
    @pytest.mark.asyncio
    async def test_警报器自动关闭错误处理和刷新可用性(self, hass):
        from homeassistant.components.siren import SirenEntityFeature

        from custom_components.lifesmart.siren import (
            LifeSmartSiren,
            build_siren_description,
        )

        client = SimpleNamespace(
            async_send_single_command=AsyncMock(return_value=0),
            async_send_command=AsyncMock(
                side_effect=AssertionError("legacy siren send used")
            ),
        )
        io_config = {
            "processor_type": "type_bit_0_switch",
            "commands": {
                "set_value": {"type": 902},
                "on": {"type": 903, "val": 1},
                "off": {"type": 904, "val": 0},
            },
        }
        device = _device(data={"P1": {"type": 0, "name": "P1"}})
        entry = attach_hub(hass, create_mock_hub([device], client), entry_id="entry13")
        siren = _ready(
            LifeSmartSiren(
                entry, device, "BATCH13_DEV", build_siren_description("P1", io_config)
            ),
            hass,
            "siren.batch13",
        )
        assert siren.name == "P1"
        assert (
            siren.supported_features
            == SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF
        )
        assert siren.is_on is False
        assert siren.device_info["model"] == "BATCH13_DEV"

        # 额外的 duration、volume_level 参数被忽略，只下发 on/off 命令。
        await siren.async_turn_on(duration=5, volume_level=3)
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", 903, 1
        )
        assert siren.is_on is True
        await siren.async_turn_off()
        client.async_send_single_command.assert_awaited_with(
            "hub1", "dev1", "P1", 904, 0
        )
        assert siren.is_on is False
        client.async_send_command.assert_not_awaited()

        # 推送载荷缺 type 时按 type=0 解析为关，并写状态。
        siren.async_write_ha_state.reset_mock()
        siren._handle_push("P1", {})
        assert siren.is_on is False
        siren.async_write_ha_state.assert_called_once()

        set_hub_devices(entry, [])
        siren._handle_refresh()
        assert siren.available is False

        set_hub_devices(entry, [_device(data={"P1": {"type": 1, "val": 2}})])
        siren._handle_refresh()
        assert siren.available is True
        assert siren.is_on is True

        # 设备在、IO 缺失：状态未知，实体保持可用。
        set_hub_devices(entry, [_device(data={})])
        siren._handle_refresh()
        assert siren.available is True
        assert siren.is_on is None

        siren._handle_push("P1", {"type": 1})
        client.async_send_single_command.side_effect = RuntimeError("on boom")
        with pytest.raises(RuntimeError, match="on boom"):
            await siren.async_turn_off()
        assert siren.is_on is True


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
        hub = create_mock_hub(
            [
                _device(me="excluded", data={"P1": {"val": 1}}),
                _device(me="h", data={"P1": {"val": 1}}) | {HUB_ID_KEY: "excluded_hub"},
                {
                    HUB_ID_KEY: "hub1",
                    DEVICE_ID_KEY: "missing_type",
                    DEVICE_DATA_KEY: {},
                },
                _device(me="no_sub", data={}),
            ],
            MagicMock(),
        )
        hub.get_exclude_config.return_value = ({"excluded"}, {"excluded_hub"})
        attach_hub(hass, hub, mock_config_entry)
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

        entry = attach_hub(
            hass,
            create_mock_hub([_device(devtype="SL_AIR", data={})], MagicMock()),
            entry_id=entity._entry_id,
        )
        entity._attr_available = True
        await entity._handle_global_refresh()
        assert entity.available is False

        set_hub_devices(entry, [_device(devtype="SL_AIR", data={"P1": {"val": 10}})])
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
        hub = create_mock_hub(
            [
                _device(me="no_event", data={"P1": {"val": 1}}),
                _device(me="yes_event", data={"P1": {"val": 1}}),
            ],
            MagicMock(),
        )
        attach_hub(hass, hub, mock_config_entry)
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
