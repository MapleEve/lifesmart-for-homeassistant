"""Audits for Gen2 typed factory identity and helper naming contracts."""

from custom_components.lifesmart_iot.core.config.device_specs import DEVICE_SPECS_DATA
from custom_components.lifesmart_iot.tests.utils import typed_factories


HELPER_EXPECTATIONS = {
    typed_factories.create_quantum_light_devices: {
        "devtypes": {"OD_WE_QUAN"},
        "category": "light",
    },
    typed_factories.create_gas_sensor_devices: {
        "devtypes": {"SL_SC_CP"},
        "category": "sensor",
    },
    typed_factories.create_specialized_sensor_devices: {
        "devtypes": {"SL_SC_CQ"},
        "category": "sensor",
    },
}


def test_gen2_factory_keys_match_returned_devtype_or_explicit_alias():
    """Factory keys must not claim nonexistent or different production devtypes."""
    for factory_key, factory in typed_factories.GEN2_DEVICE_FACTORIES.items():
        device = factory()
        returned_devtype = device["devtype"]
        alias_of = typed_factories.GEN2_FACTORY_ALIASES.get(factory_key)

        assert factory_key in DEVICE_SPECS_DATA
        assert returned_devtype in DEVICE_SPECS_DATA

        if alias_of is None:
            assert returned_devtype == factory_key
        else:
            assert alias_of in DEVICE_SPECS_DATA
            assert returned_devtype == alias_of


def test_gen2_factory_alias_metadata_only_uses_existing_factories_and_specs():
    """Alias metadata is explicit and cannot point at synthetic devtypes."""
    for alias_key, target_devtype in typed_factories.GEN2_FACTORY_ALIASES.items():
        assert alias_key in typed_factories.GEN2_DEVICE_FACTORIES
        assert alias_key in DEVICE_SPECS_DATA
        assert target_devtype in DEVICE_SPECS_DATA


def test_named_helper_devices_match_helper_category_and_devtype():
    """High-risk helper names must exercise the device type they advertise."""
    for helper, expected in HELPER_EXPECTATIONS.items():
        devices = helper()
        assert devices
        returned_devtypes = {device["devtype"] for device in devices}
        assert returned_devtypes == expected["devtypes"]

        for devtype in returned_devtypes:
            spec = DEVICE_SPECS_DATA[devtype]
            assert spec["category"] == expected["category"]
