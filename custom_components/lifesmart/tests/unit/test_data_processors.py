"""Unit tests for LifeSmart direct data processors."""

from custom_components.lifesmart.core.config.alm_config import ALM_BIT_CONFIG
from custom_components.lifesmart.core.config.lock_event_config import EVTLO_DATA_CONFIG
from custom_components.lifesmart.core.const import UNLOCK_METHOD
from custom_components.lifesmart.core.data.processors.data_processors import (
    ALMDataProcessor,
    EVTLODataProcessor,
    alm_data_processor,
    evtlo_data_processor,
    get_alm_subdevices,
    get_evtlo_subdevices,
    is_alm_io_port,
    is_evtlo_io_port,
    process_alm_data,
    process_evtlo_data,
)


def test_processor_module_registries_expose_expected_singletons():
    """Convenience registries should expose the concrete processor instances."""
    assert isinstance(alm_data_processor, ALMDataProcessor)
    assert isinstance(evtlo_data_processor, EVTLODataProcessor)

    assert process_alm_data(0) == alm_data_processor.process_alm_value(0)
    assert process_evtlo_data(0, 0) == evtlo_data_processor.process_evtlo_value(0, 0)


def test_alm_processor_extracts_configured_bits_and_ignores_invalid_inputs():
    """ALM processor should expose configured lock alarm bits without parsing text."""
    processor = ALMDataProcessor()
    alm_value = (1 << 0) | (1 << 4) | (1 << 11)

    results = processor.process_alm_value(alm_value)
    result_by_bit = {result.bit_position: result for result in results}

    assert set(result_by_bit) == set(ALM_BIT_CONFIG)
    assert result_by_bit[0].is_active is True
    assert result_by_bit[0].name == "error_alarm"
    assert result_by_bit[4].is_active is True
    assert result_by_bit[4].friendly_name == "低电量报警"
    assert result_by_bit[11].is_active is True
    assert result_by_bit[1].is_active is False

    single_bit = processor.process_single_bit(alm_value, 4)
    assert single_bit is not None
    assert single_bit.is_active is True
    assert single_bit.description == ALM_BIT_CONFIG[4]["description"]

    assert processor.process_single_bit(alm_value, 99) is None
    assert processor.extract_bit_value(None, 0) is False
    assert processor.extract_bit_value(alm_value, -1) is False
    assert processor.extract_bit_value("not-an-int", 0) is False
    assert process_alm_data(alm_value)[0] == results[0]
    assert is_alm_io_port("alm") is True
    assert is_alm_io_port("EVTLO") is False


def test_alm_subdevice_generation_preserves_runtime_metadata():
    """Generated ALM virtual subdevices should preserve source IO and bit metadata."""
    subdevices = ALMDataProcessor().generate_alm_subdevices("ALARM")

    assert set(subdevices) == {f"ALARM_bit{bit}" for bit in ALM_BIT_CONFIG}
    low_battery = subdevices["ALARM_bit4"]
    assert low_battery["rw"] == "R"
    assert low_battery["data_type"] == "alm_binary_sensor"
    assert low_battery["conversion"] == "alm_bit_extraction"
    assert low_battery["_is_alm_subdevice"] is True
    assert low_battery["_source_io_port"] == "ALARM"
    assert low_battery["_bit_position"] == 4
    assert low_battery["_bit_name"] == "low_battery"

    default_subdevices = get_alm_subdevices()
    assert "ALM_bit0" in default_subdevices
    assert default_subdevices["ALM_bit0"]["_source_io_port"] == "ALM"


def test_evtlo_processor_extracts_lock_status_user_method_and_dual_unlock():
    """EVTLO processor should extract concrete lock event values from val/type."""
    processor = EVTLODataProcessor()
    user_id = 0x123
    method_code = 3
    val = (0x0001 << 16) | (method_code << 12) | user_id
    type_val = 1

    results = processor.process_evtlo_value(val, type_val)
    result_by_key = {result.data_key: result for result in results}

    assert set(result_by_key) == set(EVTLO_DATA_CONFIG)
    assert result_by_key["lock_status"].value is True
    assert result_by_key["lock_status"].platform == "lock"
    assert result_by_key["user_id"].value == user_id
    assert result_by_key["unlock_method"].value == UNLOCK_METHOD[method_code]
    assert result_by_key["dual_unlock"].value is True

    closed_single_unlock = {
        result.data_key: result
        for result in processor.process_evtlo_value(method_code << 12, 0)
    }
    assert closed_single_unlock["lock_status"].value is False
    assert closed_single_unlock["dual_unlock"].value is False

    assert process_evtlo_data(val, type_val)[0] == results[0]
    assert is_evtlo_io_port("evtlo") is True
    assert is_evtlo_io_port("ALM") is False


def test_evtlo_processor_handles_unknown_mapping_and_missing_logic():
    """Unknown EVTLO mapping codes and unsupported logic stay deterministic."""
    processor = EVTLODataProcessor()

    assert processor.extract_data_value(
        "unlock_method",
        15 << 12,
        0,
        EVTLO_DATA_CONFIG["unlock_method"],
    ) == UNLOCK_METHOD[15]
    assert processor.extract_data_value(
        "unknown_mapped_value",
        3,
        0,
        {
            "extraction_logic": "bit_range_mapped",
            "extraction_params": {
                "start_bit": 0,
                "end_bit": 3,
                "mapping": {1: "Known"},
            },
        },
    ) == "未知(3)"
    assert processor.extract_data_value(
        "unsupported",
        0,
        0,
        {"extraction_logic": "not_supported"},
    ) is None
    assert processor.extract_data_value(
        "user_id",
        0xABC,
        0,
        {
            "extraction_logic": "bit_range",
            "extraction_params": {"start_bit": 0, "end_bit": 11},
        },
    ) == 0xABC


def test_evtlo_subdevice_generation_preserves_runtime_metadata():
    """Generated EVTLO virtual subdevices should preserve extraction metadata."""
    subdevices = EVTLODataProcessor().generate_evtlo_subdevices("LOCK_EVT")

    assert set(subdevices) == {
        f"LOCK_EVT_{data_key}" for data_key in EVTLO_DATA_CONFIG
    }
    unlock_method = subdevices["LOCK_EVT_unlock_method"]
    assert unlock_method["rw"] == "R"
    assert unlock_method["data_type"] == "evtlo_sensor"
    assert unlock_method["conversion"] == "evtlo_data_extraction"
    assert unlock_method["_is_evtlo_subdevice"] is True
    assert unlock_method["_source_io_port"] == "LOCK_EVT"
    assert unlock_method["_data_key"] == "unlock_method"
    assert unlock_method["_platform"] == "sensor"
    assert unlock_method["_extraction_logic"] == "bit_range_mapped"
    assert unlock_method["_extraction_params"]["mapping"] == UNLOCK_METHOD

    default_subdevices = get_evtlo_subdevices()
    assert "EVTLO_lock_status" in default_subdevices
    assert default_subdevices["EVTLO_lock_status"]["_source_io_port"] == "EVTLO"
