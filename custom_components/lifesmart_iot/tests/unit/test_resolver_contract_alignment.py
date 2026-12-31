"""Validator, platform, and runtime consumer contract alignment guards."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.lifesmart_iot.core.config.device_specs import _RAW_DEVICE_DATA
from custom_components.lifesmart_iot.core.config.static_config_validator import (
    StaticConfigValidator,
)
from custom_components.lifesmart_iot.core.const import SUPPORTED_PLATFORMS
from custom_components.lifesmart_iot.core.platform import platform_detection as pd

from ..utils.helpers import attach_hub, create_mock_hub


def _platform_ios(platform_data):
    if isinstance(platform_data, dict) and isinstance(
        platform_data.get("io_configs"), dict
    ):
        return platform_data["io_configs"]
    return platform_data if isinstance(platform_data, dict) else {}


def _platform_name(platform):
    return str(getattr(platform, "value", platform))


def _platform_names(platforms):
    return {_platform_name(platform) for platform in platforms}


def _declared_platforms_and_data_types(available_platforms):
    platforms: set[str] = set()
    data_types: set[str] = set()

    def visit_platforms(platform_map):
        if not isinstance(platform_map, dict):
            return
        for platform, platform_data in platform_map.items():
            platform_name = _platform_name(platform)
            if platform_name not in available_platforms:
                continue
            platforms.add(platform_name)
            for io_config in _platform_ios(platform_data).values():
                if isinstance(io_config, dict) and io_config.get("data_type"):
                    data_types.add(io_config["data_type"])

    for device_type, spec in _RAW_DEVICE_DATA.items():
        if not (isinstance(device_type, str) and device_type.isupper()):
            continue
        if device_type == "VIRTUAL_TEST":
            continue
        visit_platforms(spec.get("platforms"))
        for version_config in (spec.get("version_modes") or {}).values():
            visit_platforms(version_config.get("platforms"))
        for mode_name in ("switch_mode", "climate_mode"):
            mode_config = spec.get(mode_name)
            if isinstance(mode_config, dict):
                visit_platforms(mode_config)
        for mode_config in (spec.get("control_modes") or {}).values():
            if isinstance(mode_config, dict):
                visit_platforms(mode_config)
        for mode_config in (
            spec.get("cover_features", {}).get("control_modes", {}) or {}
        ).values():
            if isinstance(mode_config, dict):
                visit_platforms(mode_config)

    return platforms, data_types


def test_static_validator_platform_and_data_type_whitelists_cover_device_specs_and_runtime():
    """Validator must accept all spec-declared platforms/data_types and HA runtime platforms."""
    validator = StaticConfigValidator()
    valid_platforms = _platform_names(validator.validation_rules["valid_platforms"])
    valid_data_types = set(validator.validation_rules["valid_data_types"])
    runtime_platforms = _platform_names(SUPPORTED_PLATFORMS)
    spec_platforms, spec_data_types = _declared_platforms_and_data_types(
        runtime_platforms
    )

    assert runtime_platforms.issubset(valid_platforms)
    assert spec_platforms.issubset(valid_platforms)
    assert spec_data_types.issubset(valid_data_types)


@pytest.mark.asyncio
async def test_platform_detection_output_is_io_key_list_and_event_consumer_uses_resolver_config(
    monkeypatch, hass
):
    """PURE UNIT/SYNTHETIC resolver 注入，不作为 release-positive 元数据。"""
    import custom_components.lifesmart_iot.core.resolver as core_resolver
    import custom_components.lifesmart_iot.event as event_module

    device = {
        "devtype": "EVENT_DEV",
        "agt": "hub1",
        "me": "dev1",
        "data": {"P1": {"val": 1}},
    }
    event_io_config = {
        "processor_type": "direct_value",
        "event_types": ["button_press"],
        "event_value_map": {1: "button_press"},
    }
    resolver = SimpleNamespace(
        resolve_device_config=lambda dev: SimpleNamespace(
            success=True,
            error_message=None,
            device_config=SimpleNamespace(
                device_type="EVENT_DEV",
                model="EVENT_DEV",
                platforms={"event": {"P1": event_io_config}},
            ),
        )
    )
    monkeypatch.setattr(pd, "get_device_resolver", lambda: resolver)
    monkeypatch.setattr(core_resolver, "get_device_resolver", lambda: resolver)
    monkeypatch.setattr(
        event_module, "LifeSmartEvent", lambda *args: SimpleNamespace(args=args)
    )

    mapping = pd.get_device_platform_mapping(device)
    assert mapping == {"event": ["P1"]}

    client = MagicMock()
    hub = create_mock_hub([device], client)
    config_entry = attach_hub(hass, hub, entry_id="entry1")
    add_entities = MagicMock()

    await event_module.async_setup_entry(hass, config_entry, add_entities)
    add_entities.assert_called_once()
    entity_args = add_entities.call_args[0][0][0].args
    assert entity_args[0] is config_entry
    assert entity_args[1] is device
    assert entity_args[2] == "EVENT_DEV"
    description = entity_args[3]
    assert isinstance(description, event_module.LifeSmartEventEntityDescription)
    assert description.key == "P1"
    assert description.event_types == ["button_press"]
    assert dict(description.event_value_map) == {1: "button_press"}
    assert description.ios["P1"].processor_type == "direct_value"
