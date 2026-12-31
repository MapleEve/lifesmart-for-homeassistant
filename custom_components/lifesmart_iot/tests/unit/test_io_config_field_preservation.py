"""Regression tests for preserving raw Gen2 IO fields in typed IOConfig."""

from custom_components.lifesmart_iot.core.config.device_specs import _RAW_DEVICE_DATA
from custom_components.lifesmart_iot.core.const import (
    DEVICE_DATA_KEY,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    HUB_ID_KEY,
)
from custom_components.lifesmart_iot.core.resolver import get_device_resolver


def _device(device_type: str) -> dict:
    return {
        DEVICE_TYPE_KEY: device_type,
        DEVICE_ID_KEY: f"test-{device_type}",
        HUB_ID_KEY: "test-agt",
        DEVICE_DATA_KEY: {},
    }


def _raw_io(device_type: str, platform: str, io_key: str) -> dict:
    return _RAW_DEVICE_DATA[device_type]["platforms"][platform]["io_configs"][io_key]


def _resolved_io(resolver, device_type: str, platform: str, io_key: str):
    result = resolver.resolve_device_config(_device(device_type))
    assert result.success, result.error_message
    assert result.device_config is not None
    platform_config = result.device_config.get_platform_config(platform)
    assert platform_config is not None
    return platform_config[io_key]


def _assert_io_fields_preserved(resolver) -> None:
    rw_processor_raw = _raw_io("SL_SC_G", "binary_sensor", "G")
    rw_processor_io = _resolved_io(resolver, "SL_SC_G", "binary_sensor", "G")
    assert rw_processor_io["rw"] == rw_processor_raw["rw"]
    assert rw_processor_io["processor_type"] == rw_processor_raw["processor_type"]

    range_raw = _raw_io("SL_SF_RC", "light", "dark")
    range_io = _resolved_io(resolver, "SL_SF_RC", "light", "dark")
    assert range_io["range"] == range_raw["range"]

    # p48：噪音校正值沿用 min/max 别名
    min_max_raw = _raw_io("SL_SC_CN", "number", "P4")
    min_max_io = _resolved_io(resolver, "SL_SC_CN", "number", "P4")
    assert min_max_io["min"] == min_max_raw["min"]
    assert min_max_io["max"] == min_max_raw["max"]
    assert min_max_io["step"] == min_max_raw["step"]
    assert min_max_io["mode"] == min_max_raw["mode"]
    assert min_max_io["processor_type"] == min_max_raw["processor_type"]

    min_value_raw = _raw_io("SL_P_RM", "number", "P2_lock_time")
    min_value_io = _resolved_io(resolver, "SL_P_RM", "number", "P2_lock_time")
    assert min_value_io["min_value"] == min_value_raw["min_value"]
    assert min_value_io["max_value"] == min_value_raw["max_value"]
    assert min_value_io["step"] == min_value_raw["step"]
    assert min_value_io["mode"] == min_value_raw["mode"]


def test_gen2_static_resolver_preserves_raw_io_fields_in_native_config():
    """_RAW_DEVICE_DATA IO metadata must survive into native runtime IO dicts."""
    _assert_io_fields_preserved(get_device_resolver())


def test_production_binary_sensor_io_configs_declare_processor_type():
    """All production binary_sensor IO configs must declare processor_type."""
    missing = []
    for device_type, raw_spec in _RAW_DEVICE_DATA.items():
        io_configs = (
            raw_spec.get("platforms", {}).get("binary_sensor", {}).get("io_configs", {})
        )
        for io_key, io_config in io_configs.items():
            if "processor_type" not in io_config:
                missing.append((device_type, io_key, io_config.get("conversion")))

    assert missing == []
