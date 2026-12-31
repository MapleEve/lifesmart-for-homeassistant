"""核心设备、网关、场景、自然面板、通用属性与配对移除服务。"""

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv, service

from ..core.command_dispatch import async_run_command, async_run_query
from ..core.const import DEVICE_ID_KEY, DOMAIN, HUB_ID_KEY
from ..core.validation import HUB_CONFIG_READONLY_ACTS
from .validators import (
    _ENTRY_ONLY_FIELDS,
    _NON_EMPTY_STRING,
    _STRICT_DEVICE_FIELDS,
    _STRICT_HUB_FIELDS,
    _TARGET_FIELDS,
    ServiceSpec,
    _blank_str_to_none,
    _coerce_int_or_hex,
    _optional_non_empty_str,
    _require_non_empty,
    _validate_dd_idx,
    _validate_ep_set_var_cmddata,
    _validate_hub_config_query_payload,
    _validate_int32,
    _validate_json_object,
    _validate_non_empty_json_object,
    _validate_optional_attr_metas,
    _validate_optional_json_object,
    _validate_optional_need_detailed,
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
        vol.Optional("need_detailed"): _validate_optional_need_detailed,
    }
)

EP_SET_VAR_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("idx"): _validate_int32,
        vol.Required("cmd"): _validate_int32,
        vol.Required("cmddata"): _validate_ep_set_var_cmddata,
        vol.Optional("need_detailed"): _validate_optional_need_detailed,
    }
)

QUERY_HUB_CONFIG_SCHEMA = vol.All(
    vol.Schema(
        {
            **_STRICT_HUB_FIELDS,
            vol.Required("act"): vol.In(sorted(HUB_CONFIG_READONLY_ACTS)),
            vol.Optional("actargs"): _validate_optional_json_object,
        }
    ),
    _validate_hub_config_query_payload,
)

GET_DEVICE_ATTRS_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("attr_names"): vol.Any(
            _NON_EMPTY_STRING,
            vol.All([_NON_EMPTY_STRING], vol.Length(min=1)),
        ),
        vol.Optional("attr_metas"): _validate_optional_attr_metas,
    }
)

SET_DEVICE_ATTRS_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Required("attrs"): _validate_non_empty_json_object,
        vol.Optional("attr_metas"): _validate_optional_attr_metas,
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

GET_DEVICE_SCHEMA = vol.Schema(_STRICT_DEVICE_FIELDS)

GET_DEVICE_DD_SCHEMA = vol.Schema(
    {
        **_STRICT_DEVICE_FIELDS,
        vol.Optional("idx"): _validate_dd_idx,
    }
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


async def _async_ep_cmd(call: ServiceCall) -> ServiceResponse:
    """向设备发送复合高级命令。(API: EpCmd)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()
    if data.get("need_detailed") == 1:
        result = await async_run_query(
            call.hass,
            entry,
            client.async_ep_cmd(
                data[HUB_ID_KEY],
                data[DEVICE_ID_KEY],
                data["cmd"],
                data.get("cmdargs"),
                need_detailed=1,
            ),
        )
        return {"result": result}
    await async_run_command(
        call.hass,
        entry,
        client.async_ep_cmd(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["cmd"],
            data.get("cmdargs"),
        ),
    )
    return {"result": "ok"}


async def _async_ep_set_var(call: ServiceCall) -> ServiceResponse:
    """向设备发送低级命令（计量清零/485 透传）。(API: EpSetVar)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()
    if data.get("need_detailed") == 1:
        result = await async_run_query(
            call.hass,
            entry,
            client.async_ep_set_var(
                data[HUB_ID_KEY],
                data[DEVICE_ID_KEY],
                data["idx"],
                data["cmd"],
                data["cmddata"],
                need_detailed=1,
            ),
        )
        return {"result": result}
    await async_run_command(
        call.hass,
        entry,
        client.async_ep_set_var(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["idx"],
            data["cmd"],
            data["cmddata"],
        ),
    )
    return {"result": "ok"}


async def _async_query_hub_config(call: ServiceCall) -> ServiceResponse:
    """只读查询智慧中心配置（白名单动作）。(API: EpConfigAgt)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    result = await async_run_query(
        call.hass,
        entry,
        entry.runtime_data.get_client().async_query_hub_config(
            data[HUB_ID_KEY],
            data["act"],
            data.get("actargs"),
        ),
    )
    return {"result": result}


async def _async_get_device_attrs(call: ServiceCall) -> ServiceResponse:
    """获取设备扩展属性。(API: EpGetAttrs)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()
    attr_metas = data.get("attr_metas")
    coro = (
        client.async_get_device_attrs(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data["attr_names"]
        )
        if attr_metas is None
        else client.async_get_device_attrs(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["attr_names"],
            attr_metas=attr_metas,
        )
    )
    result = await async_run_query(call.hass, entry, coro)
    return {"attrs": result}


async def _async_set_device_attrs(call: ServiceCall) -> None:
    """设置或删除设备的 P 扩展属性。(API: EpSetAttrs)"""
    data = call.data
    entry = service.async_get_config_entry(
        call.hass, DOMAIN, data[ATTR_CONFIG_ENTRY_ID]
    )
    client = entry.runtime_data.get_client()
    attr_metas = data.get("attr_metas")
    coro = (
        client.async_set_device_attrs(
            data[HUB_ID_KEY], data[DEVICE_ID_KEY], data["attrs"]
        )
        if attr_metas is None
        else client.async_set_device_attrs(
            data[HUB_ID_KEY],
            data[DEVICE_ID_KEY],
            data["attrs"],
            attr_metas=attr_metas,
        )
    )
    await async_run_command(call.hass, entry, coro)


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


SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec("trigger_scene", _async_trigger_scene, TRIGGER_SCENE_SCHEMA),
    ServiceSpec(
        "batch_set",
        _async_batch_set,
        BATCH_SET_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "ep_cmd",
        _async_ep_cmd,
        EP_CMD_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "ep_set_var",
        _async_ep_set_var,
        EP_SET_VAR_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "query_hub_config",
        _async_query_hub_config,
        QUERY_HUB_CONFIG_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "get_device_attrs",
        _async_get_device_attrs,
        GET_DEVICE_ATTRS_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "set_device_attrs",
        _async_set_device_attrs,
        SET_DEVICE_ATTRS_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "nature_control",
        _async_nature_control,
        NATURE_CONTROL_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "get_gateways",
        _async_get_gateways,
        GET_GATEWAYS_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_gateway_state",
        _async_get_gateway_state,
        GET_GATEWAY_STATE_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "add_gateway",
        _async_add_gateway,
        ADD_GATEWAY_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "add_device",
        _async_add_device,
        ADD_DEVICE_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "remove_device",
        _async_remove_device,
        REMOVE_DEVICE_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "search_smart_devices",
        _async_search_smart_devices,
        SEARCH_SMART_DEVICES_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "add_smart_device",
        _async_add_smart_device,
        ADD_SMART_DEVICE_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "search_idev",
        _async_search_idev,
        SEARCH_IDEV_SCHEMA,
        SupportsResponse.ONLY,
        admin_only=True,
    ),
    ServiceSpec(
        "add_idev",
        _async_add_idev,
        ADD_IDEV_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "get_device",
        _async_get_device,
        GET_DEVICE_SCHEMA,
        SupportsResponse.ONLY,
    ),
    ServiceSpec(
        "get_device_dd",
        _async_get_device_dd,
        GET_DEVICE_DD_SCHEMA,
        SupportsResponse.ONLY,
    ),
)
