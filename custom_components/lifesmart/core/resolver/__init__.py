"""Native Gen2 static resolver package exports."""

from typing import Any, Dict, Optional

from homeassistant.exceptions import HomeAssistantError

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

DeviceData = Dict[str, Any]
MappingData = Dict[str, Any]
PlatformName = str
IOKey = str

_global_device_resolver: Optional[StaticDeviceResolver] = None


def _build_static_resolver_from_data(
    device_data: Dict[str, Any],
) -> StaticDeviceResolver:
    """Build a resolver from an explicit Gen2 specs mapping."""
    preprocessor = ExtendedStaticConfigPreprocessor(device_data)
    static_configs = preprocessor.generate_static_configs()

    validation_result = StaticConfigValidator().validate_all_configs(static_configs)
    if not validation_result.valid:
        raise RuntimeError(
            "Gen2 static configuration validation failed: "
            f"{validation_result.errors}"
        )

    return StaticDeviceResolver(static_configs)


def _build_static_resolver() -> StaticDeviceResolver:
    """Build the production resolver from the production strict corpus export."""
    return _build_static_resolver_from_data(DEVICE_SPECS_DATA)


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


def resolve_device_config(device: DeviceData) -> ResolutionResult:
    return get_device_resolver().resolve_device_config(device)


def get_platform_config(
    device: DeviceData, platform: PlatformName
) -> Optional[Dict[str, Any]]:
    result = resolve_device_config(device)
    if result.status == ResolutionStatus.ERROR:
        raise HomeAssistantError(
            result.error_message
            or f"Failed to resolve device {device.get('me', 'unknown')}"
        )
    if result.device_config:
        return result.device_config.get_platform_config(platform)
    return None


def validate_device_support(device: DeviceData, platform: PlatformName) -> bool:
    platform_config = get_platform_config(device, platform)
    return isinstance(platform_config, dict) and bool(platform_config)


__all__ = [
    "DeviceConfig",
    "ResolutionResult",
    "ResolutionStatus",
    "StaticDeviceResolver",
    "DeviceData",
    "MappingData",
    "PlatformName",
    "IOKey",
    "get_device_resolver",
    "resolve_device_config",
    "get_platform_config",
    "validate_device_support",
    "build_test_static_resolver_from_raw_data",
]
