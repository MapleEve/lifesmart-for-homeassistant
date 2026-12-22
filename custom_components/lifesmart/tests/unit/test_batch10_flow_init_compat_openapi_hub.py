"""Batch10 coverage for config_flow/__init__/openapi/hub real branches.

No real network: OpenAPI/WebSocket/HA service boundaries are mocked while real
control flow and error handling branches execute.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohttp import RequestInfo
from multidict import CIMultiDict, CIMultiDictProxy
from homeassistant.components.button import ButtonDeviceClass
from homeassistant.config_entries import (
    CONN_CLASS_CLOUD_PUSH,
    CONN_CLASS_LOCAL_PUSH,
    ConfigEntryState,
)
from homeassistant.const import CONF_REGION, CONF_TYPE, Platform
from homeassistant.exceptions import ConfigEntryNotReady
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart import (
    async_setup_entry,
    async_unload_entry,
    _async_update_listener,
)
from custom_components.lifesmart.config_flow import (
    LifeSmartConfigFlowHandler,
    LifeSmartOptionsFlowHandler,
)
from custom_components.lifesmart.core.client.openapi_client import (
    LifeSmartOpenAPIClient,
)
from custom_components.lifesmart.core.const import (
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERPASSWORD,
    CONF_LIFESMART_USERTOKEN,
    DEVICE_ID_KEY,
    DOMAIN,
    HUB_ID_KEY,
)
from custom_components.lifesmart.core.concurrency_manager import ConcurrencyManager
from custom_components.lifesmart.core.exceptions import (
    LifeSmartAPIError,
    LifeSmartAuthError,
)
from custom_components.lifesmart.core.helpers import generate_unique_id, push_signal
from custom_components.lifesmart.core.hub import LifeSmartHub, LifeSmartStateManager

from ..utils.helpers import create_mock_hub


@pytest.fixture
def cloud_entry():
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
            CONF_REGION: "cn2",
            CONF_LIFESMART_APPKEY: "appkey",
            CONF_LIFESMART_APPTOKEN: "apptoken",
            CONF_LIFESMART_USERID: "userid",
            CONF_LIFESMART_USERTOKEN: "token",
            CONF_LIFESMART_AUTH_METHOD: "token",
        },
        entry_id="batch10-entry",
        options={},
    )


def _patch_flow_renderers(flow):
    flow.async_show_form = MagicMock(
        side_effect=lambda **kwargs: {"type": "form", **kwargs}
    )
    flow.async_show_menu = MagicMock(
        side_effect=lambda **kwargs: {"type": "menu", **kwargs}
    )
    flow.async_create_entry = MagicMock(
        side_effect=lambda **kwargs: {"type": "create_entry", **kwargs}
    )
    flow.async_abort = MagicMock(
        side_effect=lambda **kwargs: {"type": "abort", **kwargs}
    )


@pytest.mark.asyncio
async def test_config_flow_cloud_error_paths_and_reauth_missing_entry(
    hass, cloud_entry
):
    flow = LifeSmartConfigFlowHandler()
    flow.hass = hass
    _patch_flow_renderers(flow)

    class BadState:
        config_data = {}

        def update_config(self, *_args, **_kwargs):
            raise RuntimeError("state broken")

        def get_default_values(self, _step):
            return {}

    flow._state = BadState()
    result = await flow.async_step_cloud({CONF_LIFESMART_AUTH_METHOD: "token"})
    assert result == {"type": "abort", "reason": "unknown_error"}

    flow = LifeSmartConfigFlowHandler()
    flow.hass = hass
    _patch_flow_renderers(flow)
    result = await flow.async_step_reauth({})
    assert result == {"type": "abort", "reason": "reauth_entry_not_found"}

    flow.context = {"entry_id": "missing"}
    result = await flow.async_step_reauth({})
    assert result == {"type": "abort", "reason": "reauth_entry_not_found"}


@pytest.mark.asyncio
async def test_config_flow_token_password_error_branches(hass, cloud_entry):
    flow = LifeSmartConfigFlowHandler()
    flow.hass = hass
    _patch_flow_renderers(flow)
    flow._state.config_data.update(cloud_entry.data)

    with patch(
        "custom_components.lifesmart.config_flow.validate_input",
        side_effect=LifeSmartAuthError("mapped", code=10005),
    ):
        token = await flow.async_step_cloud_token({CONF_LIFESMART_USERTOKEN: "bad"})
    assert token["errors"]["base"]

    with patch(
        "custom_components.lifesmart.config_flow.validate_input",
        side_effect=ConfigEntryNotReady("net"),
    ):
        password = await flow.async_step_cloud_password(
            {CONF_LIFESMART_USERPASSWORD: "pw"}
        )
    assert password["errors"] == {"base": "cannot_connect"}

    with patch(
        "custom_components.lifesmart.config_flow.validate_input",
        side_effect=LifeSmartAuthError("plain"),
    ):
        password = await flow.async_step_cloud_password(
            {CONF_LIFESMART_USERPASSWORD: "pw"}
        )
    assert password["errors"] == {"base": "invalid_auth"}


@pytest.mark.asyncio
async def test_options_flow_current_config_entry_and_remote_paths(hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    options = LifeSmartOptionsFlowHandler()
    options.hass = hass
    options.handler = cloud_entry.entry_id
    _patch_flow_renderers(options)

    menu = await options.async_step_init()
    assert menu["menu_options"] == ["main_params", "auth_params", "add_remote"]

    auth_menu = await options.async_step_auth_params(
        {CONF_LIFESMART_AUTH_METHOD: "token"}
    )
    assert auth_menu["step_id"] == "auth_token"

    with patch(
        "custom_components.lifesmart.config_flow.validate_input",
        new=AsyncMock(return_value={"title": "ok", "data": options.temp_data}),
    ):
        token_result = await options.async_step_auth_token(
            {CONF_LIFESMART_USERTOKEN: "fresh"}
        )
    assert token_result == {"type": "create_entry", "title": "", "data": {}}
    assert cloud_entry.data[CONF_LIFESMART_USERTOKEN] == "fresh"

    options.temp_data = cloud_entry.data.copy()
    with patch(
        "custom_components.lifesmart.config_flow.validate_input",
        new=AsyncMock(return_value={"title": "ok", "data": options.temp_data}),
    ):
        password_result = await options.async_step_auth_password(
            {CONF_LIFESMART_USERPASSWORD: "pw"}
        )
    assert password_result == {"type": "create_entry", "title": "", "data": {}}

    local_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_TYPE: CONN_CLASS_LOCAL_PUSH},
        entry_id="local-options-batch10",
        options={},
    )
    local_entry.add_to_hass(hass)
    local_options = LifeSmartOptionsFlowHandler()
    local_options.hass = hass
    local_options.handler = local_entry.entry_id
    _patch_flow_renderers(local_options)
    result = await local_options.async_step_auth_params()
    assert result == {"type": "abort", "reason": "local_no_auth_params"}


@pytest.mark.asyncio
async def test_options_flow_remote_success_and_api_error_paths(hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    options = LifeSmartOptionsFlowHandler()
    options.hass = hass
    options.handler = cloud_entry.entry_id
    _patch_flow_renderers(options)
    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        # async_step_add_remote(user_input) immediately enters select_category.
        # Keep that boundary mocked too so this options-flow unit test never
        # opens Home Assistant's shared aiohttp session or its SSL shutdown
        # helper thread during teardown.
        client = cls.return_value
        client.get_ir_categories_async = AsyncMock(return_value=["tv", "unknown"])
        first = await options.async_step_add_remote(
            {"remote_name": "TV", "hub_id": "agt", "device_id": "me"}
        )
    assert first["step_id"] == "select_category"

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        client = cls.return_value
        client.get_ir_categories_async = AsyncMock(return_value=["tv", "unknown"])
        result = await options.async_step_select_category()
    assert result["step_id"] == "select_category"
    assert options._get_category_label("tv") == "电视机"
    assert options._get_category_label("unknown") == "unknown"

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_brands_async = AsyncMock(return_value={"BrandA": 1})
        result = await options.async_step_select_category({"category": "tv"})
    assert result["step_id"] == "select_brand"

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_brands_async = AsyncMock(return_value={"BrandA": 1})
        result = await options.async_step_select_brand()
    assert result["step_id"] == "select_brand"

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_remote_indexes_async = AsyncMock(return_value=["001"])
        result = await options.async_step_select_brand({"brand": "BrandA"})
    assert result["step_id"] == "select_model"

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_remote_indexes_async = AsyncMock(return_value=["001"])
        result = await options.async_step_select_model()
    assert result["step_id"] == "select_model"

    final = await options.async_step_select_model({"idx": "001"})
    assert final["type"] == "create_entry"
    assert final["data"]["remotes"]["tv_BrandA_001"]["name"] == "TV"

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_categories_async = AsyncMock(
            side_effect=RuntimeError("api")
        )
        error_form = await options.async_step_select_category()
    assert error_form["errors"] == {"base": "cannot_connect"}

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_brands_async = AsyncMock(
            side_effect=RuntimeError("api")
        )
        abort = await options.async_step_select_brand()
    assert abort == {"type": "abort", "reason": "api_error"}

    with patch("custom_components.lifesmart.config_flow.LifeSmartOpenAPIClient") as cls:
        cls.return_value.get_ir_remote_indexes_async = AsyncMock(
            side_effect=RuntimeError("api")
        )
        abort = await options.async_step_select_model()
    assert abort == {"type": "abort", "reason": "api_error"}


@pytest.mark.asyncio
async def test_init_setup_not_ready_cleanup_and_unload_error_edges(hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    with patch("custom_components.lifesmart.LifeSmartHub") as hub_cls:
        hub_cls.return_value.async_setup = AsyncMock(
            side_effect=ConfigEntryNotReady("retry")
        )
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, cloud_entry)
    assert not hasattr(cloud_entry, "runtime_data")

    cloud_entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
    cloud_entry.runtime_data = create_mock_hub([], MagicMock())
    cloud_entry.runtime_data.platforms = [Platform.SWITCH]
    cloud_entry.runtime_data.async_unload.side_effect = RuntimeError("hub")
    with patch.object(
        hass.config_entries,
        "async_unload_platforms",
        AsyncMock(return_value=True),
    ):
        with pytest.raises(RuntimeError, match="hub"):
            await async_unload_entry(hass, cloud_entry)

    cloud_entry.runtime_data.async_unload.reset_mock()
    with patch.object(
        hass.config_entries,
        "async_unload_platforms",
        AsyncMock(side_effect=RuntimeError("unload")),
    ):
        with pytest.raises(RuntimeError, match="unload"):
            await async_unload_entry(hass, cloud_entry)
    cloud_entry.runtime_data.async_unload.assert_not_awaited()

    with patch.object(
        hass.config_entries,
        "async_reload",
        AsyncMock(side_effect=RuntimeError("reload")),
    ):
        with pytest.raises(RuntimeError, match="reload"):
            await _async_update_listener(hass, cloud_entry)


def test_remaining_ha_platform_contract_paths():
    from custom_components.lifesmart.core.const import SUPPORTED_PLATFORMS

    assert SUPPORTED_PLATFORMS
    if hasattr(ButtonDeviceClass, "IDENTIFY"):
        assert ButtonDeviceClass("identify") == ButtonDeviceClass.IDENTIFY
    else:
        with pytest.raises(ValueError):
            ButtonDeviceClass("identify")


@pytest.mark.asyncio
async def test_openapi_leftover_success_and_error_wrappers(hass):
    client = LifeSmartOpenAPIClient(hass, "cn2", "app", "appt", "user", "uid")
    calls = []

    async def fake_api(method, params=None, api_path="/api"):
        calls.append((method, params, api_path))
        return {"code": "0", "message": [{"id": "scene1", "name": "Scene"}]}

    client._async_call_api = fake_api
    assert await client._async_send_multi_command("agt", "me", [{"idx": "P1"}]) == 0
    assert await client._async_add_scene("agt", "New", "[]") == 0
    assert await client._async_delete_scene("agt", "Scene") == 0
    assert await client._async_get_room_list("agt") == [
        {"id": "scene1", "name": "Scene"}
    ]
    assert await client._async_get_hub_list() == [{"id": "scene1", "name": "Scene"}]
    assert await client._async_get_ir_remote_list("agt") == {}

    async def api_error(*_args, **_kwargs):
        raise LifeSmartAPIError("unsupported")

    client._async_call_api = api_error
    for method, args in (
        ("_async_delete_scene", ("agt", "Scene")),
        ("_async_change_device_icon", ("me", "icon")),
        ("_async_set_device_eeprom", ("me", "key", "value")),
        ("_async_add_device_timer", ("me", "* * * * *", "P1")),
        ("_async_ir_raw_control", ("me", "raw")),
    ):
        with pytest.raises(LifeSmartAPIError, match="unsupported"):
            await getattr(client, method)(*args)

    client._async_call_api = AsyncMock(return_value={"code": "0"})
    assert (
        await client._send_ac_keys_api(
            {
                "agt": "agt",
                "me": "me",
                "category": "ac",
                "brand": "b",
                "ai": "ai",
                "keyDetail": "x",
            }
        )
        == 0
    )


@pytest.mark.asyncio
async def test_hub_local_setup_and_data_error_paths(hass, cloud_entry):
    local_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: CONN_CLASS_LOCAL_PUSH,
            "host": "192.0.2.10",
            "port": 1234,
            "username": "admin",
            "password": "pw",
        },
        entry_id="batch10-local",
        options={},
    )
    local_entry.add_to_hass(hass)
    with patch("custom_components.lifesmart.core.hub.LifeSmartTCPClient") as cls:
        cls.return_value.async_connect = AsyncMock()
        cls.return_value.async_get_all_devices = AsyncMock(return_value=[{"me": "dev"}])
        hub = LifeSmartHub(hass, local_entry)
        await hub._setup_local_client()
    assert hub.devices == [{"me": "dev"}]
    hub._local_task.cancel()
    await asyncio.gather(hub._local_task, return_exceptions=True)

    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    msg = {DEVICE_ID_KEY: "dev", HUB_ID_KEY: "hub"}

    with patch(
        "custom_components.lifesmart.core.hub.async_dispatcher_send"
    ) as dispatch:
        await hub.data_update_handler({})
        dispatch.assert_not_called()
        await hub.data_update_handler({"msg": msg})

    unique_id = generate_unique_id("unknown", "hub", "dev", "")
    dispatch.assert_called_once_with(
        hass, push_signal(cloud_entry.entry_id, unique_id), msg
    )


class _FakeWs:
    closed = False

    async def send_str(self, _payload):
        return None

    async def receive(self, timeout=None):
        return SimpleNamespace(
            type=aiohttp.WSMsgType.TEXT, data='{"code":0,"message":"success"}'
        )

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration

    async def close(self, code=1000):
        self.closed = True
        return None

    async def wait_for_close(self):
        return None


@pytest.mark.asyncio
async def test_state_manager_connection_handler_error_matrix_and_stop_tasks(
    hass, cloud_entry
):
    cloud_entry.add_to_hass(hass)
    client = MagicMock()
    client.generate_wss_auth.return_value = json.dumps({"auth": "ok"})
    manager = LifeSmartStateManager(
        hass,
        cloud_entry,
        client,
        "wss://example.invalid/ws",
        AsyncMock(),
        AsyncMock(),
        ConcurrencyManager(),
        max_retries=3,
    )

    async def no_sleep(_delay):
        # 瞬时错误会无限重试，重试满 5 次后由外部停止，证明已越过 max_retries=3
        if manager._retry_count >= 5:
            manager._should_stop = True

    with patch("custom_components.lifesmart.core.hub.asyncio.sleep", no_sleep):
        manager._should_stop = False
        manager._create_websocket = AsyncMock(side_effect=PermissionError("denied"))
        await manager._connection_handler()
        assert manager._create_websocket.await_count == 1
        assert manager._should_stop is False

        err500 = aiohttp.ClientResponseError(
            RequestInfo("http://x", "GET", CIMultiDictProxy(CIMultiDict()), None),
            (),
            status=500,
        )
        manager._should_stop = False
        manager._retry_count = 0
        manager._create_websocket = AsyncMock(side_effect=err500)
        await manager._connection_handler()
        assert manager._create_websocket.await_count == 5

        err401 = aiohttp.ClientResponseError(
            RequestInfo("http://x", "GET", CIMultiDictProxy(CIMultiDict()), None),
            (),
            status=401,
        )
        manager._should_stop = False
        manager._retry_count = 0
        manager._create_websocket = AsyncMock(side_effect=err401)
        await manager._connection_handler()
        assert manager._create_websocket.await_count == 1
        assert manager._should_stop is False

        manager._should_stop = False
        manager._retry_count = 0
        manager._create_websocket = AsyncMock(
            side_effect=json.JSONDecodeError("bad", "{", 0)
        )
        await manager._connection_handler()
        assert manager._create_websocket.await_count == 5

        manager._should_stop = False
        manager._retry_count = 0
        manager._create_websocket = AsyncMock(side_effect=RuntimeError("unknown"))
        await manager._connection_handler()
        assert manager._unknown_error_count == 4
        assert manager._should_stop is False

    class CertSession:
        async def ws_connect(self, *args, **kwargs):
            conn_key = SimpleNamespace(host="example.invalid", port=443, is_ssl=True)
            raise aiohttp.ClientConnectorCertificateError(
                conn_key, RuntimeError("cert")
            )

    manager._create_websocket = LifeSmartStateManager._create_websocket.__get__(
        manager, LifeSmartStateManager
    )
    with patch(
        "custom_components.lifesmart.core.hub.async_get_clientsession",
        lambda _hass: CertSession(),
    ):
        with pytest.raises(aiohttp.ClientConnectorCertificateError):
            await manager._create_websocket()

    fake_ws = _FakeWs()
    manager._ws = fake_ws

    async def raises_done():
        raise RuntimeError("task boom")

    manager._ws_task = asyncio.create_task(raises_done())
    manager._token_task = None
    await asyncio.sleep(0)
    assert isinstance(manager._ws_task.exception(), RuntimeError)
    await manager.stop()
    assert fake_ws.closed is True


@pytest.mark.asyncio
async def test_state_manager_token_handler_no_expiry_valid_and_generic_error(
    hass, cloud_entry
):
    cloud_entry.add_to_hass(hass)
    client = MagicMock()
    client.async_refresh_token = AsyncMock(
        return_value={"usertoken": "new", "expiredtime": 9999999999}
    )
    manager = LifeSmartStateManager(
        hass,
        cloud_entry,
        client,
        "wss://example.invalid/ws",
        AsyncMock(),
        AsyncMock(),
        ConcurrencyManager(),
    )
    sleeps = []

    async def cancel_after_two(delay):
        sleeps.append(delay)
        if len(sleeps) >= 2:
            raise asyncio.CancelledError

    with patch("custom_components.lifesmart.core.hub.asyncio.sleep", cancel_after_two):
        await manager._token_refresh_handler()
    assert sleeps[:2] == [60, 3600]

    manager._token_expiry_time = 9999999999
    sleeps.clear()
    with (
        patch("custom_components.lifesmart.core.hub.asyncio.sleep", cancel_after_two),
        patch("custom_components.lifesmart.core.hub.time.time", lambda: 1000),
    ):
        await manager._token_refresh_handler()
    client.async_refresh_token.assert_not_called()

    manager._token_expiry_time = 1000
    manager.client.async_refresh_token = AsyncMock(side_effect=RuntimeError("generic"))
    sleeps.clear()

    async def stop_after_second(delay):
        sleeps.append(delay)
        if len(sleeps) >= 2:
            manager._should_stop = True

    with (
        patch("custom_components.lifesmart.core.hub.asyncio.sleep", stop_after_second),
        patch("custom_components.lifesmart.core.hub.time.time", lambda: 900),
    ):
        await manager._token_refresh_handler()
