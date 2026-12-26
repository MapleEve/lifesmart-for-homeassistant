"""LifeSmart 诊断：收集 entry 配置、hub 设备表与客户端状态，脱敏后返回。"""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_TYPE, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .core.const import (
    CONF_EXCLUDE_AGTS,
    CONN_TYPE_LOCAL_WEB,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DEVICE_NAME_KEY,
    DEVICE_DATA_KEY,
    DEVICE_FULLCLS_KEY,
    DEVICE_VERSION_KEY,
    DOMAIN,
    HUB_ID_KEY,
    MANUFACTURER,
)
from .core.hub import LifeSmartConfigEntry
from .core.log_redaction import VENDOR_DEFAULT_PASSWORD

# 需要脱敏的账号与凭据字段；设备 ID、hub ID 等设备信息对排障有用，不得加入
TO_REDACT = {
    "password",
    "userpassword",
    "token",
    "usertoken",
    "apptoken",
    "appkey",
    "userid",
    "username",
    "email",
    "phone",
    "title",  # 云端条目的默认标题带 userid
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry
) -> dict[str, Any]:
    """返回配置条目的诊断信息。

    Args:
        hass: Home Assistant实例
        config_entry: 配置条目

    Returns:
        诊断数据字典，已脱敏处理
    """
    # 获取Hub数据
    if config_entry.state is not ConfigEntryState.LOADED:
        return {"error": "集成数据不存在"}

    hub = config_entry.runtime_data

    devices = hub.get_devices()
    # 统计Hub信息
    hubs = {device[HUB_ID_KEY] for device in devices if HUB_ID_KEY in device}
    exclude_devices, exclude_hubs = hub.get_exclude_config()
    if config_entry.data.get(CONF_TYPE) == CONN_TYPE_LOCAL_WEB:
        # hub 里的集合同时放带与不带后缀两种写法，个数按用户填写的算
        filled = config_entry.options.get(CONF_EXCLUDE_AGTS, "").split(",")
        exclude_hubs = {item.strip() for item in filled if item.strip()}

    diagnostics_data = {
        "config_entry": {
            "title": config_entry.title,
            "version": config_entry.version,
            "domain": config_entry.domain,
            "entry_id": config_entry.entry_id,
            "state": str(config_entry.state),
            "source": str(config_entry.source),
            "data": async_redact_data(config_entry.data, TO_REDACT),
            "options": async_redact_data(config_entry.options, TO_REDACT),
        },
        "hub_info": {
            "type": config_entry.data.get("type", "unknown"),
            "device_count": len(devices),
            "hub_count": len(hubs),
            "manufacturer": MANUFACTURER,
        },
        "client_status": {
            "client_type": "unknown",
            "connected": False,
        },
        "devices": [],
        "hubs": [
            async_redact_data({"hub_id": hub_id}, TO_REDACT) for hub_id in sorted(hubs)
        ],
        "exclude_config": {
            "excluded_device_count": len(exclude_devices),
            "excluded_hub_count": len(exclude_hubs),
        },
        "concurrency_stats": hub.get_concurrency_stats(),
    }

    # 收集设备信息（限制前15个设备避免数据过大）
    device_sample = devices[:15] if len(devices) > 15 else devices

    for device in device_sample:
        device_info = {
            "device_id": device.get(DEVICE_ID_KEY, "unknown"),
            "device_type": device.get(DEVICE_TYPE_KEY, "unknown"),
            "device_name": device.get(DEVICE_NAME_KEY, "unknown"),
            "hub_id": device.get(HUB_ID_KEY, "unknown"),
            "full_class": device.get(DEVICE_FULLCLS_KEY, "unknown"),
            "version": device.get(DEVICE_VERSION_KEY, "unknown"),
            "data_keys": (
                list(device.get(DEVICE_DATA_KEY, {}).keys())
                if device.get(DEVICE_DATA_KEY)
                else []
            ),
            "data_count": len(device.get(DEVICE_DATA_KEY, {})),
        }
        diagnostics_data["devices"].append(async_redact_data(device_info, TO_REDACT))

    # 收集客户端状态
    client = hub.get_client()
    if client:
        # connected 是客户端掌握的推送连接状态；云端客户端不掌握，记为 None
        diagnostics_data["client_status"] = {
            "client_type": type(client).__name__,
            "connected": client.push_connected,
        }

    result = async_redact_data(diagnostics_data, TO_REDACT)
    # async_redact_data 只按键名遮盖；本地账号与密码的缺省值都是 admin，恰为缺省值时
    # 写回原值，以便看出用户是否仍在用缺省密码
    for section, source in (
        ("data", config_entry.data),
        ("options", config_entry.options),
    ):
        for key in (CONF_USERNAME, CONF_PASSWORD):
            if source.get(key) == VENDOR_DEFAULT_PASSWORD:
                result["config_entry"][section][key] = source[key]
    return result


async def async_get_device_diagnostics(
    hass: HomeAssistant, config_entry: LifeSmartConfigEntry, device: Any
) -> dict[str, Any]:
    """返回设备级别的诊断信息。

    Args:
        hass: Home Assistant实例
        config_entry: 配置条目
        device: HA设备注册表中的设备实例

    Returns:
        设备诊断数据字典，已脱敏处理
    """
    # 获取Hub数据以匹配设备
    if config_entry.state is not ConfigEntryState.LOADED:
        return {"error": "集成数据不存在"}

    hub = config_entry.runtime_data

    # 从HA设备注册表设备构建诊断信息
    device_diagnostics = {
        "device_info": {
            "identifiers": list(device.identifiers) if device.identifiers else [],
            "name": device.name or "unknown",
            "model": device.model or "unknown",
            "manufacturer": device.manufacturer or MANUFACTURER,
            "sw_version": device.sw_version,
            "hw_version": device.hw_version,
            "entry_type": str(device.entry_type) if device.entry_type else None,
            "via_device_id": device.via_device_id,
            "area_id": device.area_id,
            "disabled_by": str(device.disabled_by) if device.disabled_by else None,
        },
        "raw_device_data": None,
        "collection_success": False,
    }

    # 尝试从Hub的设备列表中找到对应的原始设备数据
    devices = hub.get_devices()
    matched_device = None

    # 按（网关, 设备号）匹配设备标识；设备号只在一台网关内唯一
    identifiers = set(device.identifiers or ())
    for lifesmart_device in devices:
        identifier = (
            DOMAIN,
            lifesmart_device.get(HUB_ID_KEY),
            lifesmart_device.get(DEVICE_ID_KEY),
        )
        if identifier in identifiers:
            matched_device = lifesmart_device
            break

    if matched_device:
        # 收集原始设备数据
        device_diagnostics["raw_device_data"] = {
            "device_id": matched_device.get(DEVICE_ID_KEY, "unknown"),
            "device_type": matched_device.get(DEVICE_TYPE_KEY, "unknown"),
            "device_name": matched_device.get(DEVICE_NAME_KEY, "unknown"),
            "hub_id": matched_device.get(HUB_ID_KEY, "unknown"),
            "full_class": matched_device.get(DEVICE_FULLCLS_KEY, "unknown"),
            "version": matched_device.get(DEVICE_VERSION_KEY, "unknown"),
            "io_data_summary": _summarize_io_data(
                matched_device.get(DEVICE_DATA_KEY, {})
            ),
        }
        device_diagnostics["collection_success"] = True
    else:
        device_diagnostics["raw_device_data"] = "未找到对应的LifeSmart设备数据"

    return async_redact_data(device_diagnostics, TO_REDACT)


def _summarize_io_data(io_data: dict) -> dict[str, Any]:
    """安全地总结IO数据，避免暴露敏感信息。

    Args:
        io_data: 设备IO数据字典

    Returns:
        IO数据摘要
    """
    if not io_data or not isinstance(io_data, dict):
        return {"summary": "无IO数据"}

    summary = {
        "io_count": len(io_data),
        "io_keys": sorted(io_data.keys()),
        "io_types": {},
    }

    # 统计每个IO口的数据类型
    for key, value in io_data.items():
        if isinstance(value, dict):
            io_type = value.get("type", "unknown")
            io_val = value.get("val")
            summary["io_types"][key] = {
                "type": io_type,
                "has_val": io_val is not None,
                "val_type": type(io_val).__name__ if io_val is not None else None,
            }
        else:
            summary["io_types"][key] = {"data_format": "非标准格式"}

    return summary
