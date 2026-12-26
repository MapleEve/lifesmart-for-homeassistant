"""Shared helpers, constants and fixtures for LifeSmart service integration tests."""

from pathlib import Path
from unittest.mock import (
    AsyncMock,
    MagicMock,
)

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.const import (
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.helpers import generate_unique_id
from ..utils.helpers import (
    attach_hub,
    create_mock_hub,
    filter_devices_by_hub,
    resolve_test_io_command,
)
from ..utils.typed_factories import (
    create_mock_config_data,
    create_mock_lifesmart_devices,
)


SERVICES = (
    "send_ir_keys",
    "send_ackeys",
    "trigger_scene",
    "press_switch",
    "batch_set",
    "ep_cmd",
    "get_device_attrs",
    "nature_control",
    "get_gateways",
    "get_gateway_state",
    "add_gateway",
    "add_device",
    "remove_device",
    "search_smart_devices",
    "add_smart_device",
    "search_idev",
    "add_idev",
    "add_ir_remote",
    "delete_ir_remote",
    "rename_ir_remote",
    "send_multi_ir_keys",
    "get_ir_remote",
    "get_ac_remote_state",
    # --- ZigBeeCtl ---
    "zigbee_door_lock_command",
    "zigbee_set_command",
    "zigbee_cancel_command",
    "zigbee_refresh_node_info",
)


EXCEPTION_KEYS = {
    "command_not_supported": ("entity_id", "command"),
    "api_error": ("error",),
    "communication_error": ("error",),
    "command_failed": ("code",),
    "auth_failed": (),
    "cannot_connect": ("error",),
    "auth_error": ("error",),
    "non_volatile_unsupported": (),
    "scene_not_found": ("name",),
    "scene_name_ambiguous": ("name", "ids"),
    "local_cannot_connect": ("host", "error"),
    "local_no_devices": ("host",),
    "local_login_rejected": ("host", "error"),
    "command_rejected": ("error",),
    "foreign_hub_device": ("agt",),
    "io_state_unknown": ("entity_id", "io"),
    "setting_locked_by_device": ("entity_id",),
    "capability_unsupported": ("capability",),
    "unknown_connection_type": ("type",),
    "ac_state_unknown": ("name",),
}


TRANSLATIONS_DIR = Path(__file__).parents[2] / "translations"


def _create_client():
    """返回各下发方法默认返回 0 的客户端替身。"""
    client = MagicMock()
    client.async_send_ir_key = AsyncMock(return_value=0)
    client.async_ir_control = AsyncMock(return_value=0)
    client.async_set_scene = AsyncMock(return_value=0)
    client.async_get_scene_id = AsyncMock(return_value="id_by_name")
    client.async_resolve_scene_id = AsyncMock(side_effect=lambda agt, scene: scene)
    client.async_send_single_command = AsyncMock(return_value=0)
    return client


def _ir_keys_data(entry_id, agt="test_hub"):
    return {
        ATTR_CONFIG_ENTRY_ID: entry_id,
        HUB_ID_KEY: agt,
        "ai": "test_ai",
        DEVICE_ID_KEY: "test_device",
        "category": "tv",
        "brand": "samsung",
        "keys": ["power", "volume_up"],
    }


def _ackeys_data(entry_id, agt="test_hub"):
    return {
        ATTR_CONFIG_ENTRY_ID: entry_id,
        HUB_ID_KEY: agt,
        "ai": "test_ai_ac",
        DEVICE_ID_KEY: "test_spot",
        "category": "ac",
        "brand": "daikin",
        "keys": "power",
        "power": 1,
        "mode": 1,
        "temp": 26,
        "wind": 2,
        "swing": 0,
    }


def _scene_data(entry_id, agt="test_hub"):
    return {ATTR_CONFIG_ENTRY_ID: entry_id, HUB_ID_KEY: agt, "id": "scene_123"}


AGT_SERVICE_CALLS = [
    ("send_ir_keys", _ir_keys_data, "async_send_ir_key"),
    ("send_ackeys", _ackeys_data, "async_ir_control"),
    ("trigger_scene", _scene_data, "async_set_scene"),
]


def _assert_translated(
    err, translation_key, placeholders, translation_domain=DOMAIN
):
    """断言异常带指定域（默认本集成）的翻译键与占位符。"""
    assert err.translation_domain == translation_domain
    assert err.translation_key == translation_key
    assert err.translation_placeholders == placeholders


def _assert_no_secret_in_invalid_chain(
    exc: BaseException, secret: str = "SECRET_PIN_XYZ"
) -> None:
    """沿 __cause__ 链断言：全链零明文且仅允许 vol.Invalid 包装链。"""
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None:
        assert id(cur) not in seen
        seen.add(id(cur))
        assert secret not in str(cur)
        assert secret not in repr(cur)
        cause = cur.__cause__
        if cause is not None:
            assert isinstance(cause, vol.Invalid)
        cur = cause
    assert cur is None


def _expected_press_args(device, sub_key, press_value):
    """按生产命令元数据推导 press 下发实参。"""
    command = resolve_test_io_command(
        device, "switch", sub_key, "press", press_value
    )
    return (
        device[HUB_ID_KEY],
        device[DEVICE_ID_KEY],
        command.idx,
        command.command_type,
        command.val,
    )


def _switch_entity_id(hass, device, sub_key):
    """返回工厂设备某开关 IO 口在实体注册表中的 entity_id。"""
    entity_id = er.async_get(hass).async_get_entity_id(
        "switch",
        DOMAIN,
        generate_unique_id(
            device[DEVICE_TYPE_KEY], device[HUB_ID_KEY], device[DEVICE_ID_KEY], sub_key
        ),
    )
    assert entity_id is not None, f"{device[DEVICE_ID_KEY]} {sub_key} 应生成开关实体"
    return entity_id


@pytest.fixture
async def setup_services(hass: HomeAssistant):
    """经真实 async_setup 加载集成（不挂任何 entry）。"""
    assert await async_setup_component(hass, DOMAIN, {})


def _attach_entry(hass, index, client, devices=None):
    """挂一个已加载 entry，hub 为 autospec 替身，设备取工厂设备中对应 agt 的那些。"""
    if devices is None:
        devices = filter_devices_by_hub(create_mock_lifesmart_devices(), index)
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=f"services_entry_{index}", title=f"Services {index}"
    )
    return attach_hub(hass, create_mock_hub(devices, client), entry)


def _attach_cloud_entry(hass, index, client):
    """挂一个带云端 data 的已加载 entry（reauth 流程读 entry 数据）。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=create_mock_config_data(),
        entry_id=f"services_cloud_entry_{index}",
        title=f"Services Cloud {index}",
    )
    devices = filter_devices_by_hub(create_mock_lifesmart_devices(), index)
    return attach_hub(hass, create_mock_hub(devices, client), entry)


def _attach_local_web_entry(hass, index, client):
    """挂一个带 local_web data 的已加载 entry（reauth 流程读 entry 数据）。"""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "type": "local_web",
            "host": "192.0.2.2",
            "port": 8008,
            "username": "admin",
            "password": "local-secret-password",
        },
        entry_id=f"services_local_web_entry_{index}",
        title=f"Services LocalWeb {index}",
    )
    devices = filter_devices_by_hub(create_mock_lifesmart_devices(), index)
    return attach_hub(hass, create_mock_hub(devices, client), entry)


def _reauth_flows(hass, entry):
    """返回 entry 上进行中的 reauth 流程。"""
    return list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
