"""本地 DEFED 安防、云防键盘、RF4CE 卷帘与本地门锁服务。"""

import json
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import service

from ..core.command_dispatch import async_run_command, async_run_query
from ..core.const import DEVICE_ID_KEY, DOMAIN, HUB_ID_KEY
from .validators import (
    _NON_EMPTY_STRING,
    _STRICT_DEVICE_FIELDS,
    _STRICT_HUB_FIELDS,
    ServiceSpec,
    _blank_str_to_none,
    _coerce_int_or_hex,
    _is_non_empty_str,
    _optional_non_empty_str,
    _parse_redacted_byte_list,
    _parse_redacted_digits_secret,
    _parse_redacted_int_range,
    _parse_redacted_json_object,
    _require_any_provided,
    _strip_none_values,
    _validate_redacted_optional_json_object,
    strip_credential_fields,
)

_SECURITY_AREA_TYPES = ("main", "sub")
_KEYPAD_OPER_ACTS = ("Add", "Modify", "Delete")
_KEYPAD_USER_TYPES = ("key", "km5", "nfc")
_KEYPAD_MODIFY_FIELDS = ("st", "ty", "tk", "kp", "pl", "mn")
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


async def _async_query_keypad_users(call: ServiceCall) -> ServiceResponse:
    """查询云防键盘用户列表；返回前剥离明文密钥等凭据字段。(API: DfKeypadQueryUsers)"""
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
    cleaned = strip_credential_fields(result)
    return cleaned if isinstance(cleaned, dict) else {"result": cleaned}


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
    cleaned = strip_credential_fields(result)
    return cleaned if isinstance(cleaned, dict) else {"result": cleaned}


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
    return {"users": strip_credential_fields(result)}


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
    return {"result": strip_credential_fields(result)}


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
    cleaned = strip_credential_fields(result)
    return cleaned if isinstance(cleaned, dict) else {"result": cleaned}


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
    cleaned = strip_credential_fields(result)
    return cleaned if isinstance(cleaned, dict) else {"result": cleaned}


SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec(
        "get_security_area",
        _async_get_security_area,
        GET_SECURITY_AREA_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "create_security_sub_area",
        _async_create_security_sub_area,
        CREATE_SECURITY_SUB_AREA_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "modify_security_area",
        _async_modify_security_area,
        MODIFY_SECURITY_AREA_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "delete_security_sub_area",
        _async_delete_security_sub_area,
        DELETE_SECURITY_SUB_AREA_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "query_keypad_users",
        _async_query_keypad_users,
        QUERY_KEYPAD_USERS_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "operate_keypad_user",
        _async_operate_keypad_user,
        OPERATE_KEYPAD_USER_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "rf4ce_shutter_command",
        _async_rf4ce_shutter_command,
        RF4CE_SHUTTER_COMMAND_SCHEMA,
    ),
    ServiceSpec(
        "rf4ce_cancel_command",
        _async_rf4ce_cancel_command,
        RF4CE_CANCEL_COMMAND_SCHEMA,
    ),
    ServiceSpec(
        "get_door_lock_users",
        _async_get_door_lock_users,
        GET_DOOR_LOCK_USERS_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "unlock_door",
        _async_unlock_door,
        UNLOCK_DOOR_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "set_door_lock_temp_password",
        _async_set_door_lock_temp_password,
        SET_DOOR_LOCK_TEMP_PASSWORD_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "control_door_lock_v3",
        _async_control_door_lock_v3,
        CONTROL_DOOR_LOCK_V3_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "control_door_lock_swifte",
        _async_control_door_lock_swifte,
        CONTROL_DOOR_LOCK_SWIFTE_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
)
