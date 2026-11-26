"""Batch7 high-yield client/protocol/helper/entity behavior tests.

These tests exercise real branch behavior while keeping all network and Home
Assistant boundaries mocked at the edge.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.const import Platform
from homeassistant.exceptions import HomeAssistantError, PlatformNotReady

from custom_components.lifesmart.core import client_base as client_base_mod
from custom_components.lifesmart.core.client.local_tcp_client import LifeSmartTCPClient
from custom_components.lifesmart.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart.core.const import (
    CMD_TYPE_OFF,
    CMD_TYPE_ON,
    CMD_TYPE_SET_CONFIG,
    CMD_TYPE_SET_VAL,
)
from custom_components.lifesmart.core.entity import LifeSmartEntity
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import (
    clean_device_name,
    generate_unique_id,
    get_device_version,
    get_entity_name,
    get_supported_platforms,
    has_io_data,
    is_device_online,
    is_multi_platform_device,
    is_versioned_device_type,
    should_create_entity,
    validate_device_data,
)


class RecordingClient(client_base_mod.LifeSmartClientBase):
    """Concrete client_base harness that records low-level commands."""

    def __init__(self):
        self.commands = []

    async def _async_get_all_devices(self, timeout=0):
        return [{"me": "dev"}]

    async def _async_send_single_command(self, agt, me, idx, command_type, val):
        self.commands.append((agt, me, idx, command_type, val))
        return 0

    async def _async_send_multi_command(self, agt, me, io_list):
        self.commands.append((agt, me, "multi", io_list))
        return 0

    async def _async_set_scene(self, agt, scene_name):
        return 10

    async def _async_send_ir_key(self, agt, me, category, brand, keys, ai="", idx=""):
        return 11

    async def _async_add_scene(self, agt, scene_name, actions):
        return 12

    async def _async_delete_scene(self, agt, scene_name):
        return 13

    async def _async_get_scene_list(self, agt):
        return [{"name": "scene"}]

    async def _async_get_room_list(self, agt):
        return [{"name": "room"}]

    async def _async_get_hub_list(self):
        return [{"agt": "hub"}]

    async def _async_change_device_icon(self, device_id, icon):
        return 14

    async def _async_set_device_eeprom(self, device_id, key, value):
        return 15

    async def _async_add_device_timer(self, device_id, cron_info, key):
        return 16

    async def _async_ir_control(self, device_id, options):
        return 17

    async def _async_send_ir_code(self, device_id, ir_data):
        return 18

    async def _async_ir_raw_control(self, device_id, raw_data):
        return 19

    async def _async_get_ir_remote_list(self, agt):
        return {"remote": True}


@pytest.fixture
def typed_resolver(monkeypatch):
    """PURE UNIT/SYNTHETIC resolver fixture；release-positive 必须用 production resolver。"""
    resolver = Mock()
    monkeypatch.setattr(client_base_mod, "get_device_resolver", lambda: resolver)
    monkeypatch.setattr(
        "custom_components.lifesmart.core.resolver.get_device_resolver",
        lambda: resolver,
    )
    return resolver


def io(commands):
    return {"commands": commands}


def platform_config(ios):
    return ios


@pytest.mark.asyncio
async def test_client_base_facades_and_no_generic_command_helpers():
    client = RecordingClient()

    assert await client.async_get_all_devices() == [{"me": "dev"}]
    assert await client.async_set_scene("agt", "scene") == 10
    assert await client.async_add_scene("agt", "new", "[]") == 12
    assert await client.async_delete_scene("agt", "old") == 13
    assert await client.async_get_scene_list("agt") == [{"name": "scene"}]
    assert await client.async_get_room_list("agt") == [{"name": "room"}]
    assert await client.async_get_hub_list() == [{"agt": "hub"}]
    assert await client.async_change_device_icon("dev", "icon") == 14
    assert await client.async_set_device_eeprom("dev", "k", "v") == 15
    assert await client.async_add_device_timer("dev", "* * *", "k") == 16
    assert await client.async_ir_control("dev", {"x": 1}) == 17
    assert await client.async_send_ir_code("dev", [1, 2]) == 18
    assert await client.async_ir_raw_control("dev", "raw") == 19
    assert await client.async_get_ir_remote_list("agt") == {"remote": True}

    assert not hasattr(client, "turn_on_light_switch_async")
    assert not hasattr(client, "turn_off_light_switch_async")
    assert not hasattr(client, "press_switch_async")


@pytest.mark.asyncio
async def test_client_base_cover_success_and_error_branches(
    monkeypatch, typed_resolver
):
    """PURE UNIT/client-boundary: injected resolver metadata drives cover facade branches."""
    client = RecordingClient()
    device = {"devtype": "SL_DOOYA", "data": {"P1": {"val": 0}}}
    monkeypatch.setattr(client_base_mod, "is_cover", lambda dev: True)
    monkeypatch.setattr(
        client_base_mod, "get_device_effective_type", lambda dev: dev["devtype"]
    )
    typed_resolver.get_platform_config.return_value = platform_config(
        {
            "P1": io(
                {
                    "open": {"type": CMD_TYPE_ON, "val": 1},
                    "close": {"type": CMD_TYPE_OFF, "val": 0},
                    "stop": {"type": CMD_TYPE_SET_CONFIG, "val": 0},
                    "set_position": {"type": CMD_TYPE_SET_VAL},
                }
            )
        }
    )

    assert await client.open_cover_async("agt", "me", device) == 0
    assert await client.close_cover_async("agt", "me", device) == 0
    assert await client.stop_cover_async("agt", "me", device) == 0
    assert await client.set_cover_position_async("agt", "me", 42, device) == 0
    assert client.commands[-4:] == [
        ("agt", "me", "P1", CMD_TYPE_ON, 1),
        ("agt", "me", "P1", CMD_TYPE_OFF, 0),
        ("agt", "me", "P1", CMD_TYPE_SET_CONFIG, 0),
        ("agt", "me", "P1", CMD_TYPE_SET_VAL, 42),
    ]

    typed_resolver.get_platform_config.return_value = platform_config({"P2": io({})})
    assert await client.open_cover_async("agt", "me", device) == -1
    assert await client.close_cover_async("agt", "me", device) == -1
    assert await client.stop_cover_async("agt", "me", device) == -1
    assert await client.set_cover_position_async("agt", "me", 50, device) == -1

    typed_resolver.get_platform_config.return_value = None
    assert await client.open_cover_async("agt", "me", device) == -1
    assert await client.close_cover_async("agt", "me", device) == -1

    monkeypatch.setattr(client_base_mod, "is_cover", lambda dev: False)
    assert await client.open_cover_async("agt", "me", device) == -1
    assert await client.close_cover_async("agt", "me", device) == -1

    monkeypatch.setattr(client_base_mod, "is_cover", lambda dev: True)
    # PURE UNIT negative guard: deliberately impossible command string must fail,
    # and is not a release-positive metadata fixture.
    typed_resolver.get_platform_config.return_value = platform_config(
        {"P1": io({"open": {"type": "CMD_TYPE_NOT_REAL", "val": 1}})}
    )
    with pytest.raises(ValueError, match="Invalid Gen2 command type"):
        await client.open_cover_async("agt", "me", device)


@pytest.mark.asyncio
async def test_client_base_climate_success_and_strict_failures(typed_resolver):
    """PURE UNIT/client-boundary: injected climate metadata drives facade branches."""
    client = RecordingClient()
    device = {"devtype": "SL_CP_AIR", "data": {"P1": {}, "P2": {}, "P3": {}, "P4": {}}}
    typed_resolver.get_platform_config.return_value = platform_config(
        {
            "P1": io(
                {
                    "on": {"type": CMD_TYPE_ON, "val": 1},
                    "off": {"type": CMD_TYPE_OFF, "val": 0},
                }
            ),
            "P2": io(
                {
                    "set_mode": {
                        "type": CMD_TYPE_SET_CONFIG,
                        "hvac_modes": {HVACMode.COOL: 7},
                    }
                }
            ),
            "P3": io({"set_temperature": {"type": CMD_TYPE_SET_VAL}}),
            "P4": io(
                {
                    "set_fan_speed": {
                        "type": CMD_TYPE_SET_CONFIG,
                        "fan_modes": {"low": 2},
                    }
                }
            ),
        }
    )

    assert (
        await client.async_set_climate_hvac_mode("agt", "me", device, HVACMode.OFF) == 0
    )
    assert (
        await client.async_set_climate_hvac_mode("agt", "me", device, HVACMode.COOL)
        == 0
    )
    assert await client.async_set_climate_temperature("agt", "me", device, 23.5) == 0
    assert await client.async_set_climate_fan_mode("agt", "me", device, "low") == 0
    assert client.commands[-5:] == [
        ("agt", "me", "P1", CMD_TYPE_OFF, 0),
        ("agt", "me", "P1", CMD_TYPE_ON, 1),
        ("agt", "me", "P2", CMD_TYPE_SET_CONFIG, 7),
        ("agt", "me", "P3", CMD_TYPE_SET_VAL, 235),
        ("agt", "me", "P4", CMD_TYPE_SET_CONFIG, 2),
    ]

    typed_resolver.get_platform_config.return_value = None
    with pytest.raises(HomeAssistantError, match="does not support climate platform"):
        await client.async_set_climate_temperature("agt", "me", device, 20)

    typed_resolver.get_platform_config.return_value = platform_config(
        {"P2": io({"set_mode": {"hvac_modes": {}}})}
    )
    with pytest.raises(HomeAssistantError, match="has no Gen2 on command"):
        await client.async_set_climate_hvac_mode("agt", "me", device, HVACMode.HEAT)

    unknown_device = {
        "devtype": "PURE_UNIT_UNKNOWN_CLIMATE",
        "data": {"P1": {}, "P2": {}},
    }
    typed_resolver.get_platform_config.return_value = platform_config(
        {
            "P1": io({"on": {"type": CMD_TYPE_ON, "val": 1}}),
            "P2": io({"set_mode": {"hvac_modes": {}}}),
        }
    )
    with pytest.raises(HomeAssistantError, match="does not support HVAC mode"):
        await client.async_set_climate_hvac_mode("agt", "me", unknown_device, "eco")

    typed_resolver.get_platform_config.return_value = platform_config(
        {"P4": io({"set_fan_speed": {"fan_modes": {}}})}
    )
    with pytest.raises(HomeAssistantError, match="does not support fan mode"):
        await client.async_set_climate_fan_mode("agt", "me", device, "turbo")

    typed_resolver.get_platform_config.return_value = platform_config(
        {"P9": io({"set_fan_speed": {"fan_modes": {"low": 1}}})}
    )
    with pytest.raises(HomeAssistantError, match="has no Gen2 fan mode command"):
        await client.async_set_climate_fan_mode("agt", "me", device, "low")


@pytest.fixture
def openapi_client(hass):
    return LifeSmartOpenAPIClient(
        hass, "cn2", "appkey", "apptoken", "usertoken", "userid", "password"
    )


@pytest.mark.asyncio
async def test_openapi_auth_and_core_api_edge_paths(openapi_client):
    with patch.object(
        openapi_client,
        "_post_and_parse",
        AsyncMock(return_value={"code": "bad", "message": "denied"}),
    ):
        with pytest.raises(LifeSmartAuthError, match="登录失败"):
            await openapi_client.login_async()

    with patch.object(
        openapi_client,
        "_post_and_parse",
        AsyncMock(
            side_effect=[
                {"code": "success", "token": "tok", "userid": "uid", "rgn": "cn2"},
                {"code": "bad", "message": "no auth"},
            ]
        ),
    ):
        with pytest.raises(LifeSmartAuthError, match="认证失败"):
            await openapi_client.login_async()

    with patch.object(
        openapi_client,
        "_post_and_parse",
        AsyncMock(return_value={"code": 2, "message": "expired"}),
    ):
        with pytest.raises(LifeSmartAuthError, match="刷新令牌失败"):
            await openapi_client.async_refresh_token()

    with patch.object(
        openapi_client,
        "_async_call_api",
        AsyncMock(return_value={"code": 0, "message": [1, 2]}),
    ):
        assert await openapi_client.get_all_device_async() == [1, 2]
    with patch.object(
        openapi_client,
        "_async_call_api",
        AsyncMock(return_value={"code": 0, "message": {"data": ["idx1"]}}),
    ):
        assert await openapi_client.get_ir_remote_indexes_async("ac", "brand") == [
            "idx1"
        ]
    with patch.object(
        openapi_client,
        "_async_call_api",
        AsyncMock(return_value={"code": 0, "message": {"data": {"PWR": "code"}}}),
    ):
        assert await openapi_client.get_ir_custom_keys_async(
            "agt", "ai", "tv", "brand"
        ) == {"PWR": "code"}
    with pytest.raises(ValueError, match="必须提供idx参数"):
        await openapi_client.get_ir_remote_feature_async("tv", "brand")


@pytest.mark.asyncio
async def test_openapi_scene_optional_ir_and_post_boundaries(openapi_client):
    with patch.object(
        openapi_client, "_async_get_scene_list", AsyncMock(return_value=[])
    ):
        assert await openapi_client.async_set_scene("agt", "missing") == -1

    with patch.object(
        openapi_client,
        "_async_get_scene_list",
        AsyncMock(side_effect=RuntimeError("boom")),
    ):
        with pytest.raises(RuntimeError, match="boom"):
            await openapi_client.async_set_scene("agt", "scene")

    with patch.object(
        openapi_client,
        "_async_call_api",
        AsyncMock(side_effect=LifeSmartAPIError("unsupported")),
    ):
        assert await openapi_client.async_add_scene("agt", "scene", "[]") == -1
        assert await openapi_client.async_change_device_icon("dev", "icon") == -1
        assert await openapi_client.async_set_device_eeprom("dev", "key", "value") == -1
        assert await openapi_client.async_add_device_timer("dev", "cron", "key") == -1
        assert await openapi_client.async_send_ir_code("dev", [1, 2, 255]) == -1
        assert await openapi_client.async_ir_raw_control("dev", "raw") == -1
        assert (
            await openapi_client.async_ir_control(
                "dev", {"agt": "agt", "category": "tv", "brand": "b"}
            )
            == -1
        )

    assert (
        await openapi_client.async_ir_control("dev", {"category": "tv", "brand": "b"})
        == -1
    )

    call = AsyncMock(return_value={"code": 0})
    with patch.object(openapi_client, "_async_call_api", call):
        assert (
            await openapi_client._send_ir_keys_api(
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "tv",
                    "brand": "b",
                    "keys": ["POWER"],
                    "ai": "ai",
                }
            )
            == 0
        )
        assert call.call_args.args[1]["keys"] == '["POWER"]'
        assert call.call_args.args[1]["ai"] == "ai"
        assert (
            await openapi_client._send_ac_keys_api(
                {
                    "agt": "agt",
                    "me": "me",
                    "category": "ac",
                    "brand": "b",
                    "idx": "idx",
                    "keyDetail": "detail",
                }
            )
            == 0
        )
        assert call.call_args.args[1]["keyDetail"] == "detail"
        assert await openapi_client.async_send_ir_code("dev", b"\x0a\xff") == -1
        assert await openapi_client.async_send_ir_code("dev", "rawstr") == -1
        assert (
            await openapi_client.async_send_ir_code(
                "dev", {"agt": "agt", "codes": b"\x0a\xff"}
            )
            == 0
        )
        assert "0AFF" in call.call_args.args[1]["keys"]

    response = Mock()
    response.raise_for_status = Mock()
    response.text = AsyncMock(return_value='{"code": 0}')
    context = AsyncMock()
    context.__aenter__.return_value = response
    session = Mock()
    session.post.return_value = context
    with patch(
        "custom_components.lifesmart.core.client.openapi_client.async_get_clientsession",
        return_value=session,
    ):
        assert (
            await openapi_client._post_async("http://example", "{}", {"h": "v"})
            == '{"code": 0}'
        )
        session.post.assert_called_once_with(
            "http://example", data="{}", headers={"h": "v"}
        )


@pytest.mark.asyncio
async def test_local_tcp_simple_protocol_boundaries(monkeypatch):
    client = LifeSmartTCPClient("127.0.0.1", 1234, "u", "p")
    assert client.is_connected is False
    client.disconnect()
    assert client.disconnected is True

    client.disconnected = False
    assert await client._send_packet(b"pkt") == -1

    writer = Mock()
    writer.is_closing.return_value = False
    writer.drain = AsyncMock()
    client.writer = writer
    client.reader = Mock()
    assert client.is_connected is True
    assert await client._send_packet(b"pkt") == 0
    writer.write.assert_called_with(b"pkt")

    client.devices = {"d1": {"me": "d1"}}
    client.device_ready.set()
    assert await client.get_all_device_async(timeout=0.01) == [{"me": "d1"}]
    client.device_ready.clear()
    assert await client.get_all_device_async(timeout=0.01) is False
    assert await client._async_get_all_devices(timeout=0.01) == []

    factory = Mock()
    factory.build_epset_packet.return_value = b"single"
    factory.build_multi_epset_packet.return_value = b"multi"
    factory.build_ir_control_packet.return_value = b"ir"
    factory.build_change_icon_packet.return_value = b"icon"
    factory.build_set_eeprom_packet.return_value = b"eeprom"
    factory.build_add_timer_packet.return_value = b"timer"
    factory.build_set_scene_packet.return_value = b"scene"
    factory.build_send_code_packet.return_value = b"code"
    factory.build_ir_raw_control_packet.return_value = b"raw"
    client._factory = factory
    client._send_packet = AsyncMock(return_value=0)

    assert await client._async_send_single_command("agt", "me", "P1", 1, 2) == 0
    assert await client._async_send_multi_command("agt", "me", [{"idx": "P1"}]) == 0
    assert (
        await client._async_send_ir_key("agt", "me", "tv", "b", "POWER", ai="ai") == 0
    )
    assert (
        await client._async_send_ir_key("agt", "me", "tv", "b", "POWER", idx="idx") == 0
    )
    with pytest.raises(ValueError):
        await client._async_send_ir_key("agt", "me", "tv", "b", "POWER")

    assert await client._async_get_hub_list() == []
    client.node_agt = "agt-local"
    assert await client._async_get_hub_list() == [
        {"agt": "agt-local", "name": "Local Hub agt-local"}
    ]
    with pytest.raises(PlatformNotReady):
        await client._async_get_scene_list("agt")
    with pytest.raises(PlatformNotReady):
        await client._async_get_room_list("agt")
    with pytest.raises(PlatformNotReady):
        await client._async_get_ir_remote_list("agt")

    assert await client._async_change_device_icon("dev", "icon") == 0
    assert await client._async_set_device_eeprom("dev", "k", "v") == 0
    assert await client._async_add_device_timer("dev", "cron", "k") == 0
    assert await client._async_ir_control("dev", {"x": 1}) == 0
    assert await client._async_send_ir_code("dev", [1]) == 0
    assert await client._async_ir_raw_control("dev", "raw") == 0
    assert await client._async_set_scene("agt", "scene") == 0

    client.set_scene_async = AsyncMock(return_value=-1)
    with pytest.raises(HomeAssistantError, match="Local scene execution failed"):
        await client._async_set_scene("agt", "bad")


@pytest.mark.asyncio
async def test_local_tcp_check_login_close_error_boundaries(monkeypatch):
    client = LifeSmartTCPClient("host", 1, "u", "p")
    writer = Mock()
    writer.drain = AsyncMock()
    writer.wait_closed = AsyncMock(side_effect=ConnectionResetError("reset"))
    reader = Mock()
    reader.read = AsyncMock(return_value=b"packet")
    monkeypatch.setattr(
        asyncio, "open_connection", AsyncMock(return_value=(reader, writer))
    )
    monkeypatch.setattr(
        client._proto, "decode", Mock(return_value=(b"", [None, {"ret": {}}]))
    )
    assert await client.check_login() is True
    writer.close.assert_called_once()

    client2 = LifeSmartTCPClient("host", 1, "u", "p")
    writer2 = Mock()
    writer2.drain = AsyncMock()
    writer2.wait_closed = AsyncMock(side_effect=RuntimeError("ignored"))
    reader2 = Mock()
    reader2.read = AsyncMock(return_value=b"")
    monkeypatch.setattr(
        asyncio, "open_connection", AsyncMock(return_value=(reader2, writer2))
    )
    with pytest.raises(asyncio.TimeoutError):
        await client2.check_login()
    writer2.close.assert_called_once()


@pytest.mark.asyncio
async def test_entity_availability_safe_calls_cleanup_and_device_info(monkeypatch):
    raw = {"agt": "agt", "me": "dev", "devtype": "SL_SW_IF1", "name": "Kitchen"}
    client = Mock()
    client.unsupported = AsyncMock(side_effect=PlatformNotReady("no local scenes"))
    client.ha_error = AsyncMock(side_effect=HomeAssistantError("ha bad"))
    client.unknown = AsyncMock(side_effect=RuntimeError("boom"))
    client.cleanup = AsyncMock()
    entity = LifeSmartEntity(raw, client)
    entity.entity_id = "switch.kitchen"
    entity.schedule_update_ha_state = Mock()

    entity.mark_function_unavailable("scene", "not supported")
    assert entity.is_function_available("scene") is False
    entity.mark_function_available("scene")
    assert entity.is_function_available("scene") is True
    entity.set_entity_availability(False, "offline")
    assert entity.available is False
    entity.schedule_update_ha_state.assert_called_once()
    assert await entity.safe_call_client_method("unsupported") is None
    with pytest.raises(HomeAssistantError):
        await entity.safe_call_client_method("ha_error")
    with pytest.raises(RuntimeError):
        await entity.safe_call_client_method("unknown")

    remove_ok = Mock()
    remove_bad = Mock(side_effect=RuntimeError("listener bad"))
    entity.register_listener(remove_ok)
    entity.register_listener(remove_bad)

    async def cancellable_sleep():
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            return "cancelled"

    pending = asyncio.create_task(cancellable_sleep())
    done = asyncio.create_task(asyncio.sleep(0))
    await done
    entity.add_cleanup_task(pending)
    entity.add_cleanup_task(done)
    cb_ok = Mock()
    cb_bad = Mock(side_effect=RuntimeError("cb bad"))
    async_cb = AsyncMock()
    entity.add_cleanup_callback(cb_ok)
    entity.add_cleanup_callback(cb_bad)
    entity.add_cleanup_callback(async_cb)

    await entity.async_will_remove_from_hass()
    assert pending.done()
    remove_ok.assert_called_once()
    remove_bad.assert_called_once()
    cb_ok.assert_called_once()
    cb_bad.assert_called_once()
    async_cb.assert_awaited_once()
    client.cleanup.assert_awaited_once()
    assert entity._cleanup_tasks == []
    assert entity._registered_listeners == []
    assert entity._cleanup_callbacks == []

    info = entity.device_info
    assert info["manufacturer"] == "lifesmart"
    assert info["model"] == "SL_SW_IF1"
    assert info["identifiers"] == {("lifesmart", "agt", "dev")}


@pytest.mark.asyncio
async def test_entity_cleanup_sync_client_cleanup_error_and_strict_device_info(
    monkeypatch,
):
    """PURE UNIT/SYNTHETIC 失败 resolver 路径，不作为 release-positive 元数据。"""
    raw = {"agt": "agt", "me": "dev", "devtype": "UNKNOWN"}
    client = Mock()
    client.cleanup = Mock(side_effect=RuntimeError("cleanup bad"))
    entity = LifeSmartEntity(raw, client)
    entity.entity_id = "sensor.dev"
    await entity.async_will_remove_from_hass()
    client.cleanup.assert_called_once()

    resolver = Mock()
    resolver.resolve_device_config.return_value = SimpleNamespace(
        success=False,
        device_config=None,
        error_message="unknown device type",
    )
    monkeypatch.setattr(
        "custom_components.lifesmart.core.entity.get_device_resolver", lambda: resolver
    )

    with pytest.raises(HomeAssistantError, match="failed strict Gen2 resolution"):
        entity.device_info


def test_helpers_business_logic(monkeypatch):
    assert (
        generate_unique_id("SL-SW/IF1", "agt-1", "me/2", "L1") == "slswif1_agt1_me2_l1"
    )
    assert clean_device_name("  Kitchen\x00  （Main）  ") == "Kitchen (Main)"
    assert clean_device_name(123) == ""

    monkeypatch.setattr(
        "custom_components.lifesmart.core.helpers.is_versioned_device",
        lambda devtype: devtype == "SL_SW_DM1",
    )
    assert (
        is_versioned_device_type({"devtype": "SL_SW_DM1", "fullCls": "SL_SW_DM1_V2"})
        is True
    )
    assert (
        is_versioned_device_type(
            {"devtype": "SL_SW_DM1", "fullCls": "SL_SW_DM1_V2"}, "V2"
        )
        is True
    )
    assert (
        is_versioned_device_type(
            {"devtype": "SL_SW_DM1", "fullCls": "SL_SW_DM1_V2"}, "V1"
        )
        is False
    )
    assert (
        is_versioned_device_type({"devtype": "SL_SW_IF1", "fullCls": "SL_SW_IF1"})
        is False
    )
    assert (
        get_device_version({"devtype": "SL_SW_DM1", "fullCls": "SL_SW_DM1_V3"}) == "V3"
    )
    assert get_device_version({"devtype": "SL_SW_DM1", "fullCls": "SL_SW_DM1"}) == ""
    assert get_device_version({"devtype": "SL_SW_IF1", "fullCls": "SL_SW_IF1_V1"}) == ""

    valid = {
        "devtype": "SL_SW_IF1",
        "me": "me",
        "agt": "agt",
        "data": {"L1": {"val": 1}},
    }
    assert validate_device_data(valid) is True
    assert validate_device_data("not dict") is False
    assert validate_device_data({"devtype": "x", "me": "me", "data": {}}) is False
    assert (
        validate_device_data({"devtype": "x", "me": "me", "agt": "agt", "data": []})
        is False
    )
    assert is_device_online(valid) is True
    assert is_device_online({"data": {}}) is False
    assert has_io_data(valid, "L1") is True
    assert has_io_data({"data": {"L1": None}}, "L1") is False

    monkeypatch.setattr(
        "custom_components.lifesmart.core.helpers.get_device_platform_mapping",
        lambda dev: {"switch": {}, "sensor": {}, "not_a_platform": {}},
    )
    assert get_supported_platforms(valid) == {Platform.SWITCH, Platform.SENSOR}
    assert is_multi_platform_device(valid) is True
    assert should_create_entity(valid, Platform.SWITCH) is True
    assert should_create_entity(valid, Platform.LIGHT) is False
    assert should_create_entity(valid, Platform.SWITCH, "L1") is True
    assert should_create_entity(valid, Platform.SWITCH, "L2") is False
    assert should_create_entity({"devtype": "x"}, Platform.SWITCH) is False

    assert (
        get_entity_name(
            {
                "name": "  My  Device  ",
                "devtype": "SL_SW_IF1",
                "me": "me",
                "agt": "agt",
                "data": {},
            },
            "L1",
            Platform.SWITCH,
        )
        == "My Device L1 (Switch)"
    )
    monkeypatch.setattr(
        "custom_components.lifesmart.core.helpers.get_device_platform_mapping",
        lambda dev: {"switch": {}},
    )
    assert get_entity_name({"name": "Solo"}, None, Platform.SWITCH) == "Solo"
