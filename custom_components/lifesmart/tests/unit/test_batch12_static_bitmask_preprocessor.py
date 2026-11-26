"""Batch12 coverage for bitmask registry behavior."""

import re
from unittest.mock import patch

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from custom_components.lifesmart.core.config.bitmask_platform_mapping_registry import (
    BitmaskConfig,
    BitmaskPlatformMappingRegistry,
    get_bitmask_platform_mapping_registry,
    reset_global_registry,
)


def test_bitmask_registry_default_lookup_cache_dynamic_and_singleton_paths():
    """Registry should expose O(1) lookups, caches, dynamic configs, and reset."""
    reset_global_registry()
    registry = get_bitmask_platform_mapping_registry()

    assert (
        registry.get_platform_for_device_class(BinarySensorDeviceClass.MOTION)
        == "binary_sensor"
    )
    assert registry.is_bitmask_io_port("ALM") == "ALM"
    assert registry.is_bitmask_io_port("EVTLO") == "EVTLO"
    assert registry.is_bitmask_io_port("CFG_1") == "config_bitmask"
    # The real default registry includes CONFIG_BITMASK_CONFIG with pattern r".*",
    # so ordinary IO ports such as P1 intentionally resolve to config_bitmask.
    assert registry.is_bitmask_io_port("P1") == "config_bitmask"

    alm_devices = registry.get_virtual_devices("ALM", "ALM")
    assert alm_devices
    assert alm_devices[0].key.startswith("ALM_bit")
    assert alm_devices[0].extraction_params["conversion"] == "alm_bit_extraction"

    evtlo_devices = registry.get_virtual_devices("EVTLO", "EVTLO")
    assert evtlo_devices
    assert evtlo_devices[0].extraction_params["conversion"] == "evtlo_data_extraction"

    cfg_devices = registry.get_virtual_devices("config_bitmask", "CFG_1")
    assert cfg_devices[0].key == "CFG_1_config"
    assert cfg_devices[0].platform == "sensor"
    assert registry.get_virtual_devices("missing", "P1") == []

    dynamic_config = {
        "io_port_pattern": r"^CUSTOM$",
        "platform_priority": ["sensor"],
        "virtual_device_template": "{io_port}_custom",
        "bit_definitions": {},
        "data_definitions": {},
    }
    registry.register_dynamic_config("CUSTOM", dynamic_config)
    # The broad default config_bitmask pattern intentionally remains the
    # first non-ALM/EVTLO detector; dynamic config is still registered.
    assert registry.is_bitmask_io_port("CUSTOM") == "config_bitmask"
    assert registry.get_bitmask_config("CUSTOM").bitmask_type == "CUSTOM"
    assert "CUSTOM" in registry.get_all_bitmask_types()

    stats = registry.get_performance_stats()
    assert stats["total_lookups"] == 1
    assert stats["cache_hits"] >= 2
    assert stats["cache_misses"] >= 1
    assert stats["cache_hit_rate"].endswith("%")

    registry.clear_cache()
    assert registry.get_performance_stats()["cache_hits"] == 0
    assert get_bitmask_platform_mapping_registry() is registry
    reset_global_registry()
    assert get_bitmask_platform_mapping_registry() is not registry
    reset_global_registry()


def test_bitmask_registry_error_and_dynamic_generation_non_config_paths():
    """Invalid config data should fail fast; non-config dynamic generator returns empty."""
    registry = object.__new__(BitmaskPlatformMappingRegistry)
    registry._bitmask_configs = {}
    registry._device_class_platform_mapping = {}
    registry._io_port_patterns = []
    registry._virtual_device_cache = {}
    registry._stats = {"lookup_count": 0, "cache_hits": 0, "cache_misses": 0}
    registry._io_port_patterns = [(re.compile(r"^ONLY_ALM$"), "ALM")]

    assert registry.is_bitmask_io_port("P1") is None

    with pytest.raises(KeyError):
        registry._register_config_internal("BROKEN", {"platform_priority": []})

    config = BitmaskConfig(
        bitmask_type="OTHER",
        io_port_pattern=re.compile(r"^OTHER$"),
        platform_priority=["sensor"],
        detection_logic="pattern_match",
        virtual_device_template="{io_port}_other",
        bit_definitions={},
        data_definitions={},
    )
    assert registry._generate_virtual_devices_dynamically(config, "OTHER") == []

    with patch(
        "custom_components.lifesmart.core.config.bitmask_platform_mapping_registry."
        "BitmaskPlatformMappingRegistry._load_default_configs",
        side_effect=ImportError("missing configs"),
    ):
        with pytest.raises(ImportError):
            BitmaskPlatformMappingRegistry()
