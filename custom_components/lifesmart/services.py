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
from homeassistant.helpers import config_validation as cv, service

from .core.command_dispatch import async_run_command, async_run_query
from .core.const import DEVICE_ID_KEY, DOMAIN, HUB_ID_KEY


def _is_non_empty(value: Any) -> bool:
    """判断值是否非空（None、空串与纯空白串视为空）。"""
    if isinstance(value, str):
        return bool(value.strip())
    return bool(value)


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
        vol.Optional("ext_loc"): _validate_optional_json_object,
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
            vol.Optional("ext_loc"): _validate_optional_json_object,
        }
    ),
    _require_non_empty("name", "ext_loc"),
)

_MULTI_IR_BASE_ITEM_FIELDS = {
    vol.Required("category"): _NON_EMPTY_STRING,
    vol.Required("brand"): _NON_EMPTY_STRING,
    vol.Required("ai"): _NON_EMPTY_STRING,
    vol.Optional("delay"): _validate_non_negative_number,
}
_MULTI_IR_AC_ITEM_SCHEMA = vol.Schema(
    {
        **_MULTI_IR_BASE_ITEM_FIELDS,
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
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_add_smart(
            data[HUB_ID_KEY],
            data["lsid"],
            data["ip"],
            data["name"],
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
    await async_run_command(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_send_remotes_keys(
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
