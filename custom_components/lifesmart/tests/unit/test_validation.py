"""Unit tests for shared pure-Python validation primitives."""

from __future__ import annotations

from types import MappingProxyType

import pytest

from custom_components.lifesmart.core.validation import (
    blank_str_to_none,
    coerce_int_or_hex,
    is_non_empty,
    is_non_empty_str,
    is_strict_int,
    normalize_optional_json_object,
    parse_api_code,
    parse_json_object,
    validate_non_negative_number,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, True),
        (1, True),
        (-5, True),
        (True, False),
        (False, False),
        (1.0, False),
        ("1", False),
        (None, False),
    ],
)
def test_is_strict_int(value, expected):
    assert is_strict_int(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("a", True),
        (" a ", True),
        (1, True),
        ([1], True),
        ({"k": 1}, True),
        (None, False),
        ("", False),
        ("   ", False),
        (0, False),
        (False, False),
        ([], False),
        ({}, False),
    ],
)
def test_is_non_empty(value, expected):
    assert is_non_empty(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("a", True),
        (" a ", True),
        ("", False),
        ("   ", False),
        (None, False),
        (123, False),
        (True, False),
        (False, False),
        ([], False),
    ],
)
def test_is_non_empty_str(value, expected):
    assert is_non_empty_str(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", None),
        ("   ", None),
        ("\t\n", None),
        (None, None),
        (" a ", " a "),
        (0, 0),
        (False, False),
        ({}, {}),
    ],
)
def test_blank_str_to_none(value, expected):
    assert blank_str_to_none(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0),
        (42, 42),
        (-7, -7),
        (0.0, 0),
        (1.0, 1),
        (443.0, 443),
        ("0x81", 0x81),
        (" 0XFF ", 0xFF),
        ("129", 129),
        ("-5", -5),
    ],
)
def test_coerce_int_or_hex_valid(value, expected):
    result = coerce_int_or_hex(value)
    assert result == expected
    assert type(result) is int


@pytest.mark.parametrize(
    "bad_value",
    [
        True,
        False,
        1.5,
        float("nan"),
        float("inf"),
        float("-inf"),
        "",
        "   ",
        "not-a-number",
        None,
        [],
        {},
    ],
)
def test_coerce_int_or_hex_invalid(bad_value):
    with pytest.raises(ValueError):
        coerce_int_or_hex(bad_value)


@pytest.mark.parametrize("value", [0, 0.0, 1, 1.5, 42])
def test_validate_non_negative_number_valid(value):
    assert validate_non_negative_number(value) == value


@pytest.mark.parametrize(
    "bad_value",
    [
        True,
        False,
        -1,
        -0.01,
        float("nan"),
        float("inf"),
        float("-inf"),
        "",
        "1",
        None,
        [],
    ],
)
def test_validate_non_negative_number_invalid(bad_value):
    with pytest.raises(ValueError):
        validate_non_negative_number(bad_value)


def test_parse_json_object():
    assert parse_json_object({"a": 1}) == {"a": 1}
    assert parse_json_object(MappingProxyType({"a": 1})) == {"a": 1}
    assert parse_json_object('{"a": 1}') == {"a": 1}
    assert parse_json_object({}) == {}
    assert parse_json_object("{}") == {}
    assert parse_json_object(" { } ") == {}

    for empty in ({}, "{}", " { } "):
        with pytest.raises(ValueError):
            parse_json_object(empty, allow_empty=False)

    for bad in ("", "   ", "{bad", "[1, 2]", [], 123, True, False, None):
        with pytest.raises(ValueError):
            parse_json_object(bad)


def test_normalize_optional_json_object():
    for blank in (None, "", "   "):
        assert normalize_optional_json_object(blank) is None
        assert normalize_optional_json_object(blank, allow_empty=False) is None

    assert normalize_optional_json_object({}) == {}
    assert normalize_optional_json_object("{}") == "{}"
    assert normalize_optional_json_object(" { } ") == " { } "

    for empty in ({}, "{}", " { } "):
        assert normalize_optional_json_object(empty, allow_empty=False) is None

    assert normalize_optional_json_object({"a": 1}) == {"a": 1}
    assert normalize_optional_json_object(MappingProxyType({"a": 1})) == {"a": 1}
    assert normalize_optional_json_object('{"a": 1}') == '{"a": 1}'
    assert normalize_optional_json_object('{"a": 1}', allow_empty=False) == '{"a": 1}'

    for bad in ("{bad", "[1, 2]", [], 123, True, False):
        with pytest.raises(ValueError):
            normalize_optional_json_object(bad)
        with pytest.raises(ValueError):
            normalize_optional_json_object(bad, allow_empty=False)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (0, 0),
        (10005, 10005),
        (-1, -1),
        ("0", 0),
        ("10005", 10005),
        (True, None),
        (False, None),
        ("", None),
        ("   ", None),
        (" 10005 ", None),
        ("-1", None),
        ("abc", None),
        (1.0, None),
        (None, None),
        ([], None),
    ],
)
def test_parse_api_code(code, expected):
    result = parse_api_code(code)
    assert result == expected
    if expected is not None:
        assert type(result) is int
