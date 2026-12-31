"""ZigBeeCtl 服务。"""

from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import service

from ..core.command_dispatch import async_run_command, async_run_query
from ..core.const import DEVICE_ID_KEY, DOMAIN, HUB_ID_KEY
from .validators import (
    _STRICT_HUB_FIELDS,
    ServiceSpec,
    _blank_str_to_none,
    _coerce_int_or_hex,
    _is_non_empty,
    _optional_non_empty_str,
    _validate_zigbee_bytes,
    strip_credential_fields,
)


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
    cleaned = strip_credential_fields(result)
    return cleaned if isinstance(cleaned, dict) else {"result": cleaned}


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


SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec(
        "zigbee_door_lock_command",
        _async_zigbee_door_lock_command,
        ZIGBEE_DOOR_LOCK_COMMAND_SCHEMA,
        SupportsResponse.OPTIONAL,
        admin_only=True,
    ),
    ServiceSpec(
        "zigbee_set_command",
        _async_zigbee_set_command,
        ZIGBEE_SET_COMMAND_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "zigbee_cancel_command",
        _async_zigbee_cancel_command,
        ZIGBEE_CANCEL_COMMAND_SCHEMA,
        admin_only=True,
    ),
    ServiceSpec(
        "zigbee_refresh_node_info",
        _async_zigbee_refresh_node_info,
        ZIGBEE_REFRESH_NODE_INFO_SCHEMA,
        admin_only=True,
    ),
)
