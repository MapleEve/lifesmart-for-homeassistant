"""Unit tests for LifeSmart direct data processors."""

import pytest

from custom_components.lifesmart.core.config.alm_config import ALM_BIT_CONFIG
from custom_components.lifesmart.core.config.lock_event_config import EVTLO_DATA_CONFIG
from custom_components.lifesmart.core.const import UNLOCK_METHOD
from custom_components.lifesmart.core.data.processors.data_processors import (
    ALMDataProcessor,
    EVTLODataProcessor,
    alm_data_processor,
    evtlo_data_processor,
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
GATED_CONFIG = {"processor_type": "type_bit_0_gated_value"}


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


def test_type_bit_0_gated_value_is_registered():
    """type_bit_0_gated_value 已注册，且不读取整份 IO dict。"""
    processor = get_processor_registry().get_processor("type_bit_0_gated_value")

    assert processor is not None
    assert processor.get_processor_type() == "type_bit_0_gated_value"
    assert getattr(processor, "use_raw_data", False) is False


def test_type_bit_0_gated_value_returns_val_for_odd_type():
    """p17 SL_SC_BB_V2 P1：type%2==1 时 val 才有效（1 单击、2 双击、255 长按）。"""
    assert process_io_data(GATED_CONFIG, {"type": 1, "val": 1}) == 1
    assert process_io_data(GATED_CONFIG, {"type": 129, "val": 2}) == 2
    assert process_io_data(GATED_CONFIG, {"type": 129, "val": 255}) == 255


def test_type_bit_0_gated_value_returns_none_for_even_type():
    """p17 SL_SC_BB_V2 P1：type%2==0 表示按键事件消失，val 无效。"""
    assert process_io_data(GATED_CONFIG, {"type": 0, "val": 1}) is None
    assert process_io_data(GATED_CONFIG, {"type": 128, "val": 255}) is None
    assert process_io_data(GATED_CONFIG, {"val": 1}) is None


def test_type_bit_0_gated_value_returns_none_for_bool_or_non_int_type():
    """type 不是 int（含 bool）时不放行 val。"""
    processor = get_processor_registry().get_processor("type_bit_0_gated_value")

    assert processor.process_value(1, True) is None
    assert processor.process_value(1, 1.0) is None
    assert processor.process_value(1, "1") is None
    assert processor.process_value(1, None) is None
    assert processor.process_value(1, 1) == 1


# 规格书第 86 页：type 的 bit6-1 为 001111 是「无效数据，用来表示异常」，VAL 长度为 0
INVALID_TYPES = (0x1E, 0x1F, 0x9E, 0x9F)


@pytest.mark.parametrize("io_type", [*INVALID_TYPES, "0x1E"])
@pytest.mark.parametrize(
    "processor_type",
    [
        "v_field",
        "friendly_value",
        "ieee754_or_friendly",
        "val_div_10",
        "val_div_1000",
        "direct_value",
        "type_bit_0_switch",
        "type_bit_0_gated_value",
        "motion_sensor",
        "security_alarm",
        "water_leak_sensor",
        "door_window_sensor",
        "dooya_cover_position",
    ],
)
def test_invalid_data_type_has_no_value_or_state(processor_type, io_type):
    """第 86 页：无效数据的 val 与开关位都没有意义，数值和开关状态都未知。"""
    config = {"processor_type": processor_type}

    assert process_io_data(config, {"type": io_type, "val": 42}) is None


@pytest.mark.parametrize(
    "processor_type",
    ["v_field", "friendly_value", "ieee754_or_friendly", "val_div_10", "val_div_1000"],
)
def test_invalid_data_type_still_uses_v(processor_type):
    """第 87 页：IO 数据存在实际值 v 时不需要转换，与 type 无关。"""
    config = {"processor_type": processor_type}

    assert process_io_data(config, {"type": 0x1E, "val": 42, "v": 5.5}) == 5.5


@pytest.mark.parametrize(
    ("io_type", "expected"),
    [
        ("0x80", False),
        ("0x81", True),
        ("0X81", True),
        ("128", False),
        ("129", True),
        (128, False),
        (129, True),
        # 开关只由 type 的奇偶决定；没有可用的 type 时未知，不能当作关闭
        ("bad", None),
        ("", None),
        (None, None),
        (True, None),
    ],
)
def test_switch_state_accepts_string_type(io_type, expected):
    """云端返回过 "0x80" 这样的字符串 type（issue #43），归一后再判断奇偶。"""
    config = {"processor_type": "type_bit_0_switch"}

    assert process_io_data(config, {"type": io_type, "val": 0}) is expected


def test_string_type_is_normalized_for_value_conversion_without_mutation():
    """字符串 type 参与附录换算，且不改动传入的数据；无法解析时按缺 type 处理。"""
    raw = {"type": "0x88", "val": 250}

    assert process_io_data(V_FIELD_CONFIG, raw) == 25.0
    assert raw == {"type": "0x88", "val": 250}
    assert process_io_data(V_FIELD_CONFIG, {"type": "bad", "val": 7}) == 7


@pytest.mark.parametrize(
    ("raw_io", "expected"),
    [
        ({"type": 11, "val": 300, "v": 85}, 85.0),
        ({"type": 0, "val": 3000, "v": 0}, 0.0),
        ({"v": "85"}, 85.0),
        # 第 36-38 页：val 是原始电压值，没有 v 就没有百分比
        ({"type": 11, "val": 300}, None),
        ({"type": 0, "val": 90}, None),
        ({"val": 90}, None),
        ({"val": 90, "v": "bad"}, None),
        ({"val": 90, "v": True}, None),
        ({"val": 90, "v": float("nan")}, None),
        ({}, None),
    ],
)
def test_battery_percentage_only_uses_v(raw_io, expected):
    """电量口只取 v；没有 v 时未知，不把原始电压当百分比。"""
    config = {"processor_type": "battery_percentage"}

    assert process_io_data(config, raw_io) == expected


@pytest.mark.parametrize(
    ("raw_io", "expected"),
    [
        # 实机样本 SL_SC_THL：T 的 type 95、val 197 对应 v 19.7
        ({"type": 95, "val": 197, "v": 19.7}, 19.7),
        ({"type": 95, "val": 197}, 19.7),
        ({"type": 95, "val": 999, "v": 12.3}, 12.3),
        ({"v": 12.3}, 12.3),
        # 第 88 页：val 大于 0x7FFF 先减 0x10000
        ({"type": 95, "val": 65486}, -5.0),
        ({"type": 95, "val": 0x7FFF}, 3276.7),
        ({"val": -25}, -2.5),
        # 倍数以设备表为准，不看 type 的精度位
        ({"type": 0x08, "val": 250}, 25.0),
        ({"type": 0x0A, "val": 250}, 25.0),
        # 第 84 页：Float32 类型的 val 是位布局，不是放大后的整数
        ({"type": 0x02, "val": 0x41C80000}, 25.0),
        ({"type": 0x02, "val": 0x7FC00000}, None),
        ({"val": "235"}, 23.5),
        ({"val": "bad"}, None),
        ({"val": True}, None),
        ({}, None),
    ],
)
def test_val_div_10_prefers_v_then_table_scale(raw_io, expected):
    """设备表写明 val 是实际值 10 倍的口：先取 v，没有 v 时除以 10。"""
    config = {"processor_type": "val_div_10"}
    result = process_io_data(config, raw_io)

    assert result == (None if expected is None else pytest.approx(expected))


def test_val_div_1000_follows_table_scale():
    """第 38、40 页：甲醛与 TVOC 的 val 是实际值的 1000 倍。"""
    config = {"processor_type": "val_div_1000"}

    assert process_io_data(config, {"type": 0, "val": 86}) == pytest.approx(0.086)
    assert process_io_data(config, {"type": 95, "val": 340}) == pytest.approx(0.34)
    assert process_io_data(config, {"type": 0, "val": 86, "v": 0.09}) == 0.09


@pytest.mark.parametrize(
    ("raw_io", "expected"),
    [
        # 第 84 页例子
        ({"type": 3, "val": 1024913643}, 0.03685085),
        ({"val": 1024913643}, 0.03685085),
        ({"type": "bad", "val": 1024913643}, 0.03685085),
        # 第 84-85 页：第 31 位是符号位，有符号与无符号写法结果相同
        ({"type": 3, "val": 0xC1200000}, -10.0),
        ({"type": 3, "val": 0xC1200000 - (1 << 32)}, -10.0),
        ({"val": 0xC1200000}, -10.0),
        # 第 84 页：type 不是浮点类型时 val 不是浮点数，按第 88 页换算
        ({"type": 10, "val": 23}, 0.23),
        ({"type": 94, "val": 26}, 26.0),
    ],
)
def test_ieee754_or_friendly_checks_type_before_decoding(raw_io, expected):
    """计量口：type 是浮点或缺失时按 IEEE 754 解码，其他类型按附录换算。"""
    config = {"processor_type": "ieee754_or_friendly"}

    assert process_io_data(config, raw_io) == pytest.approx(expected)
