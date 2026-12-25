"""LifeSmart 集成的服务。

服务在 `async_setup` 注册一次，与 config entry 是否加载无关。
配置项级服务由必填的 `config_entry_id` 指定目标 entry，调用时解析为该 entry
的 hub 客户端；press_switch 是 switch 实体动作，由实体自身下发。
查询与返回载荷的服务通过 `SupportsResponse` 与 `async_run_query` 返回 JSON
对象（dict）；凭据错误（10005、10006）时对目标 entry 发起重新认证。
"""

from collections.abc import Callable
import json
from typing import Any

import voluptuous as vol

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, service

from .core.client_base import ClientCapability
from .core.command_dispatch import async_run_command, async_run_query
from .core.const import (
    DEVICE_ID_KEY,
    DOMAIN,
    HUB_ID_KEY,
    IR_CODE_TYPE_STANDARD,
)


def _is_non_empty(value: Any) -> bool:
    """判断值是否非空（None、空串与纯空白串视为空）。"""
    if isinstance(value, str):
        return bool(value.strip())
    return bool(value)


def _is_non_empty_str(value: Any) -> bool:
    """严格判断是否为非空字符串（拒绝 int/bool/非字符串与纯空白）。"""
    return isinstance(value, str) and bool(value.strip())


def _blank_str_to_none(value: Any) -> Any:
    """将空串或纯空白字符串归一化为 None，其余原样返回。"""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _require_non_empty(*keys: str) -> Callable[[dict], dict]:
    """校验 keys 中至少一个取值非空（空串与纯空白视为未给）。"""

    def validate(data: dict) -> dict:
        if not any(_is_non_empty(data.get(key)) for key in keys):
            raise vol.Invalid(f"one of {', '.join(keys)} must be non-empty")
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
    if isinstance(value, bool):
        raise vol.Invalid("expected integer, not bool")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise vol.Invalid(f"expected integer: {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise vol.Invalid("empty integer string")
        try:
            return int(text, 0)
        except ValueError as err:
            raise vol.Invalid(f"invalid integer: {value!r}") from err
    raise vol.Invalid(f"expected integer: {value!r}")


def _validate_non_negative_number(value: Any) -> int | float:
    """接受非负整数或浮点数，拒绝布尔值。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise vol.Invalid("expected non-negative number")
    if value < 0:
        raise vol.Invalid("must be >= 0")
    return value


def _validate_json_object(value: Any) -> dict[str, Any] | str:
    """接受字典或合法的 JSON 对象字符串。"""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as err:
            raise vol.Invalid(f"invalid JSON object: {err}") from err
        if not isinstance(parsed, dict):
            raise vol.Invalid("JSON string must decode to an object")
        return value
    raise vol.Invalid("expected mapping or JSON object string")


def _validate_optional_json_object(value: Any) -> dict[str, Any] | str | None:
    """接受字典或合法 JSON 对象字符串，None、空串与纯空白归一化为 None。"""
    normalized = _blank_str_to_none(value)
    if normalized is None:
        return None
    return _validate_json_object(normalized)


def _validate_optional_non_empty_json_object(
    value: Any,
) -> dict[str, Any] | str | None:
    """可选 JSON 对象：None、空白、空字典 {} 与空对象串 '{}' 归一化为 None。"""
    normalized = _validate_optional_json_object(value)
    if normalized is None:
        return None
    if isinstance(normalized, dict):
        return normalized if normalized else None
    parsed = json.loads(normalized)
    return normalized if parsed else None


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
_IR_REMOTE_FIELDS = {
    **_TARGET_FIELDS,
    vol.Required(DEVICE_ID_KEY): cv.string,
    vol.Optional("ai"): _optional_non_empty_str,
    vol.Optional("idx"): _optional_non_empty_str,
    vol.Required("category"): cv.string,
    vol.Required("brand"): cv.string,
}

SEND_IR_KEYS_SCHEMA = vol.All(
    vol.Schema(
        {
            **_IR_REMOTE_FIELDS,
            vol.Required("keys"): vol.Any(cv.string, [cv.string]),
        }
    ),
    _require_non_empty("ai", "idx"),
)

SEND_ACKEYS_SCHEMA = vol.All(
    vol.Schema(
        {
            **_IR_REMOTE_FIELDS,
            vol.Exclusive("key", "key"): cv.string,
            vol.Exclusive("keys", "key"): cv.string,
            vol.Optional("keyDetail"): cv.string,
            vol.Required("power"): vol.Coerce(int),
            vol.Required("mode"): vol.Coerce(int),
            vol.Required("temp"): cv.match_all,
            vol.Required("wind"): vol.Coerce(int),
            vol.Required("swing"): vol.Coerce(int),
        }
    ),
    cv.has_at_least_one_key("key", "keys"),
    _require_non_empty("ai", "idx"),
)

TRIGGER_SCENE_SCHEMA = vol.All(
    vol.Schema(
        {
            **_TARGET_FIELDS,
            vol.Optional("name"): _optional_non_empty_str,
            vol.Optional("id"): _optional_non_empty_str,
            vol.Optional("type"): _coerce_int_or_hex,
            vol.Optional("rgbw"): _coerce_int_or_hex,
        }
    ),
    _require_non_empty(HUB_ID_KEY),
    _require_non_empty("name", "id"),
)

# 点动命令的 val 是 32 位整数，单位 100ms（规格 PDF 第 13 页）。PDF 没有写是否带符号，
# 上限取两种理解都能表示的 0x7FFFFFFF。不足 100ms 的按 1 下发，与 main 相同。
_MAX_PRESS_DURATION_MS = 0x7FFFFFFF * 100

PRESS_SWITCH_SCHEMA = {
    vol.Optional("duration", default=1000): vol.All(
        vol.Coerce(int), vol.Range(min=0, max=_MAX_PRESS_DURATION_MS)
    ),
}

_BATCH_IO_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required(DEVICE_ID_KEY): _NON_EMPTY_STRING,
        vol.Required("idx"): _NON_EMPTY_STRING,
        vol.Required("type"): _coerce_int_or_hex,
        vol.Required("val"): vol.Any(_coerce_int_or_hex, float, cv.string),
    }
)

BATCH_SET_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("io_items"): vol.All(
            [_BATCH_IO_ITEM_SCHEMA], vol.Length(min=1)
        ),
        vol.Optional("speed"): vol.All(_coerce_int_or_hex, vol.In((0, 1, 2))),
        vol.Optional("retry"): vol.All(
            _coerce_int_or_hex, vol.Range(min=0, max=5)
        ),
        vol.Optional("check_io_stat"): vol.All(
            _coerce_int_or_hex, vol.In((0, 1))
        ),
        vol.Optional("uid"): _NON_EMPTY_STRING,
    }
)

EP_CMD_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("cmd"): _NON_EMPTY_STRING,
        vol.Optional("cmdargs"): _validate_json_object,
    }
)

GET_DEVICE_ATTRS_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("attr_names"): vol.Any(
            _NON_EMPTY_STRING,
            vol.All([_NON_EMPTY_STRING], vol.Length(min=1)),
        ),
    }
)

NATURE_CONTROL_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("act"): _NON_EMPTY_STRING,
        vol.Optional("actargs"): _validate_json_object,
    }
)

GET_GATEWAYS_SCHEMA = vol.Schema(_ENTRY_ONLY_FIELDS)

GET_GATEWAY_STATE_SCHEMA = vol.Schema(_STRICT_HUB_FIELDS)

ADD_GATEWAY_SCHEMA = vol.Schema(
    {
        **_ENTRY_ONLY_FIELDS,
        vol.Required("sn"): _NON_EMPTY_STRING,
        vol.Required("name"): _NON_EMPTY_STRING,
    }
)

ADD_DEVICE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Optional("optarg"): _validate_optional_json_object,
    }
)

REMOVE_DEVICE_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Optional("optarg"): _validate_optional_json_object,
    }
)

_SEARCH_MODE_FIELD = vol.Optional("mode", default="notexist")

SEARCH_SMART_DEVICES_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        _SEARCH_MODE_FIELD: vol.In(("notexist", "auto")),
    }
)

ADD_SMART_DEVICE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("lsid"): _NON_EMPTY_STRING,
        vol.Required("ip"): _NON_EMPTY_STRING,
        vol.Required("name"): _NON_EMPTY_STRING,
        vol.Optional("user"): cv.string,
        vol.Optional("pwd"): cv.string,
    }
)

SEARCH_IDEV_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        _SEARCH_MODE_FIELD: vol.In(("notexist", "auto")),
    }
)

ADD_IDEV_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("uuid"): _NON_EMPTY_STRING,
        vol.Required("dev_type"): _NON_EMPTY_STRING,
        vol.Required("host"): _NON_EMPTY_STRING,
        vol.Required("port"): vol.All(
            _coerce_int_or_hex, vol.Range(min=1, max=65535)
        ),
        vol.Required("name"): _NON_EMPTY_STRING,
        vol.Optional("user"): cv.string,
        vol.Optional("pwd"): cv.string,
    }
)

ADD_IR_REMOTE_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("category"): _NON_EMPTY_STRING,
        vol.Required("brand"): _NON_EMPTY_STRING,
        vol.Required("idx"): _NON_EMPTY_STRING,
        vol.Required("name"): _NON_EMPTY_STRING,
        vol.Optional("ext_loc"): _validate_optional_non_empty_json_object,
    }
)

DELETE_IR_REMOTE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("id"): _NON_EMPTY_STRING,
    }
)

RENAME_IR_REMOTE_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_HUB_FIELDS,
            vol.Required("id"): _NON_EMPTY_STRING,
            vol.Optional("name"): _optional_non_empty_str,
            vol.Optional("ext_loc"): _validate_optional_non_empty_json_object,
        }
    ),
    _require_non_empty("name", "ext_loc"),
)

_MULTI_IR_BASE_ITEM_FIELDS = {
    vol.Required("category"): _NON_EMPTY_STRING,
    vol.Required("ai"): _NON_EMPTY_STRING,
    vol.Optional("delay"): _validate_non_negative_number,
}
_MULTI_IR_AC_ITEM_SCHEMA = vol.Schema(
    {
        **_MULTI_IR_BASE_ITEM_FIELDS,
        vol.Required("brand"): _NON_EMPTY_STRING,
        vol.Required("key"): _NON_EMPTY_STRING,
        vol.Optional("keyDetail"): cv.string,
        vol.Required("power"): _coerce_int_or_hex,
        vol.Required("mode"): _coerce_int_or_hex,
        vol.Required("temp"): cv.match_all,
        vol.Required("wind"): _coerce_int_or_hex,
        vol.Required("swing"): _coerce_int_or_hex,
    }
)
_MULTI_IR_NORMAL_ITEM_SCHEMA = vol.Schema(
    {
        **_MULTI_IR_BASE_ITEM_FIELDS,
        vol.Optional("brand"): _NON_EMPTY_STRING,
        vol.Required("keys"): vol.All(
            cv.ensure_list,
            vol.Length(min=1),
            [_NON_EMPTY_STRING],
        ),
    }
)


def _validate_remote_keys_item(item: Any) -> dict[str, Any]:
    """校验 SendRemotesKeys 的单条遥控器指令（超级碗 PDF p29-30）。"""
    if not isinstance(item, dict):
        raise vol.Invalid("each remote item must be a mapping")
    category = item.get("category")
    if not isinstance(category, str) or not category.strip():
        raise vol.Invalid("category must be a non-empty string")
    if category == "ac":
        return _MULTI_IR_AC_ITEM_SCHEMA(item)
    return _MULTI_IR_NORMAL_ITEM_SCHEMA(item)


SEND_MULTI_IR_KEYS_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("keys"): vol.All(
            [_validate_remote_keys_item], vol.Length(min=1)
        ),
    }
)

GET_IR_REMOTE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("ai"): _NON_EMPTY_STRING,
        vol.Optional("need_keys", default=0): vol.All(
            _coerce_int_or_hex, vol.In((0, 1, 2))
        ),
    }
)

GET_AC_REMOTE_STATE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("ai"): _NON_EMPTY_STRING,
    }
)

# --- Local Web Core / AI / Fav / Spot ---


def _require_any_provided(*keys: str) -> Callable[[dict], dict]:
    """校验 keys 中至少一个取值不为 None（允许 0 与空列表）。"""

    def validate(data: dict) -> dict:
        if not any(data.get(key) is not None for key in keys):
            raise vol.Invalid(f"at least one of {', '.join(keys)} must be provided")
        return data

    return validate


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


def _validate_non_empty_json_object(value: Any) -> dict[str, Any] | str:
    """接受非空字典或解码为非空对象的合法 JSON 字符串。"""
    validated = _validate_json_object(value)
    parsed = json.loads(validated) if isinstance(validated, str) else validated
    if not parsed:
        raise vol.Invalid("JSON object must not be empty")
    return validated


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


def _validate_control_ai_payload(value: Any) -> dict[str, Any] | str:
    """校验 ControlAI 的 control 对象，要求含非空 command 字段。"""
    validated = _validate_json_object(value)
    parsed = json.loads(validated) if isinstance(validated, str) else validated
    command = parsed.get("command")
    if not isinstance(command, str) or not command.strip():
        raise vol.Invalid("control must contain a non-empty 'command' string")
    return validated


def _validate_send_codes_keys(value: Any) -> list[dict[str, Any]]:
    """校验 SendCodes 的 keys 数组，接受 param 包装格式或直接键码字典。"""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as err:
            raise vol.Invalid(f"invalid JSON array: {err}") from err
        raw_items = parsed
    else:
        raw_items = value
    if not isinstance(raw_items, list) or not raw_items:
        raise vol.Invalid("keys must be a non-empty list of IR code mappings")
    normalized: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise vol.Invalid("each IR code item must be a mapping")
        if "param" in item:
            param = item["param"]
            if not isinstance(param, dict) or not _is_non_empty_str(
                param.get("data")
            ):
                raise vol.Invalid(
                    "each param entry must contain non-empty string 'data'"
                )
            param_copy = dict(param)
            param_copy.setdefault("type", IR_CODE_TYPE_STANDARD)
            normalized.append({**dict(item), "param": param_copy})
        elif _is_non_empty_str(item.get("data")):
            param_copy = dict(item)
            param_copy.setdefault("type", IR_CODE_TYPE_STANDARD)
            normalized.append({"param": param_copy})
        else:
            raise vol.Invalid(
                "each IR code item must contain 'param' or non-empty string 'data'"
            )
    return normalized


def _validate_custom_remote_keys(value: Any) -> dict[str, Any]:
    """校验 AddCustomRemote 的 keys 键码映射。"""
    validated = _validate_json_object(value)
    parsed = json.loads(validated) if isinstance(validated, str) else validated
    if not parsed:
        raise vol.Invalid("keys must be a non-empty mapping")
    for key_name, code_cfg in parsed.items():
        if not isinstance(key_name, str) or not key_name.strip():
            raise vol.Invalid("key name must be a non-empty string")
        if not isinstance(code_cfg, dict) or not _is_non_empty_str(
            code_cfg.get("data")
        ):
            raise vol.Invalid(
                f"IR code entry for {key_name!r} must be a mapping with "
                "non-empty string 'data'"
            )
    return parsed


def _validate_remote_codes_map(value: Any) -> dict[str, Any] | str:
    """校验 SetRemoteCodes 的 codes 映射（允许 'NULL' 删除或键码对象）。"""
    validated = _validate_json_object(value)
    parsed = json.loads(validated) if isinstance(validated, str) else validated
    if not parsed:
        raise vol.Invalid("codes must be a non-empty mapping")
    for key_name, code_cfg in parsed.items():
        if not isinstance(key_name, str) or not key_name.strip():
            raise vol.Invalid("key name must be a non-empty string")
        if code_cfg == "NULL":
            continue
        if not isinstance(code_cfg, dict) or not _is_non_empty_str(
            code_cfg.get("data")
        ):
            raise vol.Invalid(
                f"codes entry for {key_name!r} must be 'NULL' or a mapping with "
                "non-empty string 'data'"
            )
    return validated


GET_DEVICE_SCHEMA = vol.Schema(_STRICT_DEVICE_FIELDS)

GET_DEVICE_DD_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Optional("idx"): _validate_dd_idx,
    }
)

GET_ALL_AIS_SCHEMA = vol.Schema(_STRICT_HUB_FIELDS)

GET_AI_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("id"): _NON_EMPTY_STRING,
        vol.Optional("lang"): _optional_non_empty_str,
    }
)

CREATE_AI_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("ai"): _validate_non_empty_json_object,
    }
)

MODIFY_AI_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_HUB_FIELDS,
            vol.Required("id"): _NON_EMPTY_STRING,
            vol.Optional("name"): _optional_non_empty_str,
            vol.Optional("ext_loc"): _validate_optional_ext_loc,
            vol.Optional("config"): _validate_optional_non_empty_json_object,
        }
    ),
    _require_any_provided("name", "ext_loc", "config"),
)

DELETE_AI_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("id"): _NON_EMPTY_STRING,
    }
)

CONTROL_AI_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("id"): _NON_EMPTY_STRING,
        vol.Required("control"): _validate_control_ai_payload,
        vol.Optional("non_resp", default=False): cv.boolean,
    }
)

GET_ALL_FAVORITES_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Optional("degree", default=2): vol.All(
            _coerce_int_or_hex, vol.In((1, 2))
        ),
    }
)

GET_FAVORITE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("fav_id"): _NON_EMPTY_STRING,
    }
)

CREATE_FAVORITE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("name"): _NON_EMPTY_STRING,
        vol.Optional("loc"): _optional_non_empty_str,
        vol.Optional("index"): _coerce_int_or_hex,
        vol.Optional("items"): _validate_optional_json_array_of_objects,
    }
)

MODIFY_FAVORITE_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_HUB_FIELDS,
            vol.Required("fav_id"): _NON_EMPTY_STRING,
            vol.Optional("name"): _optional_non_empty_str,
            vol.Optional("loc"): _optional_non_empty_str,
            vol.Optional("index"): _coerce_int_or_hex,
            vol.Optional("items"): _validate_optional_json_array_of_objects,
        }
    ),
    _require_any_provided("name", "loc", "index", "items"),
)

DELETE_FAVORITE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("fav_id"): _NON_EMPTY_STRING,
    }
)

GET_CUSTOM_IR_KEYS_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("ai"): _NON_EMPTY_STRING,
    }
)

GET_IR_REMOTE_FEATURE_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("category"): _NON_EMPTY_STRING,
        vol.Required("ai"): _NON_EMPTY_STRING,
    }
)

SEND_IR_CODES_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("keys"): _validate_send_codes_keys,
    }
)

LEARN_IR_CODE_SCHEMA = vol.Schema(_STRICT_DEVICE_FIELDS)

ADD_CUSTOM_IR_REMOTE_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("name"): _NON_EMPTY_STRING,
        vol.Required("keys"): _validate_custom_remote_keys,
    }
)

SET_IR_REMOTE_CODES_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("ai"): _NON_EMPTY_STRING,
        vol.Required("codes"): _validate_remote_codes_map,
    }
)


# --- ZigBeeCtl ---


def _optional_zigbee_idx(value: Any) -> int | None:
    """可选 ZigBee 节点 idx：None/空串归一化为 None，其余为 0-65535 整数。"""
    normalized = _blank_str_to_none(value)
    if normalized is None:
        return None
    parsed = _coerce_int_or_hex(normalized)
    if not 0 <= parsed <= 0xFFFF:
        raise vol.Invalid("idx must be between 0 and 65535")
    return parsed


def _require_zigbee_target(data: dict) -> dict:
    """校验 ZigBee 目标设备至少提供 me 或 idx 之一。"""
    if not _is_non_empty(data.get(DEVICE_ID_KEY)) and data.get("idx") is None:
        raise vol.Invalid("one of me, idx must be provided")
    return data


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


_ZIGBEE_TARGET_FIELDS = {
    **_STRICT_HUB_FIELDS,
    vol.Optional(DEVICE_ID_KEY): _optional_non_empty_str,
    vol.Optional("idx"): _optional_zigbee_idx,
}

ZIGBEE_DOOR_LOCK_COMMAND_SCHEMA = vol.All(
    vol.Schema(
        {
            **_ZIGBEE_TARGET_FIELDS,
            vol.Required("zcl"): vol.All(
                _coerce_int_or_hex, vol.Range(min=0, max=0xFFFF)
            ),
            vol.Required("endpoint"): vol.All(
                _coerce_int_or_hex, vol.Range(min=0, max=0xFF)
            ),
            vol.Required("command"): vol.All(
                _coerce_int_or_hex, vol.Range(min=0, max=0xFFFF)
            ),
            vol.Optional("command_data", default=[]): _validate_zigbee_bytes(
                allow_empty=True
            ),
        }
    ),
    _require_zigbee_target,
)

ZIGBEE_SET_COMMAND_SCHEMA = vol.All(
    vol.Schema(
        {
            **_ZIGBEE_TARGET_FIELDS,
            vol.Required("zcl"): vol.All(
                _coerce_int_or_hex, vol.Range(min=0, max=0xFFFF)
            ),
            vol.Required("endpoint"): vol.All(
                _coerce_int_or_hex, vol.Range(min=0, max=0xFF)
            ),
            vol.Required("command_data"): _validate_zigbee_bytes(
                allow_empty=False
            ),
        }
    ),
    _require_zigbee_target,
)

ZIGBEE_CANCEL_COMMAND_SCHEMA = vol.Schema(_STRICT_HUB_FIELDS)

ZIGBEE_REFRESH_NODE_INFO_SCHEMA = vol.All(
    vol.Schema(_ZIGBEE_TARGET_FIELDS),
    _require_zigbee_target,
)

# --- Local Web DEFED / Keypad / RF4CE / DoorLock ---

_SECURITY_AREA_TYPES = ("main", "sub")
_KEYPAD_OPER_ACTS = ("Add", "Modify", "Delete")
_KEYPAD_USER_TYPES = ("key", "km5", "nfc")
_RF4CE_SHUTTER_COMMANDS = (
    "open",
    "close",
    "stop",
    "setFavorite1",
    "setFavorite2",
    "favorite1",
    "favorite2",
)
_DOOR_LOCK_TEMP_PW_OPERS = ("create", "modify", "delete")
_DOOR_LOCK_V3_ACTS = ("Info", "GetUsers", "AddUser", "DelUser")
_DOOR_LOCK_SWIFTE_ACTS = (
    "Sync",
    "Info",
    "GetUsers",
    "AddUser",
    "DelUser",
    "GetUser",
    "SetMode",
    "GetMode",
    "Oper",
    "HwInfo",
)
_DOOR_LOCK_SWIFTE_NO_ARG_ACTS = frozenset({"Sync", "Info", "GetMode", "HwInfo"})
_DOOR_LOCK_SWIFTE_OPER_TYPES = ("Open", "Close", "KeepOpen")


def _validate_area_devices(value: Any) -> list[dict[str, str]]:
    """校验 DEFED 防区成员设备列表（[{me}, {me, idx}, ...] 或 JSON 数组串）。"""
    if isinstance(value, str):
        try:
            raw_list = json.loads(value)
        except json.JSONDecodeError as err:
            raise vol.Invalid(f"invalid JSON array: {err}") from err
    else:
        raw_list = value
    if not isinstance(raw_list, list):
        raise vol.Invalid("devices must be a list of device mappings")
    normalized: list[dict[str, str]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            raise vol.Invalid("each device entry must be a mapping")
        me = item.get(DEVICE_ID_KEY)
        if not _is_non_empty_str(me):
            raise vol.Invalid("each device entry must contain non-empty 'me'")
        entry: dict[str, str] = {DEVICE_ID_KEY: me}
        if "idx" in item and item["idx"] is not None:
            idx = item["idx"]
            if not _is_non_empty_str(idx):
                raise vol.Invalid("device entry 'idx' must be a non-empty string")
            entry["idx"] = idx
        normalized.append(entry)
    return normalized


def _validate_optional_area_devices(value: Any) -> list[dict[str, str]] | None:
    """可选防区成员列表：None 与空白串归一化为 None，其余严格按设备列表校验。"""
    normalized = _blank_str_to_none(value)
    if normalized is None:
        return None
    return _validate_area_devices(normalized)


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


_KEYPAD_MODIFY_FIELDS = ("st", "ty", "tk", "kp", "pl", "mn")


def _strip_none_values(data: dict[str, Any]) -> dict[str, Any]:
    """剔除值为 None 的可选子键，避免序列化出 null。"""
    return {key: val for key, val in data.items() if val is not None}


def _validate_keypad_oper_payload(data: dict[str, Any]) -> dict[str, Any]:
    """按 DEFED_Keypad PDF p10-12 校验操作参数；绝不回显密钥原文。"""
    act = data["act"]
    parsed = _parse_redacted_json_object(data["actargs"])
    if not parsed:
        raise vol.Invalid("actargs must not be empty") from None
    if act in ("Add", "Modify"):
        if act == "Modify":
            if "id" not in parsed:
                raise vol.Invalid("Modify requires user 'id'") from None
            parsed["id"] = _parse_redacted_int_range(parsed["id"], "id", 1, 2000)
        elif parsed.get("id") is not None:
            parsed["id"] = _parse_redacted_int_range(parsed["id"], "id", 1, 2000)
        if parsed.get("st") is not None:
            parsed["st"] = _parse_redacted_int_range(parsed["st"], "st", 0, 3)
        if act == "Add":
            if parsed.get("ty") not in _KEYPAD_USER_TYPES:
                raise vol.Invalid(
                    "Add requires 'ty' in ('key', 'km5', 'nfc')"
                ) from None
            if not _is_non_empty_str(parsed.get("tk")):
                raise vol.Invalid("Add requires non-empty credential 'tk'") from None
        else:
            if (
                parsed.get("ty") is not None
                and parsed["ty"] not in _KEYPAD_USER_TYPES
            ):
                raise vol.Invalid(
                    "'ty' must be in ('key', 'km5', 'nfc')"
                ) from None
            if parsed.get("tk") is not None and not _is_non_empty_str(parsed["tk"]):
                raise vol.Invalid(
                    "'tk' must be a non-empty string when provided"
                ) from None
        for field in ("kp", "pl"):
            if parsed.get(field) is not None:
                raw_val = parsed[field]
                if not isinstance(raw_val, str):
                    raise vol.Invalid(f"'{field}' must be a string") from None
                if raw_val != "" and not raw_val.strip():
                    raise vol.Invalid(
                        f"'{field}' must not be whitespace-only"
                    ) from None
        if parsed.get("mn") is not None:
            parsed["mn"] = _parse_redacted_int_range(parsed["mn"], "mn", 0)
        cleaned = _strip_none_values(parsed)
        if act == "Modify" and not any(
            key in cleaned for key in _KEYPAD_MODIFY_FIELDS
        ):
            raise vol.Invalid(
                "Modify requires at least one of st, ty, tk, kp, pl, mn"
            ) from None
        return {**data, "actargs": cleaned}

    has_ids = False
    has_tks = False
    if "ids" in parsed and parsed["ids"] is not None:
        raw_ids = parsed["ids"]
        if not isinstance(raw_ids, list):
            raise vol.Invalid("'ids' must be a list of integers") from None
        parsed["ids"] = [
            _parse_redacted_int_range(uid, "ids", 1, 2000) for uid in raw_ids
        ]
        has_ids = bool(parsed["ids"])
    if "tks" in parsed and parsed["tks"] is not None:
        raw_tks = parsed["tks"]
        if not isinstance(raw_tks, list) or not all(
            _is_non_empty_str(tok) for tok in raw_tks
        ):
            raise vol.Invalid(
                "'tks' must be a list of non-empty credential strings"
            ) from None
        has_tks = bool(raw_tks)
    if not has_ids and not has_tks:
        raise vol.Invalid(
            "Delete requires non-empty 'ids' or 'tks'"
        ) from None
    return {**data, "actargs": _strip_none_values(parsed)}


def _validate_door_lock_temp_pw_args(value: Any) -> dict[str, Any]:
    """按门锁 PDF p6-9 校验临时密码参数；绝不回显 pw 明文。"""
    parsed = _parse_redacted_json_object(value)
    oper = parsed.get("oper")
    if oper not in _DOOR_LOCK_TEMP_PW_OPERS:
        raise vol.Invalid(
            "'oper' must be one of create, modify, delete"
        ) from None
    if oper == "delete":
        if not _is_non_empty_str(parsed.get("sn")):
            raise vol.Invalid("delete requires non-empty string 'sn'") from None
        return _strip_none_values(parsed)
    if oper == "modify":
        if not _is_non_empty_str(parsed.get("sn")):
            raise vol.Invalid("modify requires non-empty string 'sn'") from None
        if "en" not in parsed:
            raise vol.Invalid("modify requires 'en' (0 or 1)") from None
        parsed["en"] = _parse_redacted_int_range(parsed["en"], "en", 0, 1)
    if not _is_non_empty_str(parsed.get("name")):
        raise vol.Invalid("non-empty string 'name' is required") from None
    _parse_redacted_digits_secret(parsed.get("pw"), "pw", 6, 12)
    if "cnt" in parsed and parsed["cnt"] is not None:
        parsed["cnt"] = _parse_redacted_int_range(parsed["cnt"], "cnt", 0)
    has_sts = "sts" in parsed and parsed["sts"] is not None
    has_ets = "ets" in parsed and parsed["ets"] is not None
    if has_sts != has_ets:
        raise vol.Invalid("'sts' and 'ets' must be provided together") from None
    if has_sts and has_ets:
        sts = _parse_redacted_int_range(parsed["sts"], "sts", 0)
        ets = _parse_redacted_int_range(parsed["ets"], "ets", 0)
        if ets <= sts:
            raise vol.Invalid("'ets' must be greater than 'sts'") from None
        parsed["sts"] = sts
        parsed["ets"] = ets
    for cron_key in ("sprd", "eprd"):
        if cron_key in parsed and parsed[cron_key] is not None:
            if not _is_non_empty_str(parsed[cron_key]):
                raise vol.Invalid(
                    f"'{cron_key}' must be a non-empty string"
                ) from None
    return _strip_none_values(parsed)


def _validate_door_lock_v3_payload(data: dict[str, Any]) -> dict[str, Any]:
    """按门锁 PDF p9-14 校验 CtlDoorLockV3 入参；绝不回显 userpwd。"""
    act = data["act"]
    parsed = data.get("actargs")
    if act == "Info":
        if parsed is not None:
            raise vol.Invalid("Info does not accept 'actargs'") from None
        return data
    if parsed is None:
        raise vol.Invalid(f"{act} requires 'actargs'") from None
    args = dict(parsed)
    if act == "GetUsers":
        if "fromAID" not in args:
            raise vol.Invalid("GetUsers requires 'fromAID'") from None
        args["fromAID"] = _parse_redacted_int_range(args["fromAID"], "fromAID", 0)
        if "maxcnt" in args and args["maxcnt"] is not None:
            args["maxcnt"] = _parse_redacted_int_range(
                args["maxcnt"], "maxcnt", 1, 10
            )
    elif act == "AddUser":
        if "userid" not in args:
            raise vol.Invalid("AddUser requires 'userid'") from None
        args["userid"] = _parse_redacted_int_range(args["userid"], "userid", 0)
        _parse_redacted_digits_secret(args.get("userpwd"), "userpwd", 6, 24)
    else:
        if "userid" not in args:
            raise vol.Invalid("DelUser requires 'userid'") from None
        args["userid"] = _parse_redacted_int_range(args["userid"], "userid", 0)
    return {**data, "actargs": _strip_none_values(args)}


def _validate_door_lock_swifte_payload(data: dict[str, Any]) -> dict[str, Any]:
    """按门锁 PDF p15-22 校验 CtlDoorLockSwifte 入参；绝不回显密码或字节数组。"""
    act = data["act"]
    parsed = data.get("actargs")
    if act in _DOOR_LOCK_SWIFTE_NO_ARG_ACTS:
        if parsed is not None:
            raise vol.Invalid(f"{act} does not accept 'actargs'") from None
        return data
    if parsed is None:
        raise vol.Invalid(f"{act} requires 'actargs'") from None
    args = dict(parsed)
    if act == "GetUsers":
        if "fromAID" not in args:
            raise vol.Invalid("GetUsers requires 'fromAID'") from None
        args["fromAID"] = _parse_redacted_int_range(args["fromAID"], "fromAID", 0)
        if "maxcnt" in args and args["maxcnt"] is not None:
            args["maxcnt"] = _parse_redacted_int_range(
                args["maxcnt"], "maxcnt", 1, 7
            )
    elif act == "AddUser":
        if "userid" not in args:
            raise vol.Invalid("AddUser requires 'userid'") from None
        args["userid"] = _parse_redacted_int_range(
            args["userid"], "userid", 0, 0xFFFF
        )
        has_raw = "userpwdRaw" in args and args["userpwdRaw"] is not None
        has_pwd = "userpwd" in args and args["userpwd"] is not None
        if not has_raw and not has_pwd:
            raise vol.Invalid(
                "AddUser requires 'userpwd' or 'userpwdRaw'"
            ) from None
        if has_raw:
            args["userpwdRaw"] = _parse_redacted_byte_list(
                args["userpwdRaw"], "userpwdRaw"
            )
        if has_pwd and not has_raw:
            _parse_redacted_digits_secret(args["userpwd"], "userpwd", 4, 12)
        elif has_pwd and not isinstance(args["userpwd"], str):
            raise vol.Invalid("'userpwd' must be a string") from None
        if "userTimeLimitRaw" in args and args["userTimeLimitRaw"] is not None:
            args["userTimeLimitRaw"] = _parse_redacted_byte_list(
                args["userTimeLimitRaw"], "userTimeLimitRaw", exact_len=10
            )
        if "update" in args and args["update"] is not None:
            args["update"] = _parse_redacted_int_range(
                args["update"], "update", 0, 1
            )
    elif act in ("DelUser", "GetUser"):
        if "userid" not in args:
            raise vol.Invalid(f"{act} requires 'userid'") from None
        args["userid"] = _parse_redacted_int_range(
            args["userid"], "userid", 0, 0xFFFF
        )
    elif act == "SetMode":
        cleaned = _strip_none_values(args)
        if not cleaned:
            raise vol.Invalid("SetMode 'actargs' must not be empty") from None
        return {**data, "actargs": cleaned}
    elif args.get("operType") not in _DOOR_LOCK_SWIFTE_OPER_TYPES:
        raise vol.Invalid(
            "Oper requires 'operType' in ('Open', 'Close', 'KeepOpen')"
        ) from None
    return {**data, "actargs": _strip_none_values(args)}


GET_SECURITY_AREA_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("area_type"): vol.In(_SECURITY_AREA_TYPES),
        vol.Required("area_id"): _NON_EMPTY_STRING,
        vol.Optional("detailed", default=1): vol.All(
            _coerce_int_or_hex, vol.In((0, 1))
        ),
    }
)

CREATE_SECURITY_SUB_AREA_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("area_id"): _NON_EMPTY_STRING,
        vol.Required("name"): _NON_EMPTY_STRING,
        vol.Required("devices"): _validate_area_devices,
    }
)

MODIFY_SECURITY_AREA_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_HUB_FIELDS,
            vol.Required("area_type"): vol.In(_SECURITY_AREA_TYPES),
            vol.Required("area_id"): _NON_EMPTY_STRING,
            vol.Optional("name"): _optional_non_empty_str,
            vol.Optional("devices"): _validate_optional_area_devices,
        }
    ),
    _require_any_provided("name", "devices"),
)

DELETE_SECURITY_SUB_AREA_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Required("area_id"): _NON_EMPTY_STRING,
    }
)

SET_DEVICE_ATTRS_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("attrs"): _validate_non_empty_json_object,
    }
)

QUERY_KEYPAD_USERS_SCHEMA = vol.Schema(
    {
        **_STRICT_HUB_FIELDS,
        vol.Optional("page"): vol.All(_coerce_int_or_hex, vol.Range(min=1)),
        vol.Optional("page_size"): vol.All(
            _coerce_int_or_hex, vol.Range(min=1, max=200)
        ),
        vol.Optional("column_mode"): vol.All(_coerce_int_or_hex, vol.In((0, 1))),
        vol.Optional("where_cond"): _validate_redacted_optional_json_object,
        vol.Optional("sort_column"): _optional_non_empty_str,
        vol.Optional("sort_descending"): vol.All(
            _coerce_int_or_hex, vol.In((0, 1))
        ),
    }
)

OPERATE_KEYPAD_USER_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_HUB_FIELDS,
            vol.Required("act"): vol.In(_KEYPAD_OPER_ACTS),
            vol.Required("actargs"): _parse_redacted_json_object,
        }
    ),
    _validate_keypad_oper_payload,
)

RF4CE_SHUTTER_COMMAND_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("command"): vol.In(_RF4CE_SHUTTER_COMMANDS),
    }
)

RF4CE_CANCEL_COMMAND_SCHEMA = vol.Schema(_STRICT_HUB_FIELDS)

GET_DOOR_LOCK_USERS_SCHEMA = vol.Schema(_STRICT_DEVICE_FIELDS)

UNLOCK_DOOR_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Optional("tag"): _optional_non_empty_str,
    }
)

SET_DOOR_LOCK_TEMP_PASSWORD_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("args"): _validate_door_lock_temp_pw_args,
    }
)

CONTROL_DOOR_LOCK_V3_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_DEVICE_FIELDS,
            vol.Required("act"): vol.In(_DOOR_LOCK_V3_ACTS),
            vol.Optional("actargs"): _validate_redacted_optional_json_object,
        }
    ),
    _validate_door_lock_v3_payload,
)

CONTROL_DOOR_LOCK_SWIFTE_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_DEVICE_FIELDS,
            vol.Required("act"): vol.In(_DOOR_LOCK_SWIFTE_ACTS),
            vol.Optional("actargs"): _validate_redacted_optional_json_object,
        }
    ),
    _validate_door_lock_swifte_payload,
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """注册 LifeSmart 服务。"""
    hass.services.async_register(
        DOMAIN, "send_ir_keys", _async_send_ir_keys, schema=SEND_IR_KEYS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "send_ackeys", _async_send_ackeys, schema=SEND_ACKEYS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "trigger_scene", _async_trigger_scene, schema=TRIGGER_SCENE_SCHEMA
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        "press_switch",
        entity_domain=SWITCH_DOMAIN,
        schema=PRESS_SWITCH_SCHEMA,
        func="async_press",
    )
    hass.services.async_register(
        DOMAIN,
        "batch_set",
        _async_batch_set,
        schema=BATCH_SET_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "ep_cmd", _async_ep_cmd, schema=EP_CMD_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        "get_device_attrs",
        _async_get_device_attrs,
        schema=GET_DEVICE_ATTRS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "nature_control",
        _async_nature_control,
        schema=NATURE_CONTROL_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "get_gateways",
        _async_get_gateways,
        schema=GET_GATEWAYS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_gateway_state",
        _async_get_gateway_state,
        schema=GET_GATEWAY_STATE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "add_gateway",
        _async_add_gateway,
        schema=ADD_GATEWAY_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "add_device",
        _async_add_device,
        schema=ADD_DEVICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "remove_device",
        _async_remove_device,
        schema=REMOVE_DEVICE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "search_smart_devices",
        _async_search_smart_devices,
        schema=SEARCH_SMART_DEVICES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "add_smart_device",
        _async_add_smart_device,
        schema=ADD_SMART_DEVICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "search_idev",
        _async_search_idev,
        schema=SEARCH_IDEV_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "add_idev",
        _async_add_idev,
        schema=ADD_IDEV_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "add_ir_remote",
        _async_add_ir_remote,
        schema=ADD_IR_REMOTE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "delete_ir_remote",
        _async_delete_ir_remote,
        schema=DELETE_IR_REMOTE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "rename_ir_remote",
        _async_rename_ir_remote,
        schema=RENAME_IR_REMOTE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "send_multi_ir_keys",
        _async_send_multi_ir_keys,
        schema=SEND_MULTI_IR_KEYS_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "get_ir_remote",
        _async_get_ir_remote,
        schema=GET_IR_REMOTE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_ac_remote_state",
        _async_get_ac_remote_state,
        schema=GET_AC_REMOTE_STATE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    # --- ZigBeeCtl ---
    hass.services.async_register(
        DOMAIN,
        "zigbee_door_lock_command",
        _async_zigbee_door_lock_command,
        schema=ZIGBEE_DOOR_LOCK_COMMAND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "zigbee_set_command",
        _async_zigbee_set_command,
        schema=ZIGBEE_SET_COMMAND_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "zigbee_cancel_command",
        _async_zigbee_cancel_command,
        schema=ZIGBEE_CANCEL_COMMAND_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "zigbee_refresh_node_info",
        _async_zigbee_refresh_node_info,
        schema=ZIGBEE_REFRESH_NODE_INFO_SCHEMA,
    )
    # --- Local Web Core / AI / Fav / Spot ---
    hass.services.async_register(
        DOMAIN,
        "get_device",
        _async_get_device,
        schema=GET_DEVICE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_device_dd",
        _async_get_device_dd,
        schema=GET_DEVICE_DD_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_all_ais",
        _async_get_all_ais,
        schema=GET_ALL_AIS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_ai",
        _async_get_ai,
        schema=GET_AI_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "create_ai",
        _async_create_ai,
        schema=CREATE_AI_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "modify_ai",
        _async_modify_ai,
        schema=MODIFY_AI_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "delete_ai",
        _async_delete_ai,
        schema=DELETE_AI_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "control_ai",
        _async_control_ai,
        schema=CONTROL_AI_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "get_all_favorites",
        _async_get_all_favorites,
        schema=GET_ALL_FAVORITES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_favorite",
        _async_get_favorite,
        schema=GET_FAVORITE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "create_favorite",
        _async_create_favorite,
        schema=CREATE_FAVORITE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "modify_favorite",
        _async_modify_favorite,
        schema=MODIFY_FAVORITE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "delete_favorite",
        _async_delete_favorite,
        schema=DELETE_FAVORITE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "get_custom_ir_keys",
        _async_get_custom_ir_keys,
        schema=GET_CUSTOM_IR_KEYS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "get_ir_remote_feature",
        _async_get_ir_remote_feature,
        schema=GET_IR_REMOTE_FEATURE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "send_ir_codes",
        _async_send_ir_codes,
        schema=SEND_IR_CODES_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "learn_ir_code",
        _async_learn_ir_code,
        schema=LEARN_IR_CODE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "add_custom_ir_remote",
        _async_add_custom_ir_remote,
        schema=ADD_CUSTOM_IR_REMOTE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "set_ir_remote_codes",
        _async_set_ir_remote_codes,
        schema=SET_IR_REMOTE_CODES_SCHEMA,
    )
    # --- Local Web DEFED / Keypad / RF4CE / DoorLock ---
    hass.services.async_register(
        DOMAIN,
        "get_security_area",
        _async_get_security_area,
        schema=GET_SECURITY_AREA_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "create_security_sub_area",
        _async_create_security_sub_area,
        schema=CREATE_SECURITY_SUB_AREA_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "modify_security_area",
        _async_modify_security_area,
        schema=MODIFY_SECURITY_AREA_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "delete_security_sub_area",
        _async_delete_security_sub_area,
        schema=DELETE_SECURITY_SUB_AREA_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "set_device_attrs",
        _async_set_device_attrs,
        schema=SET_DEVICE_ATTRS_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "query_keypad_users",
        _async_query_keypad_users,
        schema=QUERY_KEYPAD_USERS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "operate_keypad_user",
        _async_operate_keypad_user,
        schema=OPERATE_KEYPAD_USER_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "rf4ce_shutter_command",
        _async_rf4ce_shutter_command,
        schema=RF4CE_SHUTTER_COMMAND_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "rf4ce_cancel_command",
        _async_rf4ce_cancel_command,
        schema=RF4CE_CANCEL_COMMAND_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "get_door_lock_users",
        _async_get_door_lock_users,
        schema=GET_DOOR_LOCK_USERS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "unlock_door",
        _async_unlock_door,
        schema=UNLOCK_DOOR_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        "set_door_lock_temp_password",
        _async_set_door_lock_temp_password,
        schema=SET_DOOR_LOCK_TEMP_PASSWORD_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "control_door_lock_v3",
        _async_control_door_lock_v3,
        schema=CONTROL_DOOR_LOCK_V3_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "control_door_lock_swifte",
        _async_control_door_lock_swifte,
        schema=CONTROL_DOOR_LOCK_SWIFTE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


async def _async_send_ir_keys(call: ServiceCall) -> None:
    """发送红外按键。"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_send_ir_key(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["category"],
            data["brand"],
            data["keys"],
            _blank_str_to_none(data.get("ai")) or "",
            _blank_str_to_none(data.get("idx")) or "",
        ),
    )


async def _async_send_ackeys(call: ServiceCall) -> None:
    """发送空调按键。"""
    data = call.data
    ac_options = {
        "agt": data[HUB_ID_KEY],
        "me": data[DEVICE_ID_KEY],
        "category": data["category"],
        "brand": data["brand"],
        "key": data["key"] if "key" in data else data["keys"],
        "power": data["power"],
        "mode": data["mode"],
        "temp": data["temp"],
        "wind": data["wind"],
        "swing": data["swing"],
    }
    ai = _blank_str_to_none(data.get("ai"))
    idx = _blank_str_to_none(data.get("idx"))
    if ai:
        ac_options["ai"] = ai
    if idx:
        ac_options["idx"] = idx
    if "keyDetail" in data:
        ac_options["keyDetail"] = data["keyDetail"]

    entry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_ir_control(
            data[DEVICE_ID_KEY], ac_options
        ),
    )


async def _async_trigger_scene(call: ServiceCall) -> None:
    """触发场景：给出 id 时按 id（云端也接受名称），只给 name 时按名称。"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()

    async def _async_set_scene() -> int:
        agt = data[HUB_ID_KEY]
        scene_ref = _blank_str_to_none(data.get("id"))
        if scene_ref:
            scene_id = await client.async_resolve_scene_id(agt, scene_ref)
        else:
            scene_id = await client.async_get_scene_id(agt, data["name"])
        if "type" not in data and "rgbw" not in data:
            return await client.async_set_scene(agt, scene_id)
        return await client.async_set_scene(
            agt,
            scene_id,
            scene_type=data.get("type"),
            rgbw=data.get("rgbw"),
        )

    await async_run_command(call.hass, entry, _async_set_scene())


async def _async_batch_set(call: ServiceCall) -> ServiceResponse:
    """批量快速设置同一智慧中心下多个设备的属性。(API: EpBatchSet)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_batch_set(
            data[HUB_ID_KEY],
            data["io_items"],
            speed=data.get("speed"),
            retry=data.get("retry"),
            check_io_stat=data.get("check_io_stat"),
            uid=data.get("uid"),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_ep_cmd(call: ServiceCall) -> None:
    """向设备发送复合高级命令。(API: EpCmd)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_ep_cmd(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["cmd"],
            data.get("cmdargs"),
        ),
    )


async def _async_get_device_attrs(call: ServiceCall) -> ServiceResponse:
    """获取设备扩展属性。(API: EpGetAttrs)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_device_attrs(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["attr_names"],
        ),
    )
    return {"attrs": result}


async def _async_nature_control(call: ServiceCall) -> ServiceResponse:
    """查询或设置 Nature 面板配置。(API: NatureCtl)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_nature_ctl(
            data[HUB_ID_KEY],
            data["act"],
            data.get("actargs"),
        ),
    )
    return {"result": result}


async def _async_get_gateways(call: ServiceCall) -> ServiceResponse:
    """获取账号下所有智慧中心列表。(API: EpGetAllAgts)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_all_agts(),
    )
    return {"gateways": result}


async def _async_get_gateway_state(call: ServiceCall) -> ServiceResponse:
    """获取智慧中心状态。(API: EpGetAgtState)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_agt_state(data[HUB_ID_KEY]),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_add_gateway(call: ServiceCall) -> ServiceResponse:
    """向账号增加智慧中心。(API: EpAddAgt)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_agt(data["sn"], data["name"]),
    )
    return {"gateways": result}


async def _async_add_device(call: ServiceCall) -> ServiceResponse:
    """向智慧中心添加子设备。(API: EpAdd)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_device(
            data[HUB_ID_KEY], _blank_str_to_none(data.get("optarg"))
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_remove_device(call: ServiceCall) -> None:
    """从智慧中心删除设备。(API: EpRemove)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    optarg = _blank_str_to_none(data.get("optarg"))
    client = entry.runtime_data.get_client()
    coro = (
        client.async_remove_device(data[HUB_ID_KEY], data[DEVICE_ID_KEY])
        if optarg is None
        else client.async_remove_device(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], optarg
        )
    )
    await async_run_command(call.hass, entry, coro)


async def _async_search_smart_devices(call: ServiceCall) -> ServiceResponse:
    """获取智慧中心搜索到的附近智慧设备。(API: EpSearchSmart)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_search_smart(
            data[HUB_ID_KEY], data["mode"]
        ),
    )
    return {"devices": result}


async def _async_add_smart_device(call: ServiceCall) -> ServiceResponse:
    """把搜索到的附近智慧设备添加到智慧中心。(API: EpAddSmart)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    raw_user = data.get("user")
    raw_pwd = data.get("pwd")
    has_user = isinstance(raw_user, str) and bool(raw_user.strip())
    has_pwd = isinstance(raw_pwd, str) and bool(raw_pwd.strip())
    if not has_user and not has_pwd:
        norm_user = None
        norm_pwd = None
    else:
        norm_user = raw_user if has_user else None
        norm_pwd = (
            raw_pwd if (has_pwd or (has_user and raw_pwd is not None)) else None
        )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_smart(
            data[HUB_ID_KEY],
            data["lsid"],
            data["ip"],
            data["name"],
            user=norm_user,
            pwd=norm_pwd,
        ),
    )
    return {"me": result}


async def _async_search_idev(call: ServiceCall) -> ServiceResponse:
    """获取智慧中心搜索到的附近 IP 网络设备。(API: EpSearchIDev)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_search_idev(
            data[HUB_ID_KEY], data["mode"]
        ),
    )
    return {"devices": result}


async def _async_add_idev(call: ServiceCall) -> ServiceResponse:
    """把搜索到的附近 IP 网络设备添加到智慧中心。(API: EpAddIDev)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_idev(
            data[HUB_ID_KEY],
            data["uuid"],
            data["dev_type"],
            data["host"],
            data["port"],
            data["name"],
            user=data.get("user"),
            pwd=data.get("pwd"),
        ),
    )
    return {"me": result}


async def _async_add_ir_remote(call: ServiceCall) -> ServiceResponse:
    """添加红外遥控器到超级碗。(API: AddRemote)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_ir_remote(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["category"],
            data["brand"],
            data["idx"],
            data["name"],
            ext_loc=_blank_str_to_none(data.get("ext_loc")),
        ),
    )
    return {"ai": result}


async def _async_delete_ir_remote(call: ServiceCall) -> None:
    """从超级碗删除红外遥控器。(API: DelRemote)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_del_ir_remote(
            data[HUB_ID_KEY], data["id"]
        ),
    )


async def _async_rename_ir_remote(call: ServiceCall) -> None:
    """修改超级碗上遥控器的名称或 ext_loc 属性。(API: SetRemoteName)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_set_ir_remote_name(
            data[HUB_ID_KEY],
            data["id"],
            _blank_str_to_none(data.get("name")),
            ext_loc=_blank_str_to_none(data.get("ext_loc")),
        ),
    )


async def _async_send_multi_ir_keys(call: ServiceCall) -> None:
    """一次下发多遥控器多按键指令。(API: SendRemotesKeys)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()
    if (
        client.supports(ClientCapability.SEND_REMOTES_KEYS)
        and getattr(client, "_send_remotes_keys_requires_brand", True)
        and any(
            not _is_non_empty_str(item.get("brand")) for item in data["keys"]
        )
    ):
        raise ServiceValidationError(
            "Cloud SendRemotesKeys requires a non-empty 'brand' in every item"
        )
    await async_run_command(
        call.hass,
        entry,
        client.async_send_remotes_keys(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data["keys"]
        ),
    )


async def _async_get_ir_remote(call: ServiceCall) -> ServiceResponse:
    """获取超级碗上指定遥控器的详细信息。(API: GetRemote)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_ir_remote(
            data[HUB_ID_KEY], data["ai"], data["need_keys"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_get_ac_remote_state(call: ServiceCall) -> ServiceResponse:
    """获取空调遥控器当前设置。(API: GetACRemoteState)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_ac_remote_state(
            data[HUB_ID_KEY], data["ai"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


# --- ZigBeeCtl ---


async def _async_zigbee_door_lock_command(call: ServiceCall) -> ServiceResponse:
    """执行 ZigBee 门锁控制或查询指令。(API: ZigBeeCtl.ExecuteDoorLockCommand)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_zigbee_door_lock_command(
            data[HUB_ID_KEY],
            me=_blank_str_to_none(data.get(DEVICE_ID_KEY)),
            idx=data.get("idx"),
            zcl=data["zcl"],
            endpoint=data["endpoint"],
            command=data["command"],
            command_data=data.get("command_data", []),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_zigbee_set_command(call: ServiceCall) -> None:
    """下发 ZigBee ZCL 簇命令。(API: ZigBeeCtl.SetCommand，仅云端)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_zigbee_set_command(
            data[HUB_ID_KEY],
            me=_blank_str_to_none(data.get(DEVICE_ID_KEY)),
            idx=data.get("idx"),
            zcl=data["zcl"],
            endpoint=data["endpoint"],
            command_data=data["command_data"],
        ),
    )


async def _async_zigbee_cancel_command(call: ServiceCall) -> None:
    """取消智慧中心正在执行的 ZigBee 命令。(API: ZigBeeCtl.CancelCommand)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_zigbee_cancel_command(
            data[HUB_ID_KEY]
        ),
    )


async def _async_zigbee_refresh_node_info(call: ServiceCall) -> None:
    """刷新 ZigBee 设备簇属性。(API: ZigBeeCtl.RefreshNodeInfo)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_zigbee_refresh_node_info(
            data[HUB_ID_KEY],
            me=_blank_str_to_none(data.get(DEVICE_ID_KEY)),
            idx=data.get("idx"),
        ),
    )


# --- Local Web Core / AI / Fav / Spot ---


async def _async_get_device(call: ServiceCall) -> ServiceResponse:
    """获取指定子设备信息。(API: EpGet)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_device(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_get_device_dd(call: ServiceCall) -> ServiceResponse:
    """从指定子设备自身直接获取 IO 状态。(API: EpGetDD)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_device_dd(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data.get("idx")
        ),
    )
    return {"ios": result}


async def _async_get_all_ais(call: ServiceCall) -> ServiceResponse:
    """获取智慧中心上所有 AI 配置列表。(API: GetAllAIs)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_all_ais(data[HUB_ID_KEY]),
    )
    return {"ais": result}


async def _async_get_ai(call: ServiceCall) -> ServiceResponse:
    """获取指定 AI 的详细配置。(API: GetAI)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_ai(
            data[HUB_ID_KEY],
            data["id"],
            lang=_blank_str_to_none(data.get("lang")),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_create_ai(call: ServiceCall) -> ServiceResponse:
    """在智慧中心上创建 AI 实例。(API: CreateAI)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_create_ai(
            data[HUB_ID_KEY], data["ai"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_modify_ai(call: ServiceCall) -> None:
    """修改指定 AI 的名称、扩展属性或配置。(API: ModifyAI)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_modify_ai(
            data[HUB_ID_KEY],
            data["id"],
            name=_blank_str_to_none(data.get("name")),
            ext_loc=_blank_str_to_none(data.get("ext_loc")),
            config=_blank_str_to_none(data.get("config")),
        ),
    )


async def _async_delete_ai(call: ServiceCall) -> None:
    """删除指定 AI 实例。(API: DeleteAI)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_delete_ai(
            data[HUB_ID_KEY], data["id"]
        ),
    )


async def _async_control_ai(call: ServiceCall) -> None:
    """向指定 AI 发送控制指令。(API: ControlAI)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_control_ai(
            data[HUB_ID_KEY],
            data["id"],
            data["control"],
            non_resp=data["non_resp"],
        ),
    )


async def _async_get_all_favorites(call: ServiceCall) -> ServiceResponse:
    """获取所有 Favorite 区域组配置。(API: FavGetAll)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_all_favorites(
            data[HUB_ID_KEY], data["degree"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_get_favorite(call: ServiceCall) -> ServiceResponse:
    """获取单个 Favorite 区域组配置。(API: FavGetOne)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_favorite(
            data[HUB_ID_KEY], data["fav_id"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_create_favorite(call: ServiceCall) -> ServiceResponse:
    """创建新的 Favorite 区域组。(API: FavAddOne)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_create_favorite(
            data[HUB_ID_KEY],
            data["name"],
            loc=_blank_str_to_none(data.get("loc")),
            index=data.get("index"),
            items=_blank_str_to_none(data.get("items")),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_modify_favorite(call: ServiceCall) -> None:
    """修改已存在 Favorite 区域组配置。(API: FavSetOne)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_modify_favorite(
            data[HUB_ID_KEY],
            data["fav_id"],
            name=_blank_str_to_none(data.get("name")),
            loc=_blank_str_to_none(data.get("loc")),
            index=data.get("index"),
            items=_blank_str_to_none(data.get("items")),
        ),
    )


async def _async_delete_favorite(call: ServiceCall) -> None:
    """删除已存在 Favorite 区域组。(API: FavRemoveOne)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_delete_favorite(
            data[HUB_ID_KEY], data["fav_id"]
        ),
    )


async def _async_get_custom_ir_keys(call: ServiceCall) -> ServiceResponse:
    """获取超级碗自定义遥控器按键列表。(API: GetCustomKeys)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_custom_ir_keys(
            data[HUB_ID_KEY], data["ai"]
        ),
    )
    return {"keys": result}


async def _async_get_ir_remote_feature(call: ServiceCall) -> ServiceResponse:
    """获取超级碗已创建遥控器特性。(API: GetRemoteFeature)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_ir_remote_feature(
            data[HUB_ID_KEY], data["category"], data["ai"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_send_ir_codes(call: ServiceCall) -> None:
    """通过超级碗直接发射原始红外码。(API: SendCodes)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    compact_keys = json.dumps(
        data["keys"], separators=(",", ":"), ensure_ascii=False
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_send_ir_code(
            data[DEVICE_ID_KEY],
            {
                HUB_ID_KEY: data[HUB_ID_KEY],
                DEVICE_ID_KEY: data[DEVICE_ID_KEY],
                "keys": compact_keys,
            },
        ),
    )


async def _async_learn_ir_code(call: ServiceCall) -> ServiceResponse:
    """通过超级碗学习一条红外键码。(API: LearnCode)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_learn_ir_code(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_add_custom_ir_remote(call: ServiceCall) -> ServiceResponse:
    """在超级碗上创建自定义红外遥控器。(API: AddCustomRemote)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_custom_ir_remote(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["name"],
            data["keys"],
        ),
    )
    return {"ai": result}


async def _async_set_ir_remote_codes(call: ServiceCall) -> None:
    """新增、修改或删除超级碗遥控器键红外码。(API: SetRemoteCodes)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_set_ir_remote_codes(
            data[HUB_ID_KEY], data["ai"], data["codes"]
        ),
    )


# --- Local Web DEFED / Keypad / RF4CE / DoorLock ---


async def _async_get_security_area(call: ServiceCall) -> ServiceResponse:
    """获取指定安防防区信息。(API: DfGetArea)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_security_area(
            data[HUB_ID_KEY],
            data["area_type"],
            data["area_id"],
            detailed=data.get("detailed"),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_create_security_sub_area(call: ServiceCall) -> None:
    """创建新的安防子防区。(API: DfCreateSubArea)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_create_security_sub_area(
            data[HUB_ID_KEY],
            data["area_id"],
            data["name"],
            data["devices"],
        ),
    )


async def _async_modify_security_area(call: ServiceCall) -> None:
    """修改指定安防防区的名称或设备列表。(API: DfModifyArea)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_modify_security_area(
            data[HUB_ID_KEY],
            data["area_type"],
            data["area_id"],
            name=_blank_str_to_none(data.get("name")),
            devices=data.get("devices"),
        ),
    )


async def _async_delete_security_sub_area(call: ServiceCall) -> None:
    """删除指定的安防子防区。(API: DfDeleteSubArea)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_delete_security_sub_area(
            data[HUB_ID_KEY], data["area_id"]
        ),
    )


async def _async_set_device_attrs(call: ServiceCall) -> None:
    """设置或删除设备的 P 扩展属性。(API: EpSetAttrs)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_set_device_attrs(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data["attrs"]
        ),
    )


async def _async_query_keypad_users(call: ServiceCall) -> ServiceResponse:
    """查询云防键盘用户列表；返回含敏感密钥，仅经响应返回调用方。(API: DfKeypadQueryUsers)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_query_keypad_users(
            data[HUB_ID_KEY],
            page=data.get("page"),
            page_size=data.get("page_size"),
            column_mode=data.get("column_mode"),
            where_cond=data.get("where_cond"),
            sort_column=_blank_str_to_none(data.get("sort_column")),
            sort_descending=data.get("sort_descending"),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_operate_keypad_user(call: ServiceCall) -> ServiceResponse:
    """新增、修改或删除云防键盘用户。(API: DfKeypadOperUser)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_operate_keypad_user(
            data[HUB_ID_KEY], data["act"], data["actargs"]
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_rf4ce_shutter_command(call: ServiceCall) -> None:
    """发送 RF4CE 卷帘门用户态控制指令。(API: RF4CECtl.ShutterCmd)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_rf4ce_shutter_command(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data["command"]
        ),
    )


async def _async_rf4ce_cancel_command(call: ServiceCall) -> None:
    """取消正在执行的 RF4CE 命令。(API: RF4CECtl.CancelCommand)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_rf4ce_cancel_command(
            data[HUB_ID_KEY]
        ),
    )


async def _async_get_door_lock_users(call: ServiceCall) -> ServiceResponse:
    """获取本地门锁配置的用户列表。(API: GetDoorLockUsers)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_get_door_lock_users(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY]
        ),
    )
    return {"users": result}


async def _async_unlock_door(call: ServiceCall) -> None:
    """远程打开本地门锁模块。(API: UnlockDoor)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_unlock_door(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            tag=_blank_str_to_none(data.get("tag")),
        ),
    )


async def _async_set_door_lock_temp_password(
    call: ServiceCall,
) -> ServiceResponse:
    """创建、修改或删除本地门锁临时密码用户。(API: SetDoorLockTempPwUser)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_set_door_lock_temp_password(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data["args"]
        ),
    )
    return {"result": result}


async def _async_control_door_lock_v3(call: ServiceCall) -> ServiceResponse:
    """查询或管理 LifeSmart V3 门锁用户。(API: CtlDoorLockV3)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_control_door_lock_v3(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["act"],
            actargs=data.get("actargs"),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}


async def _async_control_door_lock_swifte(call: ServiceCall) -> ServiceResponse:
    """查询、设置或控制 SWIFTE 门锁模块（不含固件升级）。(API: CtlDoorLockSwifte)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_control_door_lock_swifte(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["act"],
            actargs=data.get("actargs"),
        ),
    )
    return result if isinstance(result, dict) else {"result": result}
