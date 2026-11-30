"""Strict Gen2 version selection regression tests."""

from custom_components.lifesmart.core.config.third_party_mapping import (
    get_third_party_device_info,
    get_versioned_device_info,
)
from custom_components.lifesmart.core.resolver.static_device_resolver import (
    ResolutionStatus,
    StaticDeviceResolver,
)


STATIC_CONFIGS = {
    "SL_STRICT": {
        "name": "Strict version test device",
        "_features": {"is_versioned": True, "version_required": True},
        "platforms": {},
        "_version_configs": {
            "V1": {
                "name": "Strict V1",
                "platforms": {"switch": {"P1": {}}},
                "model": "SL_STRICT_V1",
            },
            "V2": {
                "name": "Strict V2",
                "platforms": {"light": {"L1": {}}},
                "model": "SL_STRICT_V2",
            },
        },
    }
}


def test_third_party_mapping_requires_exact_version_key():
    assert get_third_party_device_info("V_AIR_P", "0.0.0.1") is not None
    assert get_third_party_device_info("V_AIR_P", "missing-version") is None
    assert get_versioned_device_info("SL_SW_DM1", "V1") is not None
    assert get_versioned_device_info("SL_SW_DM1", "missing-version") is None


def test_static_device_resolver_requires_explicit_supported_version():
    resolver = StaticDeviceResolver(STATIC_CONFIGS)

    missing = resolver.resolve_device_config({"devtype": "SL_STRICT", "data": {}})
    assert missing.status is ResolutionStatus.ERROR
    assert "Missing explicit version evidence" in missing.error_message

    unsupported = resolver.resolve_device_config(
        {"devtype": "SL_STRICT", "version": "V9", "data": {}}
    )
    assert unsupported.status is ResolutionStatus.ERROR
    assert "No strict configuration found" in unsupported.error_message

    resolved = resolver.resolve_device_config(
        {"devtype": "SL_STRICT", "fullCls": "whatever.SL_STRICT_V2", "data": {}}
    )
    assert resolved.status is ResolutionStatus.SUCCESS
    assert resolved.device_config.name == "Strict V2"
    assert resolved.device_config.platforms == {"light": {"L1": {}}}
    assert resolved.device_config.device_mode == "V2"
