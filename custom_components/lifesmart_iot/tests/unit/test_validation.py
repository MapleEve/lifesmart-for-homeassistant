"""Unit tests for shared pure-Python validation primitives."""

from __future__ import annotations

from types import MappingProxyType

import pytest

from custom_components.lifesmart_iot.core.validation import (
    HUB_CONFIG_NIF_NAMES,
    HUB_CONFIG_READONLY_ACTS,
    INT32_MAX,
    INT32_MIN,
    blank_str_to_none,
    coerce_int_or_hex,
    is_non_empty,
    is_non_empty_str,
    is_strict_int,
    normalize_byte_array,
    normalize_need_detailed,
    normalize_optional_json_object,
    parse_api_code,
    parse_json_object,
    validate_hub_config_query,
    validate_int32,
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


@pytest.mark.parametrize("value", [INT32_MIN, -1, 0, 129, INT32_MAX])
def test_validate_int32_valid(value):
    assert validate_int32(value, "idx") == value


@pytest.mark.parametrize(
    "bad_value",
    [INT32_MIN - 1, INT32_MAX + 1, True, False, 1.0, "1", None, []],
)
def test_validate_int32_invalid(bad_value):
    with pytest.raises(ValueError):
        validate_int32(bad_value, "idx")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (False, None),
        (0, None),
        (True, 1),
        (1, 1),
    ],
)
def test_normalize_need_detailed_valid(value, expected):
    assert normalize_need_detailed(value) is expected


@pytest.mark.parametrize("bad_value", [2, -1, 1.0, "1", "true", [], {}])
def test_normalize_need_detailed_invalid(bad_value):
    with pytest.raises(ValueError):
        normalize_need_detailed(bad_value)


def test_normalize_byte_array_and_redaction():
    assert normalize_byte_array([0, 5, 255]) == [0, 5, 255]
    assert normalize_byte_array((1, 2, 3)) == [1, 2, 3]
    assert normalize_byte_array("[0, 0, 0]") == [0, 0, 0]
    assert normalize_byte_array([], allow_empty=True) == []
    assert normalize_byte_array("   ", allow_empty=True) == []

    secret_cases = [
        [256],
        [-1],
        [True],
        [False],
        ["SECRET_TOKEN"],
        "SECRET_INVALID_JSON",
        b"\x01\x02",
        bytearray(b"\x01"),
        "{}",
        [],
        "",
        None,
    ]
    for bad in secret_cases:
        with pytest.raises(ValueError) as exc_info:
            normalize_byte_array(bad, "cmddata", allow_empty=False)
        assert "SECRET" not in str(exc_info.value)
        assert exc_info.value.__cause__ is None


def test_validate_hub_config_query():
    assert len(HUB_CONFIG_READONLY_ACTS) == 9
    assert len(HUB_CONFIG_NIF_NAMES) == 8
    assert "ra0" in HUB_CONFIG_NIF_NAMES

    no_arg_acts = HUB_CONFIG_READONLY_ACTS - {"queryNifCfg", "queryExSvs"}
    for act in sorted(no_arg_acts):
        assert validate_hub_config_query(act) == (act, None)
        assert validate_hub_config_query(act, {}) == (act, None)
        assert validate_hub_config_query(act, "  ") == (act, None)
        assert validate_hub_config_query(act, "{}") == (act, None)
        with pytest.raises(ValueError):
            validate_hub_config_query(act, {"unexpected": 1})

    for ifn in sorted(HUB_CONFIG_NIF_NAMES):
        assert validate_hub_config_query("queryNifCfg", {"ifn": ifn}) == (
            "queryNifCfg",
            {"ifn": ifn},
        )
        assert validate_hub_config_query(
            "queryNifCfg", f'{{"ifn": "{ifn}", "verbose": 1}}'
        ) == ("queryNifCfg", {"ifn": ifn, "verbose": 1})

    assert validate_hub_config_query("queryExSvs") == ("queryExSvs", None)
    assert validate_hub_config_query("queryExSvs", {"verbose": 0}) == (
        "queryExSvs",
        {"verbose": 0},
    )
    assert validate_hub_config_query("queryExSvs", {"verbose": 1}) == (
        "queryExSvs",
        {"verbose": 1},
    )

    for bad_call in [
        ("queryNifCfg", None),
        ("queryNifCfg", {}),
        ("queryNifCfg", {"ifn": "lo"}),
        ("queryNifCfg", {"ifn": "wlan0", "verbose": True}),
        ("queryNifCfg", {"ifn": "wlan0", "verbose": 2}),
        ("queryNifCfg", {"ifn": "wlan0", "extra": 1}),
        ("queryExSvs", {"verbose": True}),
        ("queryExSvs", {"verbose": 2}),
        ("queryExSvs", {"extra": 1}),
        ("setLocalPermission", {"stat": "locked"}),
        ("setLocalPwd", {"pwd": "aGVsbG8="}),
        ("setTimezone", {"tmzone": 8}),
        ("setLoc", {"lnglat": "120,30"}),
        ("setExSv", {"svId": "weather"}),
        ("operExSv", {"svId": "lc_mdns"}),
        ("setNifCfg", {"ifn": "wlan0", "enable": False}),
        ("setLsiWhitelist", {}),
        ("setLsiPolicy", {"policy": "whitelist"}),
        ("resetRfModule", None),
        ("", None),
        (None, None),
    ]:
        with pytest.raises(ValueError):
            validate_hub_config_query(*bad_call)
