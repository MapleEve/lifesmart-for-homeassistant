"""通用参数与响应校验原语（纯 Python，无 Home Assistant 依赖）。"""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from typing import Any


def is_strict_int(value: Any) -> bool:
    """判断值是否为严格整数（排除 bool）。"""
    return isinstance(value, int) and not isinstance(value, bool)


def is_non_empty(value: Any) -> bool:
    """判断值是否非空（str 需 strip 后非空，其余按 bool(value)）。"""
    if isinstance(value, str):
        return bool(value.strip())
    return bool(value)


def is_non_empty_str(value: Any) -> bool:
    """严格判断是否为非空字符串（拒绝非字符串与纯空白）。"""
    return isinstance(value, str) and bool(value.strip())


def blank_str_to_none(value: Any) -> Any:
    """将空串或纯空白字符串归一化为 None，其余原样返回。"""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def coerce_int_or_hex(value: Any) -> int:
    """接受整数、有限整值浮点或十进制/十六进制字符串（如 '0x81'），拒绝 bool。"""
    if isinstance(value, bool):
        raise ValueError("expected integer, not bool")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        raise ValueError(f"expected integer: {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty integer string")
        try:
            return int(text, 0)
        except ValueError as err:
            raise ValueError(f"invalid integer: {value!r}") from err
    raise ValueError(f"expected integer: {value!r}")


def validate_non_negative_number(value: Any) -> int | float:
    """接受有限的非负整数或浮点数，拒绝 bool、nan/inf 与负数。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("expected non-negative number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("expected finite non-negative number")
    if value < 0:
        raise ValueError("must be >= 0")
    return value


def parse_json_object(
    value: Any, *, allow_empty: bool = True
) -> dict[str, Any]:
    """解析映射或合法 JSON 对象字符串为 dict；失败抛 ValueError。"""
    if isinstance(value, Mapping):
        parsed: dict[str, Any] = dict(value)
    elif isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError as err:
            raise ValueError(f"invalid JSON object: {err}") from err
        if not isinstance(decoded, dict):
            raise ValueError("JSON string must decode to an object")
        parsed = decoded
    else:
        raise ValueError("expected mapping or JSON object string")
    if not allow_empty and not parsed:
        raise ValueError("JSON object must not be empty")
    return parsed


def normalize_optional_json_object(
    value: Any, *, allow_empty: bool = True
) -> dict[str, Any] | str | None:
    """归一化可选 JSON 对象；None/空白归为 None，allow_empty=False 时空对象同。"""
    normalized = blank_str_to_none(value)
    if normalized is None:
        return None
    parsed = parse_json_object(normalized, allow_empty=True)
    if not allow_empty and not parsed:
        return None
    if isinstance(normalized, str):
        return normalized
    return normalized if isinstance(normalized, dict) else parsed


_VALID_ATTR_META_MODES = frozenset({"serialize", "base64"})


def normalize_attr_metas(value: Any) -> dict[str, str] | None:
    """归一化 EpSetAttrs 的可选 attrMetas；None/空白归为 None。"""
    normalized = blank_str_to_none(value)
    if normalized is None:
        return None
    parsed = parse_json_object(normalized, allow_empty=False)
    result: dict[str, str] = {}
    for key, mode in parsed.items():
        if not is_non_empty_str(key):
            raise ValueError("attr_metas keys must be non-empty strings")
        if not isinstance(mode, str) or mode not in _VALID_ATTR_META_MODES:
            raise ValueError(
                f"invalid attr_metas mode for {key!r}: expected 'serialize' or 'base64'"
            )
        result[key] = mode
    return result


def parse_api_code(code: Any) -> int | None:
    """将服务端错误码规整为整数：严格拒 bool，数字串转 int，其余返回 None。"""
    if is_strict_int(code):
        return code
    if isinstance(code, str) and code.isdecimal():
        return int(code)
    return None
