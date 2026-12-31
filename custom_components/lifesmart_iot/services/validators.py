"""LifeSmart 服务层共享 Voluptuous 校验器、脱敏解析器与 Schema 常量。"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import json
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import ServiceCall, SupportsResponse
from homeassistant.helpers import config_validation as cv

from ..core.const import DEVICE_ID_KEY, HUB_ID_KEY
from ..core.validation import (
    blank_str_to_none,
    coerce_int_or_hex,
    is_non_empty,
    is_non_empty_str,
    normalize_attr_metas,
    normalize_byte_array,
    normalize_need_detailed,
    normalize_optional_json_object,
    parse_json_object,
    validate_hub_config_query,
    validate_int32,
    validate_non_negative_number,
)


_CREDENTIAL_RESPONSE_KEYS = frozenset(
    {
        "tk",
        "tks",
        "pw",
        "pwd",
        "pin",
        "pincode",
        "pin_code",
        "password",
        "passcode",
        "userpwd",
        "userpwdraw",
        "key",
        "keys",
        "secret",
        "token",
        "usertoken",
        "apptoken",
    }
)


def strip_credential_fields(payload: Any) -> Any:
    """递归移除服务响应中的明文凭据字段（密钥、密码、PIN、令牌），不修改原对象。"""
    if isinstance(payload, Mapping):
        return {
            key: strip_credential_fields(value)
            for key, value in payload.items()
            if not (isinstance(key, str) and key.lower() in _CREDENTIAL_RESPONSE_KEYS)
        }
    if isinstance(payload, list):
        return [strip_credential_fields(item) for item in payload]
    if isinstance(payload, tuple):
        return [strip_credential_fields(item) for item in payload]
    return payload


@dataclass(frozen=True)
class ServiceSpec:
    """声明式服务注册描述符。"""

    name: str
    handler: Callable[[ServiceCall], Awaitable[Any]]
    schema: Any
    supports_response: SupportsResponse = SupportsResponse.NONE
    admin_only: bool = False


def _is_non_empty(value: Any) -> bool:
    """判断值是否非空（None、空串与纯空白串视为空）。"""
    return is_non_empty(value)


def _is_non_empty_str(value: Any) -> bool:
    """严格判断是否为非空字符串（拒绝 int/bool/非字符串与纯空白）。"""
    return is_non_empty_str(value)


def _blank_str_to_none(value: Any) -> Any:
    """将空串或纯空白字符串归一化为 None，其余原样返回。"""
    return blank_str_to_none(value)


def _require_non_empty(*keys: str) -> Callable[[dict], dict]:
    """校验 keys 中至少一个取值非空（空串与纯空白视为未给）。"""

    def validate(data: dict) -> dict:
        if not any(_is_non_empty(data.get(key)) for key in keys):
            raise vol.Invalid(f"one of {', '.join(keys)} must be non-empty")
        return data

    return validate


def _require_any_provided(*keys: str) -> Callable[[dict], dict]:
    """校验 keys 中至少一个取值不为 None（允许 0 与空列表）。"""

    def validate(data: dict) -> dict:
        if not any(data.get(key) is not None for key in keys):
            raise vol.Invalid(
                f"at least one of {', '.join(keys)} must be provided"
            )
        return data

    return validate


def _non_empty_str(value: str) -> str:
    """拒绝空白字符串。"""
    if not value.strip():
        raise vol.Invalid("must be a non-empty string")
    return value


def _optional_non_empty_str(value: Any) -> str | None:
    """可选字符串：None、空串与纯空白归一化为 None，其余按字符串保留。"""
    if value is None:
        return None
    return _blank_str_to_none(cv.string(value))


def _coerce_int_or_hex(value: Any) -> int:
    """接受整数、整值浮点数或十进制/十六进制字符串（如 '0x81'），拒绝布尔值。"""
    try:
        return coerce_int_or_hex(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_non_negative_number(value: Any) -> int | float:
    """接受非负整数或浮点数，拒绝布尔值。"""
    try:
        return validate_non_negative_number(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_json_object(value: Any) -> dict[str, Any] | str:
    """接受字典或合法的 JSON 对象字符串。"""
    try:
        parse_json_object(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err
    return value if isinstance(value, (dict, str)) else dict(value)


def _validate_non_empty_json_object(value: Any) -> dict[str, Any] | str:
    """接受非空字典或解码为非空对象的合法 JSON 字符串。"""
    try:
        parse_json_object(value, allow_empty=False)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err
    return value if isinstance(value, (dict, str)) else dict(value)


def _validate_optional_json_object(value: Any) -> dict[str, Any] | str | None:
    """接受字典或合法 JSON 对象字符串，None、空串与纯空白归一化为 None。"""
    try:
        return normalize_optional_json_object(value, allow_empty=True)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_optional_non_empty_json_object(
    value: Any,
) -> dict[str, Any] | str | None:
    """可选 JSON 对象：None、空白、空字典 {} 与空对象串 '{}' 归一化为 None。"""
    try:
        return normalize_optional_json_object(value, allow_empty=False)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_optional_attr_metas(value: Any) -> dict[str, str] | None:
    """接受 EpGetAttrs/EpSetAttrs 可选 attrMetas 映射或 JSON 串；None/空白归 None。"""
    try:
        return normalize_attr_metas(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_optional_need_detailed(value: Any) -> int | None:
    """校验可选 need_detailed：None/False/0 归为 None，True/1 归为 1。"""
    try:
        return normalize_need_detailed(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_int32(value: Any) -> int:
    """接受整数/整值浮点/十或十六进制字符串并校验 32 位有符号范围。"""
    parsed = _coerce_int_or_hex(value)
    try:
        return validate_int32(parsed, "value")
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _validate_ep_set_var_cmddata(value: Any) -> list[int]:
    """校验 EpSetVar cmddata 字节数组（0-255）；报错不回显原始值且剥离 __cause__。"""
    try:
        return normalize_byte_array(value, "cmddata", allow_empty=False)
    except ValueError as err:
        raise vol.Invalid(str(err)) from None


def _validate_hub_config_query_payload(data: dict[str, Any]) -> dict[str, Any]:
    """校验云端中枢配置只读查询服务入参并归一化 actargs。"""
    try:
        validated_act, validated_args = validate_hub_config_query(
            data["act"], data.get("actargs")
        )
    except ValueError as err:
        raise vol.Invalid(str(err)) from err
    result = {k: v for k, v in data.items() if k != "actargs"}
    result["act"] = validated_act
    if validated_args is not None:
        result["actargs"] = validated_args
    return result


def _validate_optional_ext_loc(value: Any) -> dict[str, Any] | str | None:
    """接受字典或非空字符串（含 JSON 串），None/空白/{}/'{}' 归一化为 None。"""
    if value is None:
        return None
    if isinstance(value, dict):
        return value if value else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return value
        if isinstance(parsed, dict) and not parsed:
            return None
        return value
    raise vol.Invalid("expected mapping or string")


def _validate_optional_json_array_of_objects(
    value: Any,
) -> list[dict[str, Any]] | str | None:
    """接受字典列表或合法 JSON 对象数组字符串，None/空白归一化为 None。"""
    normalized = _blank_str_to_none(value)
    if normalized is None:
        return None
    if isinstance(normalized, list):
        if not all(isinstance(item, dict) for item in normalized):
            raise vol.Invalid("every item must be a mapping")
        return normalized
    if isinstance(normalized, str):
        try:
            parsed = json.loads(normalized)
        except json.JSONDecodeError as err:
            raise vol.Invalid(f"invalid JSON array: {err}") from err
        if not isinstance(parsed, list) or not all(
            isinstance(item, dict) for item in parsed
        ):
            raise vol.Invalid("JSON string must decode to an array of objects")
        return normalized
    raise vol.Invalid("expected list of mappings or JSON array string")


def _validate_dd_idx(value: Any) -> int | str:
    """校验 EpGetDD 的可选 idx：接受整数、整值浮点、整数字符串或非空 IO 名称。"""
    if isinstance(value, bool):
        raise vol.Invalid("expected int or string idx, not bool")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise vol.Invalid(f"expected integer idx: {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise vol.Invalid("idx must be non-empty")
        try:
            return int(text, 0)
        except ValueError:
            return text
    raise vol.Invalid(f"invalid idx: {value!r}")


def _strip_none_values(data: dict[str, Any]) -> dict[str, Any]:
    """剔除值为 None 的可选子键，避免序列化出 null。"""
    return {key: val for key, val in data.items() if val is not None}


def _parse_zigbee_byte_redacted(value: Any) -> int:
    """将单个字节参数转为 0-255 整数；失败时不回显用户输入原文。"""
    if isinstance(value, bool):
        raise vol.Invalid("expected byte integer (0-255)")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise vol.Invalid("expected byte integer (0-255)")
        parsed = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise vol.Invalid("expected byte integer (0-255)")
        try:
            parsed = int(text, 0)
        except ValueError:
            raise vol.Invalid("expected byte integer (0-255)") from None
    else:
        raise vol.Invalid("expected byte integer (0-255)")
    if not 0 <= parsed <= 255:
        raise vol.Invalid("expected byte integer (0-255)")
    return parsed


def _validate_zigbee_bytes(*, allow_empty: bool) -> Callable[[Any], list[int]]:
    """校验 ZigBee 字节数组（列表或 JSON 数组字符串）；错误绝不回显原始值。"""

    def validate(value: Any) -> list[int]:
        if value is None:
            if allow_empty:
                return []
            raise vol.Invalid(
                "command_data must be a list of byte integers (0-255)"
            )
        items = value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                items = []
            else:
                try:
                    items = json.loads(text)
                except json.JSONDecodeError:
                    raise vol.Invalid(
                        "command_data must be a list of byte integers (0-255)"
                    ) from None
        if not isinstance(items, list):
            raise vol.Invalid(
                "command_data must be a list of byte integers (0-255)"
            )
        if not allow_empty and not items:
            raise vol.Invalid("command_data must not be empty")
        return [_parse_zigbee_byte_redacted(item) for item in items]

    return validate


def _parse_redacted_int_range(
    value: Any, name: str, min_value: int, max_value: int | None = None
) -> int:
    """解析敏感对象内的整数字段；报错绝不回显原始值且剥离 __cause__。"""
    if isinstance(value, bool):
        raise vol.Invalid(f"{name} must be an integer") from None
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise vol.Invalid(f"{name} must be an integer") from None
        parsed = int(value)
    else:
        raise vol.Invalid(f"{name} must be an integer") from None
    if parsed < min_value or (max_value is not None and parsed > max_value):
        raise vol.Invalid(f"{name} is out of allowed integer range") from None
    return parsed


def _parse_redacted_digits_secret(
    value: Any, name: str, min_len: int, max_len: int
) -> str:
    """校验数字密码字符串；报错绝不回显明文且剥离 __cause__。"""
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isdigit()
        or not min_len <= len(value) <= max_len
    ):
        raise vol.Invalid(
            f"{name} must be a {min_len}-{max_len} digit string"
        ) from None
    return value


def _parse_redacted_byte_list(
    value: Any,
    name: str,
    *,
    allow_empty: bool = False,
    exact_len: int | None = None,
) -> list[int]:
    """校验敏感字节数组（0-255）；报错绝不回显原始值且剥离 __cause__。"""
    if not isinstance(value, list):
        raise vol.Invalid(
            f"{name} must be a list of byte integers (0-255)"
        ) from None
    if not allow_empty and not value:
        raise vol.Invalid(f"{name} must not be empty") from None
    if exact_len is not None and len(value) != exact_len:
        raise vol.Invalid(f"{name} must contain {exact_len} bytes") from None
    return [_parse_zigbee_byte_redacted(item) for item in value]


def _parse_redacted_json_object(value: Any) -> dict[str, Any]:
    """解析可能含密码/PIN 的 JSON 对象；失败不回显原文且剥离 __cause__。"""
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            raise vol.Invalid("invalid JSON object") from None
        if isinstance(parsed, dict):
            return parsed
    raise vol.Invalid("expected mapping or JSON object string") from None


def _validate_redacted_optional_json_object(value: Any) -> dict[str, Any] | None:
    """可选敏感 JSON 对象：None、空白、空字典 {} 与 '{}' 归一化为 None。"""
    normalized = _blank_str_to_none(value)
    if normalized is None:
        return None
    parsed = _parse_redacted_json_object(normalized)
    return parsed if parsed else None


_NON_EMPTY_STRING = vol.All(cv.string, _non_empty_str)
_ENTRY_ONLY_FIELDS = {
    vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
}
_TARGET_FIELDS = {
    vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required(HUB_ID_KEY): cv.string,
}
_STRICT_HUB_FIELDS = {
    vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required(HUB_ID_KEY): _NON_EMPTY_STRING,
}
_STRICT_DEVICE_FIELDS = {
    **_STRICT_HUB_FIELDS,
    vol.Required(DEVICE_ID_KEY): _NON_EMPTY_STRING,
}
