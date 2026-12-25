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


def test_static_validator_valid_and_invalid_paths():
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

    success = ValidationResult(True, [], [], 1)
    assert str(success) == "✅ 验证通过 (1 个设备)"


def test_static_validator_versioned_dynamic_config_is_accepted():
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
