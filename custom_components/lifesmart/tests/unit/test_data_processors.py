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
from custom_components.lifesmart.core.data.processors.logic_processors import (
    get_processor_registry,
    process_io_data,
)

V_FIELD_CONFIG = {"processor_type": "v_field"}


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

    assert (
        processor.extract_data_value(
            "unlock_method",
            15 << 12,
            0,
            EVTLO_DATA_CONFIG["unlock_method"],
        )
        == UNLOCK_METHOD[15]
    )
    assert (
        processor.extract_data_value(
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
        )
        == "未知(3)"
    )
    assert (
        processor.extract_data_value(
            "unsupported",
            0,
            0,
            {"extraction_logic": "not_supported"},
        )
        is None
    )
    assert (
        processor.extract_data_value(
            "user_id",
            0xABC,
            0,
            {
                "extraction_logic": "bit_range",
                "extraction_params": {"start_bit": 0, "end_bit": 11},
            },
        )
        == 0xABC
    )


def test_evtlo_subdevice_generation_preserves_runtime_metadata():
    """Generated EVTLO virtual subdevices should preserve extraction metadata."""
    subdevices = EVTLODataProcessor().generate_evtlo_subdevices("LOCK_EVT")

    assert set(subdevices) == {f"LOCK_EVT_{data_key}" for data_key in EVTLO_DATA_CONFIG}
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


# ================= v_field 处理器 =================
# 出处：规格基线《LifeSmart 智慧设备规格属性说明》附录 3.5.1「如何判断IO实际值是否
# 需要手动转换？」伪代码：IO.v 存在不需要手动转换；不存在时
# IO.v = getIoFriendVal(IO_TYPE, IO_VAL)；if (not IO.v) then IO.v = IO_VAL。
# getIoFriendVal 按附录 Java 样例（PDF 中另编号 3.4.2「如何转换IO的实际值」）。


def test_v_field_processor_is_registered_and_uses_raw_io_dict():
    """v_field is a registered processor that receives the whole IO dict."""
    processor = get_processor_registry().get_processor("v_field")

    assert processor is not None
    assert processor.get_processor_type() == "v_field"
    assert processor.use_raw_data is True


def test_v_field_prefers_v_when_present():
    """附录 3.5.1：IO 数据存在实际值 IO.v 字段信息，不需要手动转换。"""
    assert process_io_data(V_FIELD_CONFIG, {"type": 136, "val": 250, "v": 25.5}) == 25.5
    # 推论（编排层）：附录伪代码为 Lua 式写法，只有 nil 为假，v=0 算存在
    assert process_io_data(V_FIELD_CONFIG, {"v": 0, "val": 3}) == 0.0


def test_v_field_converts_val_by_appendix_when_v_missing():
    """附录 3.5.1：缺 v 时 IO.v = getIoFriendVal(IO_TYPE, IO_VAL)。"""
    # 附录示例：getIoFriendVal(136, 250) // 返回 25.00
    assert process_io_data(V_FIELD_CONFIG, {"type": 136, "val": 250}) == 25.0
    # 附录 V_485_P 示例：TVOC {type:10, val:23, v:0.23}
    assert process_io_data(V_FIELD_CONFIG, {"type": 10, "val": 23}) == 0.23


def test_v_field_falls_back_to_val_when_conversion_is_invalid_or_impossible():
    """附录 3.5.1：getIoFriendVal 返回非法值时 IO.v = IO_VAL。"""
    # 附录：if (ioType == 0x1E) return null; → 回退 val
    assert process_io_data(V_FIELD_CONFIG, {"type": 0x1E, "val": 42}) == 42

    # PM 定法：缺 type 视为无法换算，直接取 val（不做精度换算与符号处理）
    assert process_io_data(V_FIELD_CONFIG, {"val": 42}) == 42
    assert process_io_data(V_FIELD_CONFIG, {"val": 40000}) == 40000
    assert process_io_data(V_FIELD_CONFIG, {"val": 3000}) == 3000

    # PM 定法：val 为浮点或非整数、type 不是 int 时视为无法换算，直接取 val
    assert process_io_data(V_FIELD_CONFIG, {"type": 136, "val": 25.5}) == 25.5
    assert process_io_data(V_FIELD_CONFIG, {"type": 136, "val": "250"}) == "250"
    assert process_io_data(V_FIELD_CONFIG, {"type": "bad", "val": 7}) == 7


def test_v_field_treats_non_numeric_v_as_missing():
    """推论（编排层）：v 存在但不能转成数值时按 v 不存在处理。"""
    assert process_io_data(V_FIELD_CONFIG, {"v": "x", "val": 250, "type": 136}) == 25.0


def test_v_field_returns_none_only_without_v_and_val():
    """没有 v 也没有 IO_VAL 可回退时返回 None。"""
    assert process_io_data(V_FIELD_CONFIG, {}) is None
    assert process_io_data(V_FIELD_CONFIG, {"type": 136}) is None


def test_v_field_reads_type_from_io_dict_not_type_value_argument():
    """type 取自 IO dict 自身，不使用 process_value 的 type_value 参数。"""
    processor = get_processor_registry().get_processor("v_field")

    assert processor.process_value({"type": 136, "val": 250}, 0) == 25.0
    assert processor.process_value({"val": 42}, 136) == 42
    assert processor.process_value(250, 136) is None
