"""AIAPI 与 FavAPI 自动化和收藏组服务。"""

import json
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv, service

from ..core.command_dispatch import async_run_command, async_run_query
from ..core.const import DOMAIN, HUB_ID_KEY
from .validators import (
    _NON_EMPTY_STRING,
    _STRICT_HUB_FIELDS,
    ServiceSpec,
    _blank_str_to_none,
    _coerce_int_or_hex,
    _optional_non_empty_str,
    _require_any_provided,
    _validate_json_object,
    _validate_non_empty_json_object,
    _validate_optional_ext_loc,
    _validate_optional_json_array_of_objects,
    _validate_optional_non_empty_json_object,
)


def _validate_control_ai_payload(value: Any) -> dict[str, Any] | str:
    """校验 ControlAI 的 control 对象，要求含非空 command 字段。"""
    validated = _validate_json_object(value)
    parsed = json.loads(validated) if isinstance(validated, str) else validated
    command = parsed.get("command")
    if not isinstance(command, str) or not command.strip():
        raise vol.Invalid("control must contain a non-empty 'command' string")
    return validated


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


SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec(
        "get_all_ais",
        _async_get_all_ais,
        GET_ALL_AIS_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_ai",
        _async_get_ai,
        GET_AI_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "create_ai",
        _async_create_ai,
        CREATE_AI_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "modify_ai",
        _async_modify_ai,
        MODIFY_AI_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "delete_ai",
        _async_delete_ai,
        DELETE_AI_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec("control_ai", _async_control_ai, CONTROL_AI_SCHEMA),
    ServiceSpec(
        "get_all_favorites",
        _async_get_all_favorites,
        GET_ALL_FAVORITES_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_favorite",
        _async_get_favorite,
        GET_FAVORITE_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "create_favorite",
        _async_create_favorite,
        CREATE_FAVORITE_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "modify_favorite",
        _async_modify_favorite,
        MODIFY_FAVORITE_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "delete_favorite",
        _async_delete_favorite,
        DELETE_FAVORITE_SCHEMA,
        admin_only=True,
    ),
)
