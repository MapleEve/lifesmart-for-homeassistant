"""Batch2 real-behavior coverage for special/static config helpers."""

from __future__ import annotations

from custom_components.lifesmart.core.config.special_device_handler import (
    CamDeviceResolver,
    DynColorProcessor,
    DynamicDeviceResolver,
    SpecialDeviceHandler,
    SpecialDeviceInfo,
    SpecialDeviceType,
    VersionedDeviceResolver,
    classify_device_type,
    create_special_device_handler,
    is_special_device,
)
from custom_components.lifesmart.core.config.static_config_validator import (
    StaticConfigValidator,
    ValidationResult,
)


def test_dynamic_resolver_known_explicit_and_inferred_modes():
    resolver = DynamicDeviceResolver()
    known_spec = {
        "switch_mode": {
            "platforms": {"switch": {"P1": {"data_type": "binary_switch"}}}
        },
        "climate_mode": {"platforms": {"climate": {"T": {"data_type": "temperature"}}}},
    }
    assert resolver.is_dynamic_device("SL_P", {}) is True
    assert resolver.is_dynamic_device("CUSTOM", {"dynamic": True}) is True
    assert resolver.is_dynamic_device("CUSTOM", {"climate_mode": {}}) is True
    assert resolver.is_dynamic_device("CUSTOM", {"name": "ordinary"}) is False

    resolved = resolver.resolve_dynamic_config("SL_P", known_spec, "climate_mode")
    assert resolved["resolved_mode"] == "climate_mode"
    assert resolved["available_modes"] == ["switch_mode", "sensor_mode", "climate_mode"]
    assert resolved["platforms"]["climate"]["T"]["data_type"] == "temperature"
    assert resolver.resolve_dynamic_config("SL_P", known_spec, "missing") == known_spec

    metadata = resolver.get_dynamic_metadata(
        "CUSTOM", {"name": "Runtime Panel", "free_mode": {}, "sensor_mode": {}}
    )
    assert metadata == {
        "name": "Runtime Panel",
        "modes": ["free_mode", "sensor_mode"],
        "default_mode": "free_mode",
    }


def test_versioned_resolver_requires_explicit_supported_version_and_preserves_base():
    resolver = VersionedDeviceResolver()
    versioned_spec = {
        "name": "Versioned Light",
        "manufacturer": "LifeSmart",
        "versioned": True,
        "version_modes": {
            "v1": {"platforms": {"light": {"L1": {"data_type": "dimmer_light"}}}},
            "V2": {"platforms": {"light": {"L2": {"data_type": "rgbw_light"}}}},
        },
    }
    assert resolver.is_versioned_device("SL_SW_DM1", {}) is True
    assert resolver.is_versioned_device("CUSTOM", versioned_spec) is True
    assert resolver.is_versioned_device("CUSTOM", {"version_modes": {"V1": {}}}) is True
    assert resolver.resolve_version_config("CUSTOM", versioned_spec) is None
    assert resolver.resolve_version_config("CUSTOM", versioned_spec, "v3") is None

    resolved = resolver.resolve_version_config("CUSTOM", versioned_spec, "V1")
    assert resolved["resolved_version"] == "v1"
    assert resolved["available_versions"] == ["v1", "V2"]
    assert resolved["manufacturer"] == "LifeSmart"
    assert "version_modes" not in resolved

    assert resolver.resolve_version_config("CUSTOM", {"name": "Plain"}) == {
        "name": "Plain"
    }
    assert resolver.get_version_metadata("CUSTOM", versioned_spec)["versions"] == [
        "v1",
        "V2",
    ]


def test_cam_and_dyn_processors_resolve_models_and_capabilities():
    cam = CamDeviceResolver()
    assert cam.is_cam_device("cam", {}) is True
    assert cam.is_cam_device("LSICAMEZ2", {}) is True
    assert cam.is_cam_device("CUSTOM", {"name": "camera motion_detection"}) is True
    assert cam.is_cam_device("CUSTOM", {"name": "sensor"}) is False

    spec = {"name": "Camera shell"}
    resolved_by_rt = cam.resolve_cam_model("cam", spec, "LSICAMEZ1")
    assert resolved_by_rt["resolved_model"] == "LSICAMEZ1"
    assert "two_way_audio" in resolved_by_rt["features"]
    resolved_by_type = cam.resolve_cam_model("LSLKCAMV1", spec)
    assert resolved_by_type["model_name"] == "LifeSmart 灵看摄像头 V1"
    generic = cam.resolve_cam_model("cam", spec)
    assert generic["resolved_model"] == "generic_cam"
    assert cam.get_cam_metadata("unknown", spec)["is_generic"] is True

    dyn = DynColorProcessor()
    dyn_spec = {
        "light": {
            "DYN": {
                "description": "Dynamic",
                "detailed_description": "DYN 动态色彩",
                "data_type": "dynamic_effect",
            },
            "RGB": {"description": "RGB", "data_type": "rgbw_light"},
        },
        "sensor": {"L": {"data_type": "illuminance"}},
    }
    assert dyn.has_dyn_color_support("SL_CT_RGBW", dyn_spec) is True
    capabilities = dyn.extract_dyn_capabilities("SL_CT_RGBW", dyn_spec)
    assert capabilities["supports_dyn"] is True
    assert capabilities["dyn_io_ports"] == [
        {"platform": "light", "io_port": "DYN", "description": "Dynamic"}
    ]
    assert dyn.get_dyn_metadata("SL_CT_RGBW", dyn_spec) == {
        "dyn_support_level": "full",
        "dyn_io_count": 1,
        "platforms_with_dyn": ["light"],
    }
    assert dyn.has_dyn_color_support("PLAIN", {"light": {"L1": {}}}) is False


def test_special_device_handler_classifies_processes_validates_and_tracks_stats():
    handler = SpecialDeviceHandler()
    dynamic_info = handler.classify_device("SL_P", {})
    version_info = handler.classify_device("CUSTOM_V", {"version_modes": {"V1": {}}})
    cam_info = handler.classify_device("LSCAMV1", {})
    dyn_info = handler.classify_device(
        "DYN_DEVICE",
        {"light": {"DYN": {"detailed_description": "dyn", "description": "D"}}},
    )
    standard_info = handler.classify_device("PLAIN", {"name": "Plain Device"})

    assert dynamic_info.special_type is SpecialDeviceType.DYNAMIC
    assert version_info.special_type is SpecialDeviceType.VERSIONED
    assert cam_info.special_type is SpecialDeviceType.CAM
    assert dyn_info.special_type is SpecialDeviceType.DYN_COLOR
    assert standard_info.special_type is SpecialDeviceType.STANDARD

    processed_dynamic = handler.process_special_device(
        dynamic_info,
        {"switch_mode": {"platforms": {"switch": {}}}},
        runtime_mode="switch_mode",
    )
    assert processed_dynamic.resolved_config["resolved_mode"] == "switch_mode"

    processed_version = handler.process_special_device(
        version_info,
        {"version_modes": {"V1": {"platforms": {"switch": {}}}}},
        target_version="V1",
    )
    assert processed_version.resolved_config["resolved_version"] == "V1"

    failed_version = handler.process_special_device(
        SpecialDeviceInfo(
            "CUSTOM_V", SpecialDeviceType.VERSIONED, {"versions": ["V1"]}
        ),
        {"version_modes": {"V1": {}}},
    )
    assert failed_version.resolved_config is None
    assert "解析失败" in failed_version.processing_notes[-1]

    processed_cam = handler.process_special_device(cam_info, {}, dev_rt="LSICAMGOS1")
    assert processed_cam.resolved_config["resolved_model"] == "LSICAMGOS1"
    processed_dyn = handler.process_special_device(
        dyn_info,
        {"light": {"DYN": {"detailed_description": "dyn", "description": "D"}}},
    )
    assert processed_dyn.resolved_config["dyn_capabilities"]["supports_dyn"] is True
    processed_standard = handler.process_special_device(
        standard_info, {"name": "Plain"}
    )
    assert processed_standard.resolved_config == {"name": "Plain"}

    def raise_boom(*args, **kwargs):
        raise ValueError("boom")

    original_dynamic_resolver = handler.dynamic_resolver
    handler.dynamic_resolver = type(
        "BrokenResolver",
        (),
        {"resolve_dynamic_config": raise_boom},
    )()
    broken = handler.process_special_device(
        SpecialDeviceInfo(
            "BROKEN", SpecialDeviceType.DYNAMIC, {"modes": ["switch_mode"]}
        ),
        {"switch_mode": None},
    )
    handler.dynamic_resolver = original_dynamic_resolver
    assert broken.resolved_config == {"switch_mode": None}
    assert broken.processing_notes[-1].startswith("处理失败:")

    assert handler.validate_special_device(
        SpecialDeviceInfo("DYN", SpecialDeviceType.DYN_COLOR, {"dyn_io_count": 0})
    ) == ["DYN颜色设备未找到支持动态颜色的IO口"]
    assert handler.validate_special_device(
        SpecialDeviceInfo("CAM", SpecialDeviceType.CAM, {"is_generic": True})
    ) == ["CAM设备使用通用配置，可能功能受限"]
    assert handler.validate_special_device(
        SpecialDeviceInfo("DYN", SpecialDeviceType.DYNAMIC, {"modes": []})
    ) == ["动态设备缺少工作模式定义"]
    assert handler.validate_special_device(
        SpecialDeviceInfo("VER", SpecialDeviceType.VERSIONED, {"versions": []})
    ) == ["版本设备缺少版本列表"]

    stats = handler.get_handler_stats()
    assert stats["processed_devices"] == 5
    assert handler.get_supported_special_types() == [
        "dynamic",
        "versioned",
        "cam",
        "dyn_color",
        "standard",
    ]
    handler.reset_stats()
    assert all(value == 0 for value in handler.get_handler_stats().values())
    assert isinstance(create_special_device_handler(), SpecialDeviceHandler)
    assert classify_device_type("SL_P", {}).special_type is SpecialDeviceType.DYNAMIC
    assert is_special_device("PLAIN", {"name": "Plain"}) is False


def valid_static_config(**overrides):
    config = {
        "name": "Valid Device",
        "_features": {
            "is_dynamic": False,
            "is_versioned": False,
            "has_positioning": False,
        },
        "platforms": {
            "switch": {
                "P1": {
                    "description": "Relay",
                    "data_type": "binary_switch",
                    "rw": "RW",
                }
            }
        },
    }
    config.update(overrides)
    return config


def test_static_validator_valid_invalid_and_report_paths():
    validator = StaticConfigValidator()
    configs = {
        "GOOD": valid_static_config(),
        "BAD": {
            "name": " ",
            "_features": {
                "is_dynamic": True,
                "is_versioned": True,
                "has_positioning": False,
                "cover_type": "diagonal",
                "light_type": "laser",
                "virtual_subdevice_type": "bitmask",
            },
            "platforms": {
                "alien": {"X": {"data_type": "mystery", "rw": "BAD"}},
                "sensor": {"S1": "not-a-dict"},
            },
            "_mode_configs": {
                "weird_mode": {
                    "condition": "not-a-dict",
                    "platforms": [],
                }
            },
        },
        "MISSING": {"_features": {}, "platforms": {}},
    }

    result = validator.validate_all_configs(configs)

    assert result.valid is False
    assert result.total_devices == 3
    assert any("BAD: name 为空" in warning for warning in result.warnings)
    assert any("未知平台类型 'alien'" in warning for warning in result.warnings)
    assert any("未知数据类型 'mystery'" in warning for warning in result.warnings)
    assert any(
        "标记为 bitmask 类型但缺少虚拟子设备" in warning for warning in result.warnings
    )
    assert any("MISSING: 缺少必需字段 'name'" in error for error in result.errors)
    assert any("无效的 cover_type 'diagonal'" in error for error in result.errors)
    assert any("无效的 light_type 'laser'" in error for error in result.errors)
    assert any("无效的 rw 值 'BAD'" in error for error in result.errors)
    assert any("condition 必须是字典" in error for error in result.errors)
    assert any("platforms 必须是字典" in error for error in result.errors)
    assert str(result).startswith("❌ 验证失败")

    report = validator.generate_validation_report(result)
    assert "静态配置验证报告" in report
    assert "🔥 错误详情:" in report
    assert "🛠️  请修复上述问题后重新验证。" in report

    success = ValidationResult(True, [], [], 1)
    assert str(success) == "✅ 验证通过 (1 个设备)"
    assert "🎉 所有配置已准备就绪" in validator.generate_validation_report(success)


def test_static_validator_mode_resolution_and_condition_edges():
    validator = StaticConfigValidator()
    static_config = valid_static_config(
        _features={
            "is_dynamic": True,
            "is_versioned": True,
            "has_positioning": False,
            "default_mode": "switch_mode",
            "version": "V2",
            "cover_type": "positional",
            "light_type": "rgbw",
            "virtual_subdevice_type": "bitmask",
        },
        platforms={
            "binary_sensor": {
                "P1_bit0": {
                    "description": "Bit0",
                    "data_type": "binary_sensor",
                    "rw": "R",
                }
            },
            "number": {
                "P2": {
                    "description": "Threshold",
                    "data_type": "power_threshold",
                    "rw": "W",
                }
            },
        },
        _mode_configs={
            "switch_mode": {
                "condition": {"P1": [1]},
                "platforms": {"switch": {"P1": {}}},
            },
            "sensor_mode": {
                "condition": {"P1": [0]},
                "platforms": {"sensor": {"P1": {}}},
            },
        },
    )

    errors, warnings = validator._validate_device_config("SL_P_V2", static_config)
    assert errors == []
    assert not any("版本化设备建议" in warning for warning in warnings)

    ok, resolution_errors = validator.validate_device_resolution(
        {"P1": {"val": 1}, "P1_bit0": {"val": 0}, "P2": {"val": 10}},
        static_config,
    )
    assert ok is True
    assert resolution_errors == []

    ok, resolution_errors = validator.validate_device_resolution(
        {"P1": {"val": 9}, "P1_bit0": {"val": 0}},
        static_config,
    )
    assert ok is False
    assert "配置中的IO口 P2 在设备数据中不存在" in resolution_errors
    assert "设备数据不匹配任何动态模式条件" in resolution_errors

    duplicated_modes = dict(static_config)
    duplicated_modes["_mode_configs"] = {
        "mode_a": {"condition": {}, "platforms": {"switch": {}}},
        "mode_b": {"condition": {}, "platforms": {"sensor": {}}},
    }
    ok, resolution_errors = validator.validate_device_resolution(
        {"P1_bit0": {"val": 0}, "P2": {"val": 10}}, duplicated_modes
    )
    assert ok is False
    assert "设备数据匹配多个模式: ['mode_a', 'mode_b']" in resolution_errors

    assert validator._check_mode_condition({}, {}) is True
    assert validator._check_mode_condition({"P1": [1]}, {"P1": {"val": 2}}) is False


def test_static_validator_empty_dynamic_modes_and_missing_required_fields():
    validator = StaticConfigValidator()
    result = validator.validate_all_configs(
        {
            "EMPTY_DYNAMIC": {
                "name": "Empty Dynamic",
                "_features": {
                    "is_dynamic": True,
                    "is_versioned": False,
                    "has_positioning": False,
                },
                "platforms": {"switch": {}},
                "_mode_configs": {},
            },
            "NO_FIELDS": {},
        }
    )

    assert result.valid is False
    assert any("动态设备缺少模式配置" in error for error in result.errors)
    assert any("NO_FIELDS: 缺少必需字段 'name'" in error for error in result.errors)
    assert any(
        "NO_FIELDS: 缺少必需字段 '_features'" in error for error in result.errors
    )
    assert any(
        "NO_FIELDS: 缺少必需字段 'platforms'" in error for error in result.errors
    )
    assert any("没有发现版本化设备配置" in warning for warning in result.warnings)
