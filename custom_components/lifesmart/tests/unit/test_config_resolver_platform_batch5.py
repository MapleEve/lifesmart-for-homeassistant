"""Batch5 PURE UNIT/SYNTHETIC 覆盖 Gen2 resolver/platform 分支。

这里的 synthetic resolver/source_mapping fixture 仅用于分支隔离，不作为
release-positive 元数据；release-positive 必须走真实 DEVICE_SPECS_DATA 和
production resolver。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.lifesmart.core.config.extended_static_config_preprocessor import (
    DeviceCentricConfigProcessor,
    ExtendedStaticConfigPreprocessor,
)
from custom_components.lifesmart.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart.core.config.static_config_validator import StaticConfigValidator
from custom_components.lifesmart.core.platform import platform_detection as pd
from custom_components.lifesmart.core.resolver.static_device_resolver import (
    DeviceConfig,
    ResolutionResult,
    ResolutionStatus,
    StaticDeviceResolver,
)


class DummyResolver:
    """PURE UNIT/SYNTHETIC resolver stub，不作为 release-positive 元数据。"""

    def __init__(self, platforms=None, platform_configs=None, source_mapping=None, result=None):
        self.platforms = platforms or {}
        self.platform_configs = platform_configs or {}
        self.source_mapping = source_mapping
        self.result = result
        self.resolved_devices = []
        self.platform_config_requests = []

    def resolve_device_config(self, device):
        self.resolved_devices.append(device)
        if self.result is not None:
            return self.result
        config = SimpleNamespace(platforms=self.platforms, source_mapping=self.source_mapping)
        return SimpleNamespace(device_config=config)

    def get_platform_config(self, device, platform):
        self.platform_config_requests.append((device, platform))
        return self.platform_configs.get(platform)


def _io(data_type="binary_switch", *, valid=True, **overrides):
    values = {
        "description": "desc",
        "data_type": data_type,
        "cmd_type": "cmd",
        "idx": 1,
        "device_class": "opening",
        "state_class": None,
        "unit_of_measurement": None,
        "conversion": {"source": "v"},
        "processor_type": "raw",
        "icon": "mdi:test",
        "entity_category": None,
        "value_template": None,
        "state_mapping": {0: "off", 1: "on"},
        "momentary": False,
    }
    values.update(overrides)
    values["valid"] = valid
    if not valid:
        values["description"] = None
    return values


def test_static_device_resolver_all_status_paths_and_native_helpers():
    configs = {
        "PLAIN": {
            "name": "Plain",
            "_features": {"has_light": True, "model": "P", "disabled": False},
            "platforms": {"switch": {"P1": {"data_type": "binary_switch"}}},
        },
        "DYN": {
            "name": "Dynamic",
            "_features": {"is_dynamic": True},
            "_mode_configs": {
                "switch_mode": {
                    "condition": {"type": "expression", "field": "P5", "evaluation_method": "bitwise_and", "mask": 0xFF, "value": 1},
                    "platforms": {"switch": {"P1": {}}},
                },
                "cover_mode": {
                    "condition": {"type": "expression", "field": "P5", "evaluation_method": "bitwise_and", "mask": 0x0F, "values": [3, 6]},
                    "platforms": {"cover": {"P2": {}}},
                },
            },
        },
        "VER": {
            "name": "Versioned",
            "_features": {"is_versioned": True},
            "_version_configs": {
                "v1": {"name": "Versioned V1", "platforms": {"switch": {"P1": {}}}},
                "V2": {"name": "Versioned V2", "platforms": {"light": {"L1": {}}}},
            },
        },
        "BROKEN_VER": {"name": "Broken", "_features": {"is_versioned": True}},
        "SPECIAL": {"name": "Special", "_features": {"cover_type": "positional", "virtual_subdevice_type": "bitmask"}, "platforms": {}},
        "SL_P": {"name": "Aliased", "_features": {}, "platforms": {"sensor": {"P1": {}}}},
    }
    resolver = StaticDeviceResolver(configs)

    plain = resolver.resolve_device_config({"devtype": "PLAIN", "data": {}})
    assert plain.status is ResolutionStatus.SUCCESS
    assert plain.device_config.get_platform_config("switch") == {"P1": {"data_type": "binary_switch"}}
    assert plain.device_config.has_feature("has_light") is True
    assert plain.device_config.get_feature_value("missing", "fallback") == "fallback"

    assert resolver.resolve_device_config({}).error_message == "Missing device type"
    assert resolver.resolve_device_config({"devtype": "UNKNOWN"}).error_message == "Unknown device type: UNKNOWN"
    assert resolver.resolve_device_config({"devtype": "SL_P_V1"}).error_message == "Unknown device type: SL_P_V1"
    assert resolver.resolve_device_config({"devtype": "SL_SC_BG_V1"}).error_message == "Unknown device type: SL_SC_BG_V1"

    dyn_switch = resolver.resolve_device_config({"devtype": "DYN", "data": {"P5": {"val": 0x101}}})
    assert dyn_switch.device_config.device_mode == "switch_mode"
    dyn_cover = resolver.resolve_device_config({"devtype": "DYN", "data": {"P5": {"v": 0x16}}})
    assert dyn_cover.device_config.device_mode == "cover_mode"
    assert resolver.resolve_device_config({"devtype": "DYN", "data": {"P5": {"val": "bad"}}}).status is ResolutionStatus.ERROR
    assert resolver.resolve_device_config({"devtype": "DYN", "data": {}}).error_message.startswith("No matching strict dynamic mode")

    ver_from_full_cls = resolver.resolve_device_config({"devtype": "VER", "fullCls": "x.ver_v1.y"})
    assert ver_from_full_cls.device_config.device_mode == "V1"
    ver_from_field = resolver.resolve_device_config({"devtype": "VER", "version": " v2 "})
    assert ver_from_field.device_config.platforms == {"light": {"L1": {}}}
    assert resolver.resolve_device_config({"devtype": "VER"}).error_message.startswith("Missing explicit version")
    assert "version V3" in resolver.resolve_device_config({"devtype": "VER", "version": "V3"}).error_message
    assert resolver.resolve_device_config({"devtype": "BROKEN_VER", "version": "V1"}).error_message.startswith("No version configurations")

    assert resolver._check_static_condition({"P1": [1, 2]}, {"P1": {"val": 2}}) is True
    assert resolver._check_static_condition({"P1": [1]}, {"P1": {"val": 2}}) is False
    assert resolver._check_static_condition({"type": "expression", "field": "P1", "value": "on"}, {"P1": "on"}) is True
    assert resolver._find_matching_mode({}, {}) is None

    batch = resolver.resolve_batch_devices([{"devtype": "PLAIN"}, {"devtype": "UNKNOWN"}])
    assert [item.status for item in batch] == [ResolutionStatus.SUCCESS, ResolutionStatus.ERROR]
    assert resolver.get_device_features("PLAIN")["model"] == "P"
    assert resolver.get_device_features("MISSING") is None
    assert resolver.check_device_capability("PLAIN", "has_light") is True
    assert resolver.check_device_capability("MISSING", "has_light") is False
    assert resolver.get_available_modes("DYN") == ["switch_mode", "cover_mode"]
    assert resolver.get_available_modes("PLAIN") == []
    coverage = resolver.validate_configuration_coverage()
    assert coverage["total_devices"] >= 6
    assert coverage["dynamic_devices"] == 1
    assert coverage["versioned_devices"] == 2
    assert coverage["special_devices"] == 1
    assert resolver.get_resolver_stats()["total_requests"] >= 10
    resolver.reset_stats()
    assert resolver.get_resolver_stats()["total_requests"] == 0

    assert resolver.get_platform_config({"devtype": "PLAIN"}, "switch") == {"P1": {"data_type": "binary_switch"}}
    assert resolver.get_platform_config({"devtype": "UNKNOWN"}, "switch") is None
    assert resolver.validate_device_support({"devtype": "PLAIN"}, "switch") is True
    assert resolver.validate_device_support({"devtype": "UNKNOWN"}, "switch") is False
    assert resolver.get_io_config({"devtype": "PLAIN"}, "switch", "P1") == {"data_type": "binary_switch"}
    assert resolver.get_supported_platforms({"devtype": "PLAIN"}) == ["switch"]

    assert ResolutionResult.warning_result(DeviceConfig("W", "Warn", {}, {}), "note").status is ResolutionStatus.WARNING
    assert ResolutionResult.error_result("bad").error_message == "bad"
    assert ResolutionResult.success_result(DeviceConfig("S", "Success", {}, {})).warnings == []


def test_strict_specs_without_fan_valve_siren_blocks_do_not_claim_support():
    """Hints must not infer fan/valve; SL_DF_SR.P1 is documented siren support."""
    from custom_components.lifesmart.core.resolver import get_device_resolver

    resolver = get_device_resolver()
    cases = [
        (
            "OD_MFRESH_M8088",
            "fan",
            pd.is_fan,
            pd.get_fan_subdevices,
            {"O": {"type": 1}, "RM": {"val": 1}},
        ),
        (
            "SL_CP_AIR",
            "valve",
            pd.is_valve,
            pd.get_valve_subdevices,
            {"P1": {"val": 1}, "P2": {"type": 1}},
        ),
    ]

    for devtype, platform, is_helper, subdevice_helper, data in cases:
        device = {"agt": "hub", "me": devtype.lower(), "devtype": devtype, "data": data}
        result = resolver.resolve_device_config(device)
        assert result.device_config is not None
        assert platform not in result.device_config.platforms
        assert resolver.get_platform_config(device, platform) is None
        assert resolver.get_io_config(device, platform, next(iter(data))) is None
        assert is_helper(device) is False
        assert subdevice_helper(device) == []

    siren = {
        "agt": "hub",
        "me": "sl_df_sr",
        "devtype": "SL_DF_SR",
        "data": {"P1": {"type": 1}, "SR": {"type": 1}},
    }
    result = resolver.resolve_device_config(siren)
    assert result.device_config is not None
    assert list(result.device_config.platforms["siren"]) == ["P1"]
    assert resolver.get_platform_config(siren, "siren")["P1"]["data_type"] == "alarm_playback"
    assert resolver.get_io_config(siren, "siren", "P1")["rw"] == "RW"
    assert pd.is_siren(siren) is True
    assert pd.get_siren_subdevices(siren) == ["P1"]


def test_production_gen2_lock_alm_bitmask_expands_from_resolver_schema():
    """Real Gen2 lock specs expose ALM under platforms.*.io_configs via resolver."""
    from custom_components.lifesmart.core.data.processors.data_processors import get_alm_subdevices
    from custom_components.lifesmart.core.resolver import get_device_resolver

    devtype = "SL_LK_LS"
    device = {
        "agt": "hub",
        "me": "production_lock",
        "devtype": devtype,
        "data": {"ALM": {"val": 0b101}, "BAT": {"val": 88}},
    }
    resolver = get_device_resolver()

    # This production Gen2 schema intentionally has no legacy top-level
    # DEVICE_SPECS_DATA[devtype]["binary_sensor"] block; the source of truth is
    # platforms.binary_sensor.io_configs normalized by the resolver.
    assert "binary_sensor" not in DEVICE_SPECS_DATA[devtype]
    assert "ALM" in DEVICE_SPECS_DATA[devtype]["platforms"]["binary_sensor"]["io_configs"]

    platform_config = resolver.get_platform_config(device, "binary_sensor")
    assert platform_config is not None
    assert platform_config["ALM"]["data_type"] == "alarm_status"

    expanded = pd.expand_bitmask_subdevices(device, "binary_sensor")
    expected_virtual_bits = list(get_alm_subdevices().keys())
    assert expanded == {"binary_sensor": ["ALM", *expected_virtual_bits]}
    assert pd.get_binary_sensor_subdevices(device) == ["ALM", *expected_virtual_bits]


def test_platform_detection_mapping_subdevices_and_io_config(monkeypatch):
    """PURE UNIT/SYNTHETIC resolver/source_mapping 分支覆盖，不作为 release-positive。"""
    platforms = {
        "switch": {"P1": {}, "P2": {}},
        "switch_extra": ["P3"],
        "binary_sensor": {"B1": {}},
        "climate": ["T"],
        "cover": {"O": {}, "C": {}},
        "sensor": {"S1": {}},
        "camera": ["CAM"],
        "air_quality": ["AQI"],
        "siren": ["SIR"],
        "scene": ["SCN"],
        "valve": ["VAL"],
        "button": ["BTN"],
        "fan": ["FAN"],
        "name": ["ignored"],
    }
    source_mapping = {"cover_features": {"control_mapping": {"open": "O", "close": "C", 1: "bad", "stop": 3}}}
    light_platform = {
        "L1": _io("dual_rgbw_light"),
        "L2": _io("dynamic_effect"),
        "L3": _io("color_temperature"),
        "L4": _io("brightness_light"),
    }
    binary_platform = {"B1": _io("motion_status", momentary=True), "BAD": _io(valid=False)}
    resolver = DummyResolver(
        platforms={**platforms, "light": {"L1": {}, "L2": {}, "L3": {}, "L4": {}}},
        platform_configs={"light": light_platform, "binary_sensor": binary_platform},
        source_mapping=source_mapping,
    )
    monkeypatch.setattr(pd, "get_device_resolver", lambda: resolver)

    int_device = {"devtype": 123, "fullCls": "abc.123_V2", "data": {"P1": {}, "ALM": {"val": 7}}}
    mapping = pd.get_device_platform_mapping(int_device)
    assert mapping["switch"] == ["P1", "P2", "P3"]
    assert mapping["light"] == ["L1", "L2", "L3", "L4"]
    assert resolver.resolved_devices[0]["devtype"] == "123"

    device = {"devtype": "ANY", "fullCls": "abc.ANY_V2", "data": {"P1": {}, "ALM": {"val": 7}}}
    assert pd.is_switch(device) is True
    assert pd.is_binary_sensor(device) is True
    assert pd.is_climate(device) is True
    assert pd.is_cover(device) is True
    assert pd.is_light(device) is True
    assert pd.is_sensor(device) is True
    assert pd.is_camera(device) is True
    assert pd.is_air_quality(device) is True
    assert pd.is_siren(device) is True
    assert pd.is_scene(device) is True
    assert pd.is_valve(device) is True
    assert pd.is_button(device) is True
    assert pd.is_fan(device) is True

    assert pd.get_switch_subdevices(device) == ["P1", "P2", "P3"]
    assert pd.get_binary_sensor_subdevices(device) == ["B1"]
    assert pd.get_climate_subdevices(device) == ["T"]
    assert pd.get_cover_subdevices(device) == ["O"]
    assert pd.get_light_subdevices(device) == ["L1", "L4"]
    assert pd.get_sensor_subdevices(device) == ["S1"]
    assert pd.get_camera_subdevices(device) == ["CAM"]
    assert pd.get_air_quality_subdevices(device) == ["AQI"]
    assert pd.get_siren_subdevices(device) == ["SIR"]
    assert pd.get_scene_subdevices(device) == ["SCN"]
    assert pd.get_valve_subdevices(device) == ["VAL"]
    assert pd.get_button_subdevices(device) == ["BTN"]
    assert pd.get_fan_subdevices(device) == ["FAN"]

    assert pd.is_momentary_button_device("ANY", "B1") is True
    assert pd.is_momentary_button_device("ANY", "BAD") is False
    assert pd.is_momentary_button_device("ANY", "MISS") is False
    io_config = pd.get_binary_sensor_io_config({"devtype": "ANY", "data": {}}, "B1")
    assert io_config["description"] == "desc"
    assert io_config["data_type"] == "motion_status"
    assert pd.get_binary_sensor_io_config({"devtype": "ANY", "data": {}}, "BAD") == {}
    assert pd.get_binary_sensor_io_config({"devtype": "ANY", "data": {}}, "MISS") == {}

    assert pd.is_switch_subdevice("ANY", "P1") is True
    assert pd.is_binary_sensor_subdevice("ANY", "B1") is True
    assert pd.is_cover_subdevice("ANY", "C") is True
    assert pd.is_light_subdevice("ANY", "L1") is True
    assert pd.is_sensor_subdevice("ANY", "S1") is True


def test_platform_detection_edge_cases_and_bitmask_helpers(monkeypatch):
    """PURE UNIT/SYNTHETIC resolver 分支覆盖，不作为 release-positive。"""
    empty_resolver = DummyResolver(platforms={})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: empty_resolver)
    assert pd.safe_get({"a": {"b": ["zero", {"c": 3}]}}, "a", "b", 1, "c") == 3
    assert pd.safe_get({"a": []}, "a", 0, default="missing") == "missing"
    assert pd.safe_get(None, "a", default="missing") == "missing"
    assert pd.get_device_platform_mapping({"devtype": "UNKNOWN"}) == {}
    assert pd.get_cover_subdevices({"devtype": "UNKNOWN"}) == []
    assert pd.get_light_subdevices({"devtype": "UNKNOWN"}) == []
    assert pd.expand_wildcard_ios("P*", {"P2": {}, "P1": {}, "L1": {}}) == ["P1", "P2"]
    assert pd.expand_wildcard_ios("P1", {"P1": {}}) == ["P1"]
    assert pd.expand_wildcard_ios("P9", {"P1": {}}) == []
    assert pd.get_device_effective_type({"devtype": "SL_SW_V1"}) == "SL_SW_V1"
    assert pd.get_device_effective_type({"devtype": "SL_SW", "fullCls": "root.sl_sw_v1"}) == "SL_SW_V1"
    assert pd.get_device_effective_type({"devtype": "SL_SW", "fullCls": "root.sl_sw_v2"}) == "SL_SW_V2"
    assert pd.get_device_effective_type({"devtype": "SL_SW", "fullCls": "root.sl_sw"}) == "SL_SW"
    assert pd.is_bitmask_virtual_subdevice("ALM_bit0") is True
    assert pd.is_bitmask_virtual_subdevice("ALM_bitx") is False
    assert pd.get_bitmask_virtual_subdevice_config({}, "plain") == {}
    assert pd.get_bitmask_virtual_subdevice_config({}, "NOPE_bit1") == {}

    slp_resolver = DummyResolver(platforms={"sensor": {"P1": {}}})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: slp_resolver)
    assert pd.get_device_platform_mapping({"devtype": "SL_P", "data": {"P1": {}}}) == {}

    no_source = DummyResolver(platforms={"cover": {"O": {}}}, source_mapping=None)
    monkeypatch.setattr(pd, "get_device_resolver", lambda: no_source)
    assert pd.get_cover_subdevices({"devtype": "COVER", "data": {}}) == ["O"]

    non_composite = DummyResolver(
        platforms={"light": {"L5": {}}},
        platform_configs={"light": {"L5": _io("brightness_light")}},
    )
    monkeypatch.setattr(pd, "get_device_resolver", lambda: non_composite)
    assert pd.get_light_subdevices({"devtype": "LIGHT", "data": {}}) == ["L5"]

    invalid_binary = DummyResolver(platform_configs={"binary_sensor": None})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: invalid_binary)
    assert pd.is_momentary_button_device("ANY", "B1") is False
    assert pd.get_binary_sensor_io_config({"devtype": "ANY", "data": {}}, "B1") == {}


def test_extended_preprocessor_rich_embedded_configs_and_validation_errors():
    """PURE UNIT/SYNTHETIC legacy input schema 覆盖，不作为 release-positive。"""
    raw = {
        "RICH": {
            "name": "Rich Device",
            "category": "climate",
            "_generation": 2,
            "manufacturer": "lifesmart",
            "model": "RICH",
            "dynamic": True,
            "capabilities": ["heating", "cooling"],
            "platforms": {
                "sensor": {"io_configs": {"P5": {"description": "mode", "data_type": "sensor"}}},
                "switch": {"io_configs": {"P0": {"description": "native io_configs shape"}}},
            },
            "control_modes": {
                "free_mode": {"condition": "(P1>>24)&0xe in [2,4]", "io": ["P2"], "sensor_io": ["P3"]},
                "bad_rhs": {"condition": "P1&0xFF in nope", "switch": {"P4": {}}},
            },
            "cover_features": {"control_modes": {"cover_mode": {"condition": "P1&0xFF==1", "cover": {"P6": {}}}, "skip": "not-dict"}},
            "climate_config": {
                "template": "heat_pump",
                "capabilities": ["target_temperature", "fan_mode"],
                "hvac_modes": {"io_field": "P1", "modes": {0: "off", 1: "heat"}},
                "temperature": {"target_io": "P2", "current_io": "P3", "range": [5, 40], "precision": 0.5},
                "fan_modes": {"io_field": "P4", "modes": {0: "low", 1: "high"}},
            },
            "bitmask_config": {
                "ALM": {
                    "type": "alarm",
                    "virtual_device_template": "alarm_{name}",
                    "bit_definitions": {"0": {"name": "tamper", "platform": "binary_sensor", "commands": {"clear": 0}}},
                    "field_definitions": {"level": {"platform": "number", "bit_range": [4, 7], "min_value": 0, "max_value": 15, "step": 1}},
                    "secondary_platforms": ["sensor"],
                }
            },
            "cover_config": {"device_class": "garage", "position_feedback": True, "position_io": "P7", "commands": {"open": 1}},
            "fan_config": {"speed_control": "percentage", "speed_modes": {0: "off", 1: "low"}, "preset_modes": ["auto"], "percentage_step": 10},
        },
        "_metadata": {},
    }
    preprocessor = ExtendedStaticConfigPreprocessor(raw)
    configs = preprocessor.generate_static_configs()
    rich = configs["RICH"]

    features = rich["_features"]
    assert features["has_heating"] is True
    assert features["has_climate_config"] is True
    assert features["hvac_mode_count"] == 2
    assert features["temp_range"] == [5, 40]
    assert features["has_bitmask_config"] is True
    assert features["total_bitmask_bits"] == 1
    assert features["has_cover_config"] is True
    assert features["has_positioning"] is True
    assert features["has_fan_config"] is True
    assert features["fan_speed_count"] == 2
    assert rich["platforms"]["sensor"]["P5"]["description"] == "mode"
    assert rich["platforms"]["switch"] == {"P0": {"description": "native io_configs shape"}}
    assert rich["_mode_configs"]["free_mode"]["condition"]["shift"] == 24
    assert rich["_mode_configs"]["free_mode"]["condition"]["values"] == [2, 4]
    assert "values" not in rich["_mode_configs"]["bad_rhs"]["condition"]
    assert rich["_mode_configs"]["cover_mode"]["platforms"]["sensor"]["P5"]["description"] == "mode"
    assert rich["_climate_config"]["hvac_modes"]["reverse_modes"] == {"off": 0, "heat": 1}
    assert rich["_climate_config"]["temperature"]["conversion"] == {"source": "v"}
    assert rich["_climate_config"]["fan_modes"]["reverse_modes"] == {"low": 0, "high": 1}
    assert rich["_bitmask_config"]["ALM"]["bit_definitions"][0]["name"] == "tamper"
    assert rich["_bitmask_config"]["ALM"]["field_definitions"]["level"]["max_value"] == 15
    assert rich["_bitmask_config"]["ALM"]["secondary_platforms"] == ["sensor"]
    assert rich["_cover_config"]["position_io"] == "P7"
    assert rich["_fan_config"]["reverse_speed_modes"] == {"off": 0, "low": 1}
    assert rich["_fan_config"]["percentage_step"] == 10
    stats = preprocessor.get_preprocessing_stats()
    assert stats["climate_configs"] == 1
    assert stats["bitmask_configs"] == 1
    assert stats["cover_configs"] == 1
    assert stats["fan_configs"] == 1

    processor = DeviceCentricConfigProcessor()
    assert processor.is_device_centric_format(None) is False
    assert processor._process_version_modes_from_new_format([]) == {}
    assert processor._process_version_modes_from_new_format({"V1": []}) == {}
    platforms = {}
    processor._merge_root_dynamic_platform_ios({"platforms": []}, platforms)
    assert platforms == {}
    assert processor._extract_static_condition({"condition": "not parseable"}) == {
        "type": "expression",
        "expression": "not parseable",
        "evaluation_method": "equality",
    }
    assert processor._process_cover_config("COVER", {"position_feedback": False})["travel_time"] == 30
    assert processor._process_fan_config("FAN", {"speed_control": "discrete"})["capabilities"] == ["speed_control"]

    bad = ExtendedStaticConfigPreprocessor({"BROKEN": {"_generation": 2, "category": "switch", "platforms": {}}})
    bad.static_configs = {"BROKEN": {"name": "Broken", "_features": {"generation": 1, "has_climate_config": True, "has_bitmask_config": True}}}
    with pytest.raises(ValueError, match="Gen2 static config validation failed"):
        bad._validate_all_configs()


def test_static_config_validator_success_and_low_level_errors():
    validator = StaticConfigValidator()
    good_dynamic_versioned = {
        "name": "Good",
        "_features": {
            "is_dynamic": True,
            "is_versioned": True,
            "has_positioning": False,
            "default_mode": "switch_mode",
            "version": "V1",
        },
        "platforms": {"switch": {"P1": {"description": "relay", "data_type": "binary_switch", "rw": "RW"}}},
        "_mode_configs": {"switch_mode": {"condition": {"P1": [1]}, "platforms": {"switch": {"P1": {}}}}},
    }
    result = validator.validate_all_configs({"GOOD_V1": good_dynamic_versioned})
    assert result.valid is True
    assert result.errors == []
    assert "没有发现动态设备配置" not in result.warnings

    errors, warnings = [], []
    with pytest.raises(AttributeError):
        validator._validate_basic_structure("BAD", {"name": 1}, errors, warnings)
    assert "BAD: name 必须是字符串" in errors
    errors, warnings = [], []
    validator._validate_platforms("BAD", {"switch": []}, errors, warnings)
    assert "BAD.switch: 平台配置必须是字典" in errors
    errors, warnings = [], []
    validator._validate_mode_configs("BAD", {"switch_mode": []}, errors, warnings)
    assert "BAD.switch_mode: 模式配置必须是字典" in errors
    errors, warnings = [], []
    validator._validate_mode_configs("BAD", {"switch_mode": {"condition": {}, "platforms": {}}}, errors, warnings)
    assert "BAD.switch_mode: 模式没有平台配置" in warnings


def test_batch5_remaining_pure_branch_edges(monkeypatch):
    """PURE UNIT/SYNTHETIC resolver/source_mapping 边界覆盖，不作为 release-positive。"""
    class ExplodingDict(dict):
        def __contains__(self, key):
            raise TypeError("explode")

    assert pd.safe_get(ExplodingDict(), "x", default="safe") == "safe"

    resolver = DummyResolver(platforms={"switch_extra": ["P9"], "button": {"P9": {}}})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: resolver)
    mapping = pd.get_device_platform_mapping({"devtype": "OBJ", "data": {}})
    assert mapping["switch"] == ["P9"]
    assert mapping["button"] == ["P9"]

    bad_control = DummyResolver(platforms={"cover": {"O": {}, "C": {}}}, source_mapping={"cover_features": {"control_mapping": []}})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: bad_control)
    assert pd.get_cover_subdevices({"devtype": "COVER", "data": {}}) == ["O", "C"]

    missing_open = DummyResolver(platforms={"cover": {"C": {}}}, source_mapping={"cover_features": {"control_mapping": {"open": "O"}}})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: missing_open)
    assert pd.get_cover_subdevices({"devtype": "COVER", "data": {}}) == []

    no_light_config = DummyResolver(platforms={"light": {"L1": {}}}, platform_configs={"light": None})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: no_light_config)
    assert pd.get_light_subdevices({"devtype": "LIGHT", "data": {}}) == ["L1"]

    assert isinstance(pd.get_binary_sensor_io_config({"devtype": "ANY", "data": {}}, "ALM_bit0"), dict)

    from custom_components.lifesmart.core import resolver as resolver_module

    bitmask_resolver = DummyResolver(
        platform_configs={
            "binary_sensor": {
                "BAD": "skip-me",
                "MISS": {"description": "missing data"},
                "ALM": {"description": "alarm", "data_type": "alarm_status"},
            }
        }
    )
    monkeypatch.setattr(resolver_module, "get_device_resolver", lambda: bitmask_resolver)
    expanded = pd.expand_bitmask_subdevices({"devtype": "IGNORED", "data": {"ALM": {"val": 1}}}, "binary_sensor")
    assert "ALM" in expanded["binary_sensor"]
    assert "ALM_bit0" in expanded["binary_sensor"]
    assert bitmask_resolver.platform_config_requests[-1][1] == "binary_sensor"
    missing_metadata_resolver = DummyResolver(
        platform_configs={"binary_sensor": {"ALM": {"description": "missing data_type"}}}
    )
    monkeypatch.setattr(resolver_module, "get_device_resolver", lambda: missing_metadata_resolver)
    assert pd.expand_bitmask_subdevices({"devtype": "IGNORED", "data": {}}, "binary_sensor") == {"binary_sensor": []}
    assert pd.expand_bitmask_subdevices({"devtype": "IGNORED", "data": {}}, "sensor") == {}

    resolver = DummyResolver(platforms={"cover": {"O": {}}}, source_mapping={"cover_features": {}})
    monkeypatch.setattr(pd, "get_device_resolver", lambda: resolver)
    assert pd.is_cover_subdevice("COVER", "O") is True

    processor = DeviceCentricConfigProcessor()
    platforms = {}
    processor._merge_root_dynamic_platform_ios({"platforms": []}, platforms)
    assert platforms == {}
    processor._merge_root_dynamic_platform_ios({"platforms": {"switch": {"io_configs": {"P1": {}}}}}, {})
    assert processor._process_version_modes_from_new_format([]) == {}
    assert processor._process_version_modes_from_new_format({"V1": []}) == {}
    field_only = processor._extract_features_from_new_format(
        "FIELD_ONLY", {"bitmask_config": {"P1": {"field_definitions": {"mode": {}}}}}
    )
    assert field_only["total_bitmask_bits"] == 1

    preprocessor = ExtendedStaticConfigPreprocessor({123: {"ignored": True}})
    assert preprocessor.generate_static_configs() == {}
    forced_bad_shape = ExtendedStaticConfigPreprocessor({"ODD": {"_generation": 2}})
    forced_bad_shape.device_centric_processor.is_device_centric_format = lambda raw: False
    with pytest.raises(ValueError, match="DEVICE_CENTRIC_CONFIG Gen2 shape is required"):
        forced_bad_shape.generate_static_configs()

    validator = StaticConfigValidator()
    warning_only = validator.validate_all_configs({"PLAIN": {"name": "Plain", "_features": {"is_dynamic": False, "is_versioned": True, "has_positioning": False, "version": "V1"}, "platforms": {}}})
    assert warning_only.valid is True
    assert "没有发现动态设备配置" in warning_only.warnings

    static_resolver = StaticDeviceResolver({})
    assert static_resolver._check_static_condition({}, {}) is False
    assert static_resolver._check_static_condition({"type": ["ignored"], "P1": [2]}, {"P1": {"val": 2}}) is True
    assert static_resolver._check_static_condition({"type": "expression", "field": "P1", "evaluation_method": "bitwise_and", "mask": 0xFF, "shift": 4, "value": 1}, {"P1": {"val": 0x10}}) is True
    assert static_resolver._check_static_condition({"type": "expression", "field": "P1"}, {"P1": {"val": 7}}) is False
    assert static_resolver._check_static_condition({"type": "expression", "field": "P1", "value": 1}, {"P1": {}}) is False
    assert static_resolver._check_static_condition({"type": "expression", "field": "P1"}, {"P1": {"type": "ready"}}) is False
