"""Batch12 coverage for static preprocessor and bitmask registry behavior."""

import re
from unittest.mock import patch

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from custom_components.lifesmart.core.config.static_config_preprocessor import (
    StaticConfigPreprocessor,
)
from custom_components.lifesmart.core.config.bitmask_platform_mapping_registry import (
    BitmaskConfig,
    BitmaskPlatformMappingRegistry,
    get_bitmask_platform_mapping_registry,
    reset_global_registry,
)


def test_static_config_preprocessor_expands_dynamic_versioned_and_bitmask_devices():
    """PURE UNIT/SYNTHETIC legacy input schema 覆盖，不作为 release-positive。"""
    raw_data = {
        "SL_NATURE": {
            "name": "Nature Panel",
            "dynamic": True,
            "switch_mode": {
                "condition": "P5 == 1",
                "io": ["P1"],
                "sensor_io": ["P2"],
            },
            "climate_mode": {
                "condition": "P5 in (2, 3, 6)",
                "climate": {"P3": {"data_type": "climate"}},
            },
        },
        "SL_LI_WW": {
            "name": "Dimmer",
            "versioned": True,
            "version_modes": {
                "V1": {
                    "name": "Dimmer V1",
                    "light": {"P1": {"data_type": "dimmer"}},
                },
                "V2": {
                    "name": "Dimmer V2",
                    "light": {"P1": {"data_type": "rgbw_light"}},
                },
            },
        },
        "ALARM_DEVICE": {
            "name": "Alarm Device",
            "binary_sensor": {"ALM": {"data_type": "alarm_bitmask"}},
        },
        "OD_WE_QUAN": {
            "name": "Quantum Light",
            "light": {"P1": {"data_type": "rgbw_light"}},
        },
    }

    preprocessor = StaticConfigPreprocessor(raw_data)
    configs = preprocessor.generate_static_configs()

    nature = configs["SL_NATURE"]
    assert nature["_features"]["is_dynamic"] is True
    assert nature["_features"]["default_mode"] == "switch_mode"
    assert nature["_mode_configs"]["switch_mode"]["condition"] == {"P5": [1]}
    assert nature["_mode_configs"]["switch_mode"]["platforms"]["switch"] == {
        "P1": {
            "description": "开关控制口 P1",
            "rw": "RW",
            "data_type": "binary_switch",
        }
    }
    assert nature["_mode_configs"]["switch_mode"]["platforms"]["sensor"] == {
        "P2": {"description": "传感器 P2", "rw": "R", "data_type": "sensor"}
    }

    assert configs["SL_LI_WW_V1"]["_features"]["has_dimmer"] is True
    assert configs["SL_LI_WW_V2"]["_features"]["has_color_temp"] is True
    assert configs["SL_LI_WW_V2"]["_features"]["has_dyn_color"] is True
    assert configs["OD_WE_QUAN"]["_features"]["effect_support"] is True

    bitmask_config = configs["ALARM_DEVICE"]["platforms"]["binary_sensor"]
    assert bitmask_config["ALM_bit0"]["parent_io"] == "ALM"
    assert bitmask_config["ALM_bit9"]["bit_position"] == 9

    stats = preprocessor.get_preprocessing_stats()
    assert stats["total_devices"] == 4
    assert stats["dynamic_devices"] == 1
    assert stats["versioned_devices"] == 2
    assert stats["virtual_subdevices"] == 1
    assert stats["special_devices"] >= 2


def test_static_config_preprocessor_private_helpers_cover_edge_paths(caplog):
    """Helper branches should be deterministic for unknown and invalid configs."""
    preprocessor = StaticConfigPreprocessor({})

    assert (
        preprocessor._extract_static_condition("unknown_mode", {"condition": "x"}) == {}
    )
    assert preprocessor._process_platforms(
        {"camera": {"P1": {}}, "select": {"P2": {}}}
    ) == {"camera": {"P1": {}}}
    assert preprocessor._process_mode_platforms({"binary_sensor": {"P1": {}}}) == {
        "binary_sensor": {"P1": {}}
    }
    assert preprocessor._process_dynamic_modes(
        {
            "control_modes": {
                "cover_mode": {"condition": "P1 == 1", "cover": {"P1": {}}},
                "sensor_mode": {"sensor_io": ["P8"]},
            }
        }
    )["cover_mode"]["condition"] == {"P1": [1]}
    assert preprocessor._detect_positioning_capability("SL_DOOYA") is True
    assert preprocessor._detect_positioning_capability("UNKNOWN") is False
    assert preprocessor._get_cover_type("SL_SW_WIN") == "non_positional"
    assert preprocessor._get_light_type("SL_LI_CW") == "color_temp"
    assert (
        preprocessor._get_virtual_subdevice_type({"binary_sensor": {"EVTLO": {}}})
        == "bitmask"
    )
    assert preprocessor._get_virtual_subdevice_type({"sensor": {"P1": {}}}) is None

    config = preprocessor._process_device(
        "PLAIN",
        {"name": "Plain", "sensor": {"P1": {"data_type": "sensor"}}},
    )
    assert config["name"] == "Plain"
    assert config["platforms"] == {"sensor": {"P1": {"data_type": "sensor"}}}

    preprocessor.static_configs = {"BROKEN": {"_features": {"is_dynamic": True}}}
    preprocessor._validate_all_configs()
    assert "动态设备缺少模式配置" in caplog.text

    legacy_base = {
        "name": "Legacy Dimmer",
        "_features": {"is_versioned": False, "light_type": "dimmer"},
    }
    legacy_v2 = preprocessor._create_version_config("SL_LI_WW", legacy_base, "V2")
    assert legacy_v2["_features"]["has_color_temp"] is True
    assert legacy_v2["name"] == "Legacy Dimmer V2"
    legacy_v1 = preprocessor._create_version_config("SL_LI_WW", legacy_base, "V1")
    assert legacy_v1["_features"]["has_dimmer"] is True

    preprocessor.static_configs = {
        "SL_SW_WIN": {"_features": {"cover_type": "non_positional"}},
        "SL_DOOYA": {"_features": {"cover_type": "positional"}},
    }
    preprocessor._preprocess_special_devices()
    assert preprocessor.static_configs["SL_SW_WIN"]["_features"][
        "cover_operations"
    ] == [
        "open",
        "close",
        "stop",
    ]
    assert (
        "set_position"
        in preprocessor.static_configs["SL_DOOYA"]["_features"]["cover_operations"]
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
