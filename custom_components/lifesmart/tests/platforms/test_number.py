"""LifeSmart number platform Gen2 source_mapping tests."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.number import NumberMode
from homeassistant.core import HomeAssistant

from custom_components.lifesmart.core.command_dispatch import (
    get_io_command_with_value,
)
from custom_components.lifesmart.core.const import DOMAIN
from custom_components.lifesmart.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart.number import (
    LifeSmartNumber,
    _get_number_mapping,
    async_setup_entry,
)
from custom_components.lifesmart.tests.utils.helpers import create_mock_hub


def _device_config(source_mapping):
    return SimpleNamespace(source_mapping=source_mapping)


def _resolution(source_mapping):
    return SimpleNamespace(
        success=True,
        device_config=_device_config(source_mapping),
        error_message=None,
    )


def _hass_with_hub_devices(devices):
    """hass stub whose hub returns the given current device table."""
    return SimpleNamespace(
        data={
            DOMAIN: {
                "entry": {"hub": SimpleNamespace(get_devices=lambda: list(devices))}
            }
        }
    )


def _number_device(data=None):
    return {
        "agt": "hub_number",
        "me": "noise_sensor",
        "devtype": "SL_SC_CN",
        "name": "Noise Sensor",
        "data": data or {},
        "stat": 1,
        "ver": "0.0.0.7",
    }


@pytest.mark.asyncio
async def test_number_setup_consumes_gen2_platform_io_configs(
    hass: HomeAssistant,
    mock_client,
    mock_config_entry,
):
    """Release-positive setup consumes production Gen2 platform/resolver metadata."""
    device = _number_device(
        {
            "P2": {"val": 100},
            "P4": {"val": 0},
        }
    )
    hub = create_mock_hub([device], mock_client)
    hub.get_exclude_config.return_value = (set(), set())
    hass.data[DOMAIN] = {mock_config_entry.entry_id: {"hub": hub}}

    async_add_entities = MagicMock()
    await async_setup_entry(hass, mock_config_entry, async_add_entities)

    async_add_entities.assert_called_once()
    entities = async_add_entities.call_args[0][0]
    entities_by_key = {entity._sub_key: entity for entity in entities}

    assert set(entities_by_key) == {"P2", "P4"}

    threshold = entities_by_key["P2"]
    assert threshold.native_min_value == 0
    assert threshold.native_max_value == 4294967295
    assert threshold.native_step == 1
    assert threshold.mode == NumberMode.BOX

    calibration = entities_by_key["P4"]
    assert calibration.native_min_value == -128
    assert calibration.native_max_value == 127
    assert calibration.native_step == 1
    assert calibration.mode == NumberMode.BOX
    assert calibration.native_unit_of_measurement == "dB"


def test_get_number_mapping_rejects_legacy_flat_shape():
    """PURE UNIT guard: Gen2 number setup rejects legacy flat source_mapping['number']."""
    legacy_mapping = {"number": {"P1": {"min": 5, "max": 10, "step": 0.5}}}

    assert _get_number_mapping(legacy_mapping) == {}


def test_get_number_mapping_prefers_gen2_platform_io_configs():
    """PURE UNIT guard: current Gen2 io_configs take precedence over legacy data."""
    gen2_mapping = {
        "platforms": {
            "number": {
                "io_configs": {"P2": {"min_value": 0, "max_value": 255, "step": 1}}
            }
        },
        "number": {"P1": {"min": 5, "max": 10}},
    }

    assert _get_number_mapping(gen2_mapping) == {
        "P2": {"min_value": 0, "max_value": 255, "step": 1}
    }


@pytest.mark.asyncio
async def test_number_set_native_value_clamps_converts_and_uses_configured_command():
    """Number writes should clamp HA values and send Gen2 metadata command type."""
    client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
    device = _number_device()
    number_config = DEVICE_SPECS_DATA["SL_SC_CN"]["platforms"]["number"]["io_configs"][
        "P2"
    ]
    entity = LifeSmartNumber(
        device,
        "P2",
        {
            **number_config,
            "min_value": 0,
            "max_value": 255,
            "step": 1,
            "conversion": "scale",
            "scale": 2,
        },
        client,
        "entry",
    )

    await entity.async_set_native_value(300)

    expected_set = get_io_command_with_value(device, "number", "P2", "set_value", 510)
    client.async_send_single_command.assert_awaited_once_with(
        "hub_number",
        "noise_sensor",
        expected_set.idx,
        expected_set.command_type,
        expected_set.val,
    )


@pytest.mark.asyncio
async def test_number_set_native_value_uses_resolver_metadata_when_entity_config_has_no_set_command():
    """Number command dispatch must resolve Gen2 metadata when entity config omits set command."""
    client = SimpleNamespace(async_send_single_command=AsyncMock(return_value=0))
    device = _number_device()
    entity = LifeSmartNumber(
        device,
        "P4",
        {
            "description": "threshold",
            "min": 10,
            "max": 20,
            "step": 1,
            "conversion": "inverse",
            "commands": {"read": {"type": 0x10}},
        },
        client,
        "entry",
    )

    await entity.async_set_native_value(12)

    expected_set = get_io_command_with_value(device, "number", "P4", "set_value", 18)
    client.async_send_single_command.assert_awaited_once_with(
        "hub_number",
        "noise_sensor",
        expected_set.idx,
        expected_set.command_type,
        expected_set.val,
    )


def test_number_conversion_modes_and_invalid_device_values_are_deterministic():
    """Number entity conversion helpers should cover supported real config modes."""
    direct = LifeSmartNumber(
        _number_device(),
        "P1",
        {"description": "direct", "min": 0, "max": 100},
        SimpleNamespace(async_send_command=AsyncMock()),
        "entry",
    )
    percentage = LifeSmartNumber(
        _number_device(),
        "P2",
        {"description": "percent", "min": 10, "max": 30, "conversion": "percentage"},
        SimpleNamespace(async_send_command=AsyncMock()),
        "entry",
    )
    scaled = LifeSmartNumber(
        _number_device(),
        "P3",
        {
            "description": "scaled",
            "min": 0,
            "max": 100,
            "conversion": "scale",
            "scale": 4,
        },
        SimpleNamespace(async_send_command=AsyncMock()),
        "entry",
    )
    inverse = LifeSmartNumber(
        _number_device(),
        "P4",
        {"description": "inverse", "min": 10, "max": 20, "conversion": "inverse"},
        SimpleNamespace(async_send_command=AsyncMock()),
        "entry",
    )

    assert direct._convert_to_device_value(12.5) == 12.5
    assert direct._convert_from_device_value("12.5") == 12.5
    assert percentage._convert_to_device_value(20) == 50
    assert percentage._convert_from_device_value(75) == 25
    assert scaled._convert_to_device_value(6.5) == 26
    assert scaled._convert_from_device_value(26) == 6.5
    assert inverse._convert_to_device_value(12) == 18
    assert inverse._convert_from_device_value(18) == 12
    assert direct._convert_from_device_value(None) is None
    assert direct._convert_from_device_value("not-a-number") is None


def test_number_update_processes_io_data_and_writes_ha_state(monkeypatch):
    """Global refresh should process IO payload before storing native value."""
    device = _number_device({"P3": {"val": 26}})
    entity = LifeSmartNumber(
        device,
        "P3",
        {
            "description": "scaled",
            "min": 0,
            "max": 100,
            "conversion": "scale",
            "scale": 2,
            "processor_type": "direct_value",
        },
        SimpleNamespace(async_send_command=AsyncMock()),
        "entry",
    )
    writes = []
    monkeypatch.setattr(entity, "async_write_ha_state", lambda: writes.append(True))
    entity.hass = _hass_with_hub_devices([device])

    entity._handle_global_refresh()

    assert entity.native_value == 13
    assert writes == [True]


def test_number_update_ignores_missing_io_data(monkeypatch):
    """Missing IO payload should not force unavailable or write stale HA state."""
    device = _number_device({})
    entity = LifeSmartNumber(
        device,
        "missing",
        {"description": "missing", "min": 0, "max": 100},
        SimpleNamespace(async_send_command=AsyncMock()),
        "entry",
    )
    writes = []
    monkeypatch.setattr(entity, "async_write_ha_state", lambda: writes.append(True))
    entity.hass = _hass_with_hub_devices([device])

    entity._handle_global_refresh()

    assert entity.native_value is None
    assert writes == []
