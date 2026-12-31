"""云端与本地超级碗红外/空调遥控服务。"""

import json
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, service

from ..core.client_base import ClientCapability
from ..core.command_dispatch import async_run_command, async_run_query
from ..core.const import (
    DEVICE_ID_KEY,
    DOMAIN,
    HUB_ID_KEY,
    IR_CODE_TYPE_STANDARD,
)
from .validators import (
    _NON_EMPTY_STRING,
    _STRICT_DEVICE_FIELDS,
    _STRICT_HUB_FIELDS,
    _TARGET_FIELDS,
    ServiceSpec,
    _blank_str_to_none,
    _coerce_int_or_hex,
    _is_non_empty_str,
    _optional_non_empty_str,
    _require_non_empty,
    _validate_json_object,
    _validate_non_negative_number,
    _validate_optional_non_empty_json_object,
)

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
            vol.Exclusive("key_detail", "key_detail"): cv.string,
            vol.Exclusive("keyDetail", "key_detail"): cv.string,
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
    key_detail = data.get("key_detail")
    if key_detail is None and "keyDetail" in data:
        key_detail = data["keyDetail"]
    if key_detail is not None:
        ac_options["keyDetail"] = key_detail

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


SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec("send_ir_keys", _async_send_ir_keys, SEND_IR_KEYS_SCHEMA),
    ServiceSpec("send_ackeys", _async_send_ackeys, SEND_ACKEYS_SCHEMA),
    ServiceSpec(
        "add_ir_remote",
        _async_add_ir_remote,
        ADD_IR_REMOTE_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "delete_ir_remote",
        _async_delete_ir_remote,
        DELETE_IR_REMOTE_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "rename_ir_remote",
        _async_rename_ir_remote,
        RENAME_IR_REMOTE_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "send_multi_ir_keys",
        _async_send_multi_ir_keys,
        SEND_MULTI_IR_KEYS_SCHEMA,
    ),
    ServiceSpec(
        "get_ir_remote",
        _async_get_ir_remote,
        GET_IR_REMOTE_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_ac_remote_state",
        _async_get_ac_remote_state,
        GET_AC_REMOTE_STATE_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_custom_ir_keys",
        _async_get_custom_ir_keys,
        GET_CUSTOM_IR_KEYS_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_ir_remote_feature",
        _async_get_ir_remote_feature,
        GET_IR_REMOTE_FEATURE_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec("send_ir_codes", _async_send_ir_codes, SEND_IR_CODES_SCHEMA),
    ServiceSpec(
        "learn_ir_code",
        _async_learn_ir_code,
        LEARN_IR_CODE_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "add_custom_ir_remote",
        _async_add_custom_ir_remote,
        ADD_CUSTOM_IR_REMOTE_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "set_ir_remote_codes",
        _async_set_ir_remote_codes,
        SET_IR_REMOTE_CODES_SCHEMA,
        admin_only=True,
    ),
)
