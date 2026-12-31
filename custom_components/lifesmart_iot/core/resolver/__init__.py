"""Native Gen2 static resolver package exports."""

from typing import Any, Dict, Optional

from ..config.device_specs import DEVICE_SPECS_DATA, TEST_DEVICE_SPECS_DATA
from ..config.extended_static_config_preprocessor import (
    ExtendedStaticConfigPreprocessor,
)
from ..config.static_config_validator import StaticConfigValidator
from .static_device_resolver import (
    DeviceConfig,
    ResolutionResult,
    ResolutionStatus,
    StaticDeviceResolver,
)
from .cotp_resolver import (
    COTP_DEVTYPE,
    COTP_MODEL_KEY_MAP,
    build_cotp_device_spec,
    extract_cotp_model_key,
    is_cotp_devtype,
    parse_cotp_io_key,
)
from .zigbee_resolver import (
    build_zigbee_device_spec,
    is_zigbee_devtype,
    parse_zigbee_devtype,
    parse_zigbee_io_key,
)


_global_device_resolver: Optional[StaticDeviceResolver] = None


def _build_static_resolver_from_data(
    device_data: Dict[str, Any],
    *,
    validate: bool = True,
) -> StaticDeviceResolver:
    """Build a resolver from an explicit Gen2 specs mapping."""
    preprocessor = ExtendedStaticConfigPreprocessor(device_data)
    static_configs = preprocessor.generate_static_configs()

    if validate:
        validation_result = StaticConfigValidator().validate_all_configs(static_configs)
        if not validation_result.valid:
            raise RuntimeError(
                "Gen2 static configuration validation failed: "
                f"{validation_result.errors}"
            )

    return StaticDeviceResolver(static_configs)


def _build_static_resolver() -> StaticDeviceResolver:
    """Build the production resolver from the production strict corpus export.

    Production startup skips re-running StaticConfigValidator over the immutable
    DEVICE_SPECS_DATA; CI enforces full StaticConfigValidator coverage in
    tests/unit/test_spec_sections.py.
    """
    return _build_static_resolver_from_data(DEVICE_SPECS_DATA, validate=False)


def build_test_static_resolver_from_raw_data() -> StaticDeviceResolver:
    """Test/audit-only resolver over TEST_DEVICE_SPECS_DATA.

    Production runtime must use get_device_resolver(), which consumes
    DEVICE_SPECS_DATA. This explicit helper preserves the raw/test path for
    tests that intentionally need VIRTUAL_TEST/lowercase corpus assertions.
    """
    return _build_static_resolver_from_data(TEST_DEVICE_SPECS_DATA)


def get_device_resolver() -> StaticDeviceResolver:
    global _global_device_resolver
    if _global_device_resolver is None:
        _global_device_resolver = _build_static_resolver()
    return _global_device_resolver


__all__ = [
    "COTP_DEVTYPE",
    "COTP_MODEL_KEY_MAP",
    "DeviceConfig",
    "ResolutionResult",
    "ResolutionStatus",
    "StaticDeviceResolver",
    "build_cotp_device_spec",
    "build_zigbee_device_spec",
    "extract_cotp_model_key",
    "get_device_resolver",
    "build_test_static_resolver_from_raw_data",
    "is_cotp_devtype",
    "is_zigbee_devtype",
    "parse_cotp_io_key",
    "parse_zigbee_devtype",
    "parse_zigbee_io_key",
]
