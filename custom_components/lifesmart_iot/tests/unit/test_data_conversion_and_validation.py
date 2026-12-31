"""Focused source-only coverage for LifeSmart data conversion."""

import pytest

from custom_components.lifesmart_iot.core.const import IO_TYPE_EXCEPTION
from custom_components.lifesmart_iot.core.data.conversion import (
    convert_ieee754_float,
    get_io_friendly_val,
    get_io_friendly_val_spec,
    get_io_precision,
    is_ieee754_float_type,
    is_invalid_io_type,
    normalize_device_names,
    normalize_io_type,
)


def test_io_precision_and_friendly_value_cover_float_exception_and_scaled_ints():
    """Friendly IO values follow float, exception, invalid, and precision paths."""
    assert is_ieee754_float_type(0x02) is True
    assert is_ieee754_float_type(0x00) is False

    # PDF v2.32 附录 3.5.1 p.88 getIoValPrecision：(type & 0x78) == 0x08 时
    # 按 (type & 0x06) / 2 取 10/100/1000/10000，否则为 1
    assert get_io_precision(0x08) == 10
    assert get_io_precision(136) == 10
    assert get_io_precision(0x0A) == 100
    assert get_io_precision(10) == 100
    assert get_io_precision(0x0C) == 1000
    assert get_io_precision(0x8C) == 1000
    assert get_io_precision(0x0E) == 10000
    assert get_io_precision(0x8E) == 10000
    assert get_io_precision(0) == 1
    assert get_io_precision(94) == 1
    assert get_io_precision(1 << 8) == 1
    assert get_io_precision(True) == 1

    # p.88 getIoFriendVal 与 Python 样例
    assert convert_ieee754_float(1024913643) == pytest.approx(0.03685085)
    assert get_io_friendly_val(0x02, 1024913643) == pytest.approx(0.03685085)
    assert get_io_friendly_val(136, 250) == 25.0
    assert get_io_friendly_val(10, 23) == 0.23
    assert get_io_friendly_val(136, 65526) == -1.0
    assert get_io_friendly_val(0, 42) == 42.0
    assert get_io_friendly_val(IO_TYPE_EXCEPTION, 42) is None
    # p.86：无效数据只看 bit6-1，流向位与开关位不影响判定
    for invalid_type in (0x1E, 0x1F, 0x9E, 0x9F):
        assert is_invalid_io_type(invalid_type) is True
        assert get_io_friendly_val(invalid_type, 42) is None
    assert is_invalid_io_type(0x0E) is False
    assert is_invalid_io_type(0x5E) is False
    assert get_io_friendly_val("bad", 42) is None
    assert get_io_friendly_val(True, 42) is None
    assert get_io_friendly_val(136, True) is None
    assert get_io_friendly_val(0x02, 1 << 40) is None
    # p.84-85：第 31 位是符号位，负数以有符号或无符号写法到达结果相同
    assert get_io_friendly_val(0x02, 0xC1200000) == -10.0
    assert get_io_friendly_val(0x02, 0xC1200000 - (1 << 32)) == -10.0


def test_normalize_io_type_accepts_integer_strings_only():
    """type 按 p.86 是 8 位数字；字符串写法归一为整数，无法解析视为缺失。"""
    assert normalize_io_type(128) == 128
    assert normalize_io_type("0x80") == 128
    assert normalize_io_type(" 128 ") == 128
    for unusable in (None, True, "bad", "", 128.0, [128]):
        assert normalize_io_type(unusable) is None


def test_io_friendly_val_spec_follows_appendix_3_5_1_java_sample():
    """Spec conversion follows the baseline appendix 3.5.1 Java sample literally.

    出处：规格基线《LifeSmart 智慧设备规格属性说明》附录 3.5.1 及其「如何转换IO的
    实际值」Java 样例 getIoValPrecision / getIoFriendVal（PDF 中另编号 3.4.2）。
    """
    # 附录示例：IO.v = getIoFriendVal(136, 250) // 返回 25.00
    assert get_io_friendly_val_spec(136, 250) == 25.0
    # 附录 V_485_P 示例：TVOC {type:10, val:23, v:0.23}；PM {type:94, val:26, v:26}
    assert get_io_friendly_val_spec(10, 23) == 0.23
    assert get_io_friendly_val_spec(94, 26) == 26.0
    # 附录 getIoValPrecision：(type & 0x78) == 0x08 时按 (type & 0x06) / 2
    # 取 10/100/1000/10000，否则为 1
    assert get_io_friendly_val_spec(0x8C, 1000) == 1.0
    assert get_io_friendly_val_spec(0x8E, 10000) == 1.0
    assert get_io_friendly_val_spec(1 << 8, 235) == 235.0

    # 附录：if (ioType == 0x1E) return null;
    assert get_io_friendly_val_spec(0x1E, 42) is None
    # 附录：(ioType & 0x7e) == 0x2 时 Float.intBitsToFloat(ioVal)；
    # 规格基线正文 IEEE754 示例：1024913643 表示的是浮点值 0.03685085
    assert get_io_friendly_val_spec(0x02, 1024913643) == pytest.approx(0.03685085)

    # 符号处理：按附录公式 (ioVal>0x7fff ? (ioVal-0x10000) : ioVal)/precision 推出，
    # 规格基线没有这两个例子
    assert get_io_friendly_val_spec(136, 65526) == -1.0
    assert get_io_friendly_val_spec(0, 40000) == -25536.0

    # 附录 Java 签名为 (int ioType, int ioVal)，Python 样例对非 int 入参判非法
    assert get_io_friendly_val_spec("bad", 7) is None
    assert get_io_friendly_val_spec(136, 25.5) is None
    assert get_io_friendly_val_spec(136, "23") is None
    # 推论（编排层）：bool 不算 int，附录没有布尔取值
    assert get_io_friendly_val_spec(136, True) is None

    # get_io_friendly_val_spec 直接委托 get_io_friendly_val，两者结果一致
    for io_type, io_val in ((136, 250), (10, 23), (0x02, 1024913643), (0x1E, 1)):
        assert get_io_friendly_val_spec(io_type, io_val) == get_io_friendly_val(
            io_type, io_val
        )


def test_normalize_device_names_replaces_placeholders_without_mutating_input():
    """Name normalization trims parent names and expands child placeholders."""
    source = {
        "name": "  Parent （ Room ）  ",
        "_chd": {
            "m": {
                "_chd": {
                    "P1": {"name": "{$EPN}  {P1}"},
                    "P2": {"name": " Plain  Name "},
                    "P3": {"name": 123},
                }
            }
        },
        "items": [{"nested": "value"}],
    }

    normalized = normalize_device_names(source)

    assert normalized["name"] == "Parent ( Room )"
    assert normalized["_chd"]["m"]["_chd"]["P1"]["name"] == "Parent ( Room ) P1"
    assert normalized["_chd"]["m"]["_chd"]["P2"]["name"] == "Plain Name"
    assert normalized["_chd"]["m"]["_chd"]["P3"]["name"] == 123
    assert normalized["items"] == [{"nested": "value"}]

    assert source["name"] == "  Parent （ Room ）  "
    assert source["_chd"]["m"]["_chd"]["P1"]["name"] == "{$EPN}  {P1}"
    assert normalize_device_names(["not", "dict"]) == ["not", "dict"]
