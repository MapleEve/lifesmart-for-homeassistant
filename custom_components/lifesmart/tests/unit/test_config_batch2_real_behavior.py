"""Batch2 real-behavior coverage for static config validator helpers."""

from __future__ import annotations

from custom_components.lifesmart.core.config.static_config_validator import (
    StaticConfigValidator,
    ValidationResult,
)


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
