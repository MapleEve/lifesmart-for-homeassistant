"""Batch2 real-behavior coverage for hub.py without real network."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import aiohttp
import pytest
from homeassistant.config_entries import CONN_CLASS_CLOUD_PUSH
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_TYPE, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lifesmart.core.client import LifeSmartTCPClient
from custom_components.lifesmart.core.concurrency_manager import ConcurrencyManager
from custom_components.lifesmart.core.const import (
    CONF_AI_INCLUDE_AGTS,
    CONF_AI_INCLUDE_ITEMS,
    CONF_EXCLUDE_AGTS,
    CONF_EXCLUDE_ITEMS,
    CONF_LIFESMART_APPKEY,
    CONF_LIFESMART_APPTOKEN,
    CONF_LIFESMART_AUTH_METHOD,
    CONF_LIFESMART_USERID,
    CONF_LIFESMART_USERPASSWORD,
    CONF_LIFESMART_USERTOKEN,
    CONF_WS_HEARTBEAT_INTERVAL,
    CONF_WS_MAX_RECONNECT_ATTEMPTS,
    CONF_WS_NETWORK_MODE,
    DEVICE_ID_KEY,
    DEVICE_TYPE_KEY,
    DOMAIN,
    HUB_ID_KEY,
    SUBDEVICE_INDEX_KEY,
)
from custom_components.lifesmart.core.exceptions import LifeSmartAPIError, LifeSmartAuthError
from custom_components.lifesmart.core.helpers import (
    generate_unique_id,
    push_signal,
    refresh_signal,
)
from custom_components.lifesmart.core.hub import LifeSmartHub, LifeSmartStateManager


@pytest.fixture
def cloud_entry():
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: CONN_CLASS_CLOUD_PUSH,
            CONF_LIFESMART_APPKEY: "appkey",
            CONF_LIFESMART_APPTOKEN: "apptoken",
            CONF_LIFESMART_USERID: "userid",
            CONF_LIFESMART_USERTOKEN: "old-token",
            CONF_LIFESMART_USERPASSWORD: "secret",
            CONF_LIFESMART_AUTH_METHOD: "token",
        },
        entry_id="entry-batch2",
        options={},
    )


@pytest.fixture
def local_entry():
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TYPE: "local_push",
            CONF_HOST: "192.0.2.10",
            CONF_PORT: 8888,
            CONF_USERNAME: "admin",
            CONF_PASSWORD: "pass",
        },
        entry_id="local-entry-batch2",
        options={},
    )


@pytest.mark.asyncio
async def test_oapi_authentication_password_login_updates_token_and_entry(
    hass, cloud_entry
):
    cloud_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        cloud_entry,
        data={**cloud_entry.data, CONF_LIFESMART_AUTH_METHOD: "password"},
    )
    hub = LifeSmartHub(hass, cloud_entry)
    client = MagicMock()
    client.login_async = AsyncMock(return_value={"usertoken": "login-token"})
    client.async_refresh_token = AsyncMock(
        return_value={"usertoken": "fresh-token", "expiredtime": 9876543210}
    )
    hub.client = client

    auth_response = await hub._handle_oapi_authentication(cloud_entry.data.copy())

    assert auth_response == {"usertoken": "fresh-token", "expiredtime": 9876543210}
    client.login_async.assert_awaited_once()
    client.async_refresh_token.assert_awaited_once()
    assert cloud_entry.data[CONF_LIFESMART_USERTOKEN] == "fresh-token"


@pytest.mark.asyncio
async def test_oapi_authentication_token_refresh_auth_error_propagates_without_reauth(
    hass, cloud_entry
):
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    client = MagicMock()
    client.async_refresh_token = AsyncMock(side_effect=LifeSmartAuthError("expired"))
    hub.client = client

    with patch.object(cloud_entry, "async_start_reauth") as reauth:
        with pytest.raises(LifeSmartAuthError):
            await hub._handle_oapi_authentication(cloud_entry.data.copy())

    reauth.assert_not_called()


@pytest.mark.asyncio
async def test_setup_local_client_cleans_cancelled_task_when_no_devices(
    hass, local_entry
):
    local_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, local_entry)

    async def never_finishes():
        await asyncio.Event().wait()

    pending_task = asyncio.create_task(never_finishes())

    def fake_create_task(hass_arg, coro, name, eager_start=True):
        assert asyncio.iscoroutine(coro)
        coro.close()
        return pending_task

    with patch("custom_components.lifesmart.core.hub.LifeSmartTCPClient") as cls:
        client = cls.return_value
        client.async_connect = AsyncMock()
        client.async_get_all_devices = AsyncMock(return_value=[])
        with patch.object(
            local_entry, "async_create_background_task", side_effect=fake_create_task
        ):
            with pytest.raises(ConfigEntryNotReady):
                await hub._setup_local_client()

    assert pending_task.cancelled()


@pytest.mark.asyncio
async def test_hub_update_filters_dispatches_syncs_and_recovers(hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        cloud_entry,
        options={
            CONF_EXCLUDE_ITEMS: "blocked-device",
            CONF_EXCLUDE_AGTS: "blocked-hub",
            CONF_AI_INCLUDE_ITEMS: "ai-device",
            CONF_AI_INCLUDE_AGTS: "ai-hub",
        },
    )
    hub = LifeSmartHub(hass, cloud_entry)

    dispatched = []

    def fake_dispatch(hass_arg, signal, data=None):
        dispatched.append((hass_arg, signal, data))

    normal_payload = {
        "msg": {
            DEVICE_TYPE_KEY: "SL_SW_IF3",
            HUB_ID_KEY: "hub1",
            DEVICE_ID_KEY: "device1",
            SUBDEVICE_INDEX_KEY: "P1",
            "val": 1,
        }
    }
    blocked_payload = {
        "msg": {
            DEVICE_TYPE_KEY: "SL_SW_IF3",
            HUB_ID_KEY: "blocked-hub",
            DEVICE_ID_KEY: "blocked-device",
            SUBDEVICE_INDEX_KEY: "P1",
        }
    }
    ai_payload = {
        "msg": {
            DEVICE_TYPE_KEY: "SL_SCENE",
            HUB_ID_KEY: "ai-hub",
            DEVICE_ID_KEY: "ai-device",
            SUBDEVICE_INDEX_KEY: "s",
        }
    }

    with patch("custom_components.lifesmart.core.hub.async_dispatcher_send", fake_dispatch):
        await hub.data_update_handler(normal_payload)
        await hub.data_update_handler(blocked_payload)
        with patch.object(hub, "_handle_ai_event", wraps=hub._handle_ai_event) as ai:
            await hub.data_update_handler(ai_payload)
            ai.assert_called_once()

    assert dispatched[0][1].startswith(push_signal(cloud_entry.entry_id, "sl_sw_if3"))


class FakeWebSocket:
    def __init__(self, response):
        self.response = response
        self.sent = []
        self.closed = False
        self.close_calls = []
        self._messages = []

    async def send_str(self, payload):
        self.sent.append(payload)

    async def receive(self, timeout=None):
        self.receive_timeout = timeout
        return self.response

    async def close(self, code=1000):
        self.close_calls.append(code)
        self.closed = True

    def queue_messages(self, *messages):
        self._messages.extend(messages)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._messages:
            raise StopAsyncIteration
        return self._messages.pop(0)


def make_manager(hass, cloud_entry, *, options=None, push_callback=None):
    if options:
        hass.config_entries.async_update_entry(cloud_entry, options=options)
    client = MagicMock()
    client.generate_wss_auth.return_value = json.dumps({"auth": "ok"})
    client.async_refresh_token = AsyncMock(
        return_value={"usertoken": "new-token", "expiredtime": 9999999999}
    )
    manager = LifeSmartStateManager(
        hass=hass,
        config_entry=cloud_entry,
        client=client,
        ws_url="wss://example.invalid/ws",
        refresh_callback=AsyncMock(),
        push_callback=push_callback or AsyncMock(),
        concurrency_manager=ConcurrencyManager(),
        retry_interval=1,
        max_retries=3,
    )
    return manager, client


@pytest.mark.asyncio
async def test_state_manager_auth_success_rejection_and_disconnect_refresh(
    hass, cloud_entry
):
    cloud_entry.add_to_hass(hass)
    manager, client = make_manager(hass, cloud_entry)
    manager._ws = FakeWebSocket(
        SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data='{"code":0,"message":"success"}')
    )
    manager._last_disconnect_time = datetime.now() - timedelta(minutes=31)

    await manager._perform_auth()

    assert manager._ws.sent == [json.dumps({"auth": "ok"})]
    assert manager._last_disconnect_time is None
    assert manager._retry_count == 0
    manager.refresh_callback.assert_called_once()

    manager._ws = FakeWebSocket(
        SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data='{"code":1,"message":"no"}')
    )
    with pytest.raises(LifeSmartAuthError, match="no"):
        await manager._perform_auth()

    manager._ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=b""))
    with pytest.raises(ConnectionError, match="非预期"):
        await manager._perform_auth()

    client.generate_wss_auth.assert_called()


@pytest.mark.asyncio
async def test_state_manager_message_consumer_process_text_and_retry(monkeypatch, hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    push_callback = AsyncMock()
    manager, _client = make_manager(
        hass,
        cloud_entry,
        options={
            CONF_WS_NETWORK_MODE: "auto",
            CONF_WS_HEARTBEAT_INTERVAL: 17,
            CONF_WS_MAX_RECONNECT_ATTEMPTS: 4,
        },
        push_callback=push_callback,
    )

    await manager._process_text_message('{"type":"io","msg":{"val":1}}')
    await manager._process_text_message('{broken json')
    await manager._process_text_message('{"type":"notice"}')
    push_callback.assert_awaited_once_with({"type": "io", "msg": {"val": 1}})

    manager._ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{}"))
    manager._ws.queue_messages(
        SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data='{"type":"io","msg":{"v":2}}'),
        SimpleNamespace(type=aiohttp.WSMsgType.ERROR, data="closed"),
    )
    await manager._message_consumer()
    assert push_callback.await_count == 2

    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("custom_components.lifesmart.core.hub.asyncio.sleep", fake_sleep)
    monkeypatch.setattr(
        "custom_components.lifesmart.core.hub.calculate_reconnect_delay",
        lambda retry, base, quality: 0.25 + retry,
    )
    await manager._schedule_retry()
    assert manager._retry_count == 1
    assert sleeps == [1.25]
    assert manager._get_heartbeat_interval() == 17
    assert manager._get_max_reconnect_attempts() == 4


@pytest.mark.asyncio
async def test_state_manager_stop_closes_ws_cancels_tasks_and_updates_quality(
    monkeypatch, hass, cloud_entry, caplog
):
    cloud_entry.add_to_hass(hass)
    manager, _client = make_manager(hass, cloud_entry)
    ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{}"))
    manager._ws = ws

    await manager.stop()

    assert manager._should_stop is True
    assert manager._ws is None
    assert ws.close_calls == [1000]
    # aiohttp 的 ClientWebSocketResponse 没有 wait_for_close，替身也不提供
    assert "WebSocket关闭异常" not in caplog.text

    manager._retry_count = 9

    async def fake_detect(url):
        assert url == "wss://example.invalid/ws"
        return "poor"

    manager._network_detector.detect_network_quality = fake_detect
    await manager._update_network_quality()
    assert manager._current_network_quality == "poor"
    assert manager._retry_count == 4


@pytest.mark.asyncio
async def test_state_manager_create_websocket_uses_fake_session(monkeypatch, hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    manager, _client = make_manager(hass, cloud_entry)
    ws = object()
    calls = []

    class FakeSession:
        async def ws_connect(self, *args, **kwargs):
            calls.append((args, kwargs))
            return ws

    monkeypatch.setattr(
        "custom_components.lifesmart.core.hub.async_get_clientsession",
        lambda hass_arg: FakeSession(),
    )
    assert await manager._create_websocket() is ws
    assert calls[0][0] == ("wss://example.invalid/ws",)
    assert calls[0][1]["compress"] == 15
    assert calls[0][1]["receive_timeout"] == 30


@pytest.mark.asyncio
async def test_hub_async_setup_registers_background_tasks_and_stats(hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    created_devices = [
        {HUB_ID_KEY: "agt-000001", DEVICE_ID_KEY: "dev1"},
        {HUB_ID_KEY: "agt-000002", DEVICE_ID_KEY: "dev2"},
    ]
    registry_calls = []
    unsubs = []

    class FakeRegistry:
        def async_get_or_create(self, **kwargs):
            registry_calls.append(kwargs)
            return SimpleNamespace(id=f"gw-{len(registry_calls)}")

    class FakeStateManager:
        instances = []

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.expiry = None
            self.started = False
            FakeStateManager.instances.append(self)

        def set_token_expiry(self, expiry):
            self.expiry = expiry

        def start(self):
            self.started = True

        async def stop(self):
            self.stopped = True

    with (
        patch("custom_components.lifesmart.core.hub.dr.async_get", return_value=FakeRegistry()),
        patch("custom_components.lifesmart.core.hub.LifeSmartStateManager", FakeStateManager),
        patch(
            "custom_components.lifesmart.core.hub.async_track_time_interval",
            side_effect=lambda *args: unsubs.append(args) or (lambda: unsubs.append("unsub")),
        ),
        patch("custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient") as client_cls,
    ):
        client = client_cls.return_value
        client.async_refresh_token = AsyncMock(
            return_value={"usertoken": "fresh-token", "expiredtime": 1234567890}
        )
        client.async_get_all_devices = AsyncMock(return_value=created_devices)
        client.get_wss_url.return_value = "wss://example.invalid/ws"

        hub = LifeSmartHub(hass, cloud_entry)
        assert await hub.async_setup() is True

    assert hub.devices == created_devices
    assert len(registry_calls) == 2
    assert registry_calls[0]["manufacturer"] == "LifeSmart"
    assert FakeStateManager.instances[0].expiry == 1234567890
    assert FakeStateManager.instances[0].started is True
    assert hub.get_devices() is created_devices
    assert hub.get_client() is client
    assert hub.get_concurrency_stats()["active_operations"] == 0


@pytest.mark.asyncio
async def test_hub_state_manager_forwards_io_push_to_hub_data_update_handler(
    hass, cloud_entry
):
    """hub 建的 StateManager 收到 io 消息后交给 hub.data_update_handler，并派发设备更新。"""
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    hub.client = MagicMock()
    hub.client.get_wss_url.return_value = "wss://example.invalid/ws"
    io_msg = {
        DEVICE_TYPE_KEY: "SL_SW_IF3",
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: "device1",
        SUBDEVICE_INDEX_KEY: "P1",
        "type": 129,
        "val": 1,
    }
    received = []

    @callback
    def _on_device_update(data):
        received.append(data)

    unsub = async_dispatcher_connect(
        hass,
        push_signal(
            cloud_entry.entry_id,
            generate_unique_id("SL_SW_IF3", "hub1", "device1", "P1"),
        ),
        _on_device_update,
    )

    # conftest 的 autouse 夹具 auto_prevent_thread_creation 把
    # core.hub.LifeSmartStateManager 换成了替身；这里换回真实类，只把 start()
    # 换掉以免建立 WebSocket 连接。
    with (
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartStateManager",
            LifeSmartStateManager,
        ),
        patch.object(LifeSmartStateManager, "start") as start,
        patch(
            "custom_components.lifesmart.core.hub.async_track_time_interval",
            return_value=MagicMock(),
        ),
    ):
        await hub._async_setup_background_tasks(None)

    start.assert_called_once()
    manager = hub._state_manager
    assert isinstance(manager, LifeSmartStateManager)
    assert manager.push_callback == hub.data_update_handler

    await manager._process_text_message(json.dumps({"type": "io", "msg": io_msg}))
    await hass.async_block_till_done()
    unsub()

    assert received == [io_msg]


@pytest.mark.asyncio
async def test_hub_setup_and_periodic_refresh_error_boundaries(
    hass, cloud_entry, caplog
):
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)

    with patch.object(
        hub, "_async_create_client_and_get_devices", side_effect=RuntimeError("boom")
    ):
        with pytest.raises(RuntimeError, match="boom"):
            await hub.async_setup()

    with (
        patch("custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"),
        patch.object(
            hub,
            "_handle_oapi_authentication",
            side_effect=LifeSmartAuthError("bad auth"),
        ),
    ):
        with pytest.raises(ConfigEntryNotReady) as exc_info:
            await hub._setup_oapi_client(cloud_entry.data.copy())
    assert exc_info.value.translation_key == "cannot_connect"

    with patch(
        "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
    ) as client_cls:
        client_cls.return_value.async_refresh_token = AsyncMock(
            return_value={"usertoken": "old-token"}
        )
        client_cls.return_value.async_get_all_devices = AsyncMock(
            side_effect=LifeSmartAPIError("api down")
        )
        with pytest.raises(ConfigEntryNotReady) as exc_info:
            await hub._setup_oapi_client(cloud_entry.data.copy())
    assert exc_info.value.translation_key == "cannot_connect"

    dispatched = []
    hub.client = MagicMock()
    hub.client.async_get_all_devices = AsyncMock(return_value=[{"dev": 1}])
    with patch(
        "custom_components.lifesmart.core.hub.async_dispatcher_send",
        lambda *args: dispatched.append(args),
    ):
        await hub._async_periodic_refresh()
    assert hub.devices == [{"dev": 1}]
    assert dispatched == [(hass, refresh_signal(cloud_entry.entry_id))]

    hub.client.async_get_all_devices = AsyncMock(side_effect=LifeSmartAPIError("api"))
    await hub._async_periodic_refresh()
    hub.client.async_get_all_devices = AsyncMock(side_effect=RuntimeError("generic"))
    await hub._async_periodic_refresh()
    refresh_records = [
        record
        for record in caplog.records
        if record.getMessage() == "定时刷新时发生意外错误: generic"
    ]
    assert len(refresh_records) == 1
    assert refresh_records[0].exc_info is not None


@pytest.mark.asyncio
async def test_hub_unload_cleanup_and_local_callback_paths(hass, cloud_entry):
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    calls = []
    hub._refresh_task_unsub = lambda: calls.append("unsub")
    hub._state_manager = SimpleNamespace(stop=AsyncMock())
    hub.client = create_autospec(LifeSmartTCPClient, instance=True)

    async def never_finishes():
        await asyncio.Event().wait()

    hub._local_task = asyncio.create_task(never_finishes())
    with patch.object(hub._concurrency_manager, "shutdown", AsyncMock()) as shutdown:
        await hub.async_unload()

    assert calls == ["unsub"]
    hub._state_manager.stop.assert_awaited_once()
    hub.client.disconnect.assert_called_once()
    assert hub._local_task.cancelled()
    shutdown.assert_awaited_once()

    with patch.object(hub, "data_update_handler", AsyncMock()) as handler:
        await hub._local_update_callback({"msg": {"x": 1}})
    handler.assert_awaited_once_with({"msg": {"x": 1}})


@pytest.mark.asyncio
async def test_state_manager_start_token_handler_and_connection_error_branches(
    monkeypatch, hass, cloud_entry
):
    cloud_entry.add_to_hass(hass)
    manager, client = make_manager(hass, cloud_entry)
    monkeypatch.setattr(manager, "_create_websocket", _hang)

    created = []

    real_create_background_task = cloud_entry.async_create_background_task

    def fake_create_task(hass_arg, target, name, eager_start=True):
        task = real_create_background_task(hass_arg, target, name, eager_start)
        created.append(task)
        return task

    with patch.object(
        cloud_entry, "async_create_background_task", side_effect=fake_create_task
    ):
        manager.start()
    assert len(created) == 2
    assert manager._should_stop is False
    manager._should_stop = True
    for task in created:
        task.cancel()
    await asyncio.gather(*created, return_exceptions=True)

    manager, client = make_manager(hass, cloud_entry)
    manager._token_expiry_time = 1_000
    sleep_calls = []

    async def cancel_after_loop(delay):
        sleep_calls.append(delay)
        if len(sleep_calls) >= 2:
            raise asyncio.CancelledError

    with (
        patch("custom_components.lifesmart.core.hub.asyncio.sleep", cancel_after_loop),
        patch("custom_components.lifesmart.core.hub.time.time", lambda: 900),
    ):
        await manager._token_refresh_handler()
    client.async_refresh_token.assert_awaited_once()
    assert cloud_entry.data[CONF_LIFESMART_USERTOKEN] == "new-token"
    assert manager._token_expiry_time == 9999999999

    manager, client = make_manager(hass, cloud_entry)
    client.async_refresh_token = AsyncMock(side_effect=LifeSmartAuthError("expired"))
    manager._token_expiry_time = 1_000
    sleep_calls.clear()
    with (
        patch("custom_components.lifesmart.core.hub.asyncio.sleep", cancel_after_loop),
        patch("custom_components.lifesmart.core.hub.time.time", lambda: 900),
    ):
        await manager._token_refresh_handler()
    client.async_refresh_token.assert_awaited_once()

    manager, _client = make_manager(hass, cloud_entry)
    retry_calls = []

    async def fake_retry():
        retry_calls.append(manager._retry_count)
        manager._retry_count += 1
        # 重试不再受 max_retries 限制：超过 max_retries=3 后仍继续，直到外部停止
        if manager._retry_count >= 5:
            manager._should_stop = True

    manager._schedule_retry = AsyncMock(side_effect=fake_retry)

    manager._create_websocket = AsyncMock(side_effect=ConnectionError("net"))
    await manager._connection_handler()
    assert manager._create_websocket.await_count == 5
    assert retry_calls == [0, 1, 2, 3, 4]


@pytest.mark.asyncio
async def test_state_manager_misc_error_edges(monkeypatch, hass, cloud_entry, caplog):
    cloud_entry.add_to_hass(hass)
    failing_push = AsyncMock(side_effect=RuntimeError("push failed"))
    manager, _client = make_manager(hass, cloud_entry, push_callback=failing_push)
    manager._ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{}"))
    manager._ws.queue_messages(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data='{"type":"io"}'))
    with patch(
        "custom_components.lifesmart.core.hub.ConcurrencyManager.safe_message_processing",
        new=AsyncMock(side_effect=RuntimeError("consumer")),
    ):
        with pytest.raises(RuntimeError, match="consumer"):
            await manager._message_consumer()

    # io 消息转交时回调抛错：_process_text_message 记 error 日志、不向外抛出
    await manager._process_text_message('{"type":"io","msg":{"v":3}}')
    failing_push.assert_awaited_once_with({"type": "io", "msg": {"v": 3}})
    assert "处理 WebSocket 消息时发生错误: push failed" in caplog.text
    ws_records = [
        record
        for record in caplog.records
        if record.getMessage() == "处理 WebSocket 消息时发生错误: push failed"
    ]
    assert len(ws_records) == 1
    assert ws_records[0].exc_info is not None

    manager._retry_count = 99
    with patch(
        "custom_components.lifesmart.core.hub.asyncio.sleep", new_callable=AsyncMock
    ) as mock_sleep:
        await manager._schedule_retry()
    assert manager._retry_count == 100
    mock_sleep.assert_awaited_once()
    assert mock_sleep.await_args.args[0] > 0

    async def bad_quality(url):
        raise RuntimeError("quality")

    manager._network_detector.detect_network_quality = bad_quality
    await manager._update_network_quality()

    manager, _client = make_manager(hass, cloud_entry)
    manager._ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{}"))

    async def timeout_close(code=1000):
        raise asyncio.TimeoutError

    manager._ws.close = timeout_close
    await manager.stop()

    manager, _client = make_manager(hass, cloud_entry)
    manager._ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{}"))

    async def error_close(code=1000):
        raise RuntimeError("close")

    manager._ws.close = error_close
    await manager.stop()


def test_hub_filter_config_and_local_network_stats(hass, cloud_entry):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=cloud_entry.data,
        entry_id="filter-entry-batch4",
        options={CONF_EXCLUDE_ITEMS: " dev-a, dev-b ", CONF_EXCLUDE_AGTS: " hub-a "},
    )
    hub = LifeSmartHub(hass, entry)
    hub.client = object()
    hub.devices = [{"a": 1}, {"b": 2}]
    assert hub.get_exclude_config() == ({"dev-a", "dev-b"}, {"hub-a"})


# ---------------------------------------------------------------------------
# A2c-1：setup 异常映射、StateManager.stop、8888 卸载与后台任务绑定
# ---------------------------------------------------------------------------


async def _hang(*_args, **_kwargs):
    """挂在一个不会 set 的 Event 上，直到被取消。"""
    await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_setup_oapi_server_error_is_not_ready_without_reauth(hass, cloud_entry):
    """非密码模式 refresh 返回 10008：NotReady（cannot_connect），不发起 reauth。"""
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    err = LifeSmartAuthError("server busy", 10008)

    with (
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as client_cls,
        patch.object(cloud_entry, "async_start_reauth") as reauth,
    ):
        client_cls.return_value.async_refresh_token = AsyncMock(side_effect=err)
        with pytest.raises(ConfigEntryNotReady) as exc_info:
            await hub._setup_oapi_client(cloud_entry.data.copy())

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "cannot_connect"
    assert exc_info.value.translation_placeholders == {"error": str(err)}
    assert exc_info.value.__cause__ is err
    reauth.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [10005, 10006])
@pytest.mark.parametrize(
    "auth_method,failing_method",
    [("password", "login_async"), ("token", "async_refresh_token")],
    ids=["password", "token"],
)
async def test_setup_oapi_credential_error_raises_auth_failed(
    hass, cloud_entry, auth_method, failing_method, code
):
    """10005、10006 在密码与非密码模式下都映射为 ConfigEntryAuthFailed（auth_failed）。"""
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    err = LifeSmartAuthError("credential rejected", code)
    config_data = {**cloud_entry.data, CONF_LIFESMART_AUTH_METHOD: auth_method}

    with (
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as client_cls,
        patch.object(cloud_entry, "async_start_reauth") as reauth,
    ):
        setattr(client_cls.return_value, failing_method, AsyncMock(side_effect=err))
        with pytest.raises(ConfigEntryAuthFailed) as exc_info:
            await hub._setup_oapi_client(config_data)

    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "auth_failed"
    assert exc_info.value.__cause__ is err
    reauth.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [10004, 10011, None])
async def test_setup_oapi_non_credential_auth_error_is_not_ready_without_reauth(
    hass, cloud_entry, code
):
    """10004、10011 与无错误码的鉴权错误：NotReady（cannot_connect），不发起 reauth。"""
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    err = LifeSmartAuthError("token check failed", code)

    with (
        patch(
            "custom_components.lifesmart.core.hub.LifeSmartOpenAPIClient"
        ) as client_cls,
        patch.object(cloud_entry, "async_start_reauth") as reauth,
    ):
        client_cls.return_value.async_refresh_token = AsyncMock(side_effect=err)
        with pytest.raises(ConfigEntryNotReady) as exc_info:
            await hub._setup_oapi_client(cloud_entry.data.copy())

    assert exc_info.value.translation_key == "cannot_connect"
    assert exc_info.value.translation_placeholders == {"error": str(err)}
    reauth.assert_not_called()


@pytest.mark.asyncio
async def test_state_manager_stop_without_websocket_cancels_pending_tasks(
    hass, cloud_entry
):
    """_ws 为 None 且任务未结束时 stop() 正常返回，两个任务都被取消。"""
    cloud_entry.add_to_hass(hass)
    manager, _client = make_manager(hass, cloud_entry)
    manager._ws_task = asyncio.create_task(_hang())
    manager._token_task = asyncio.create_task(_hang())
    await asyncio.sleep(0)
    assert manager._ws is None

    await manager.stop()

    assert manager._ws_task.cancelled()
    assert manager._token_task.cancelled()


@pytest.mark.asyncio
async def test_state_manager_stop_during_initial_token_wait(hass, cloud_entry):
    """_ws 打开、令牌任务停在启动后的 sleep(60) 时 stop() 正常返回。"""
    cloud_entry.add_to_hass(hass)
    manager, _client = make_manager(hass, cloud_entry)
    ws = FakeWebSocket(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{}"))
    manager._ws = ws
    manager._ws_task = asyncio.create_task(_hang())
    manager._token_task = asyncio.create_task(manager._token_refresh_handler())
    await asyncio.sleep(0)

    await manager.stop()

    assert ws.close_calls == [1000]
    assert manager._ws is None
    assert manager._ws_task.cancelled()
    assert manager._token_task.cancelled()


@pytest.mark.asyncio
async def test_hub_unload_local_task_cancelled_in_reconnect_sleep(hass, local_entry):
    """真实 8888 客户端连接失败后停在 finally 的 sleep(5.0)：卸载不抛异常，任务结束。"""
    local_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, local_entry)
    client = LifeSmartTCPClient(
        "192.0.2.10", 8888, "admin", "pass", local_entry.entry_id
    )
    open_connection = AsyncMock(side_effect=OSError("connection refused"))

    with patch(
        "custom_components.lifesmart.core.client.local_tcp_client.asyncio.open_connection",
        open_connection,
    ):
        task = asyncio.create_task(client.async_connect(None))
        await asyncio.sleep(0)
        assert open_connection.await_count == 1
        assert not task.done()
        hub.client = client
        hub._local_task = task

        await hub.async_unload()

    assert task.done()
    assert client.disconnected is True


@pytest.mark.asyncio
async def test_setup_local_client_constructor_error_without_task(hass, local_entry):
    """LifeSmartTCPClient 构造即抛错：NotReady，_local_task 仍为 None 时清理不报错。"""
    hub = LifeSmartHub(hass, local_entry)
    error = RuntimeError("bad local config")

    with patch(
        "custom_components.lifesmart.core.hub.LifeSmartTCPClient", side_effect=error
    ):
        with pytest.raises(ConfigEntryNotReady) as exc_info:
            await hub._setup_local_client()

    assert exc_info.value.__cause__ is error
    assert hub._local_task is None


@pytest.mark.asyncio
async def test_background_tasks_are_entry_bound_with_names(
    monkeypatch, hass, cloud_entry, local_entry
):
    """8888 连接、WebSocket、令牌与重连刷新任务都经 entry 创建，名称带 entry_id。"""
    local_entry.add_to_hass(hass)
    cloud_entry.add_to_hass(hass)
    created = []

    def capture(entry):
        original = entry.async_create_background_task

        def create(hass_arg, target, name, eager_start=True):
            task = original(hass_arg, target, name, eager_start)
            created.append((name, task))
            return task

        return create

    hub = LifeSmartHub(hass, local_entry)
    manager = None
    try:
        with (
            patch(
                "custom_components.lifesmart.core.hub.LifeSmartTCPClient"
            ) as client_cls,
            patch.object(
                local_entry,
                "async_create_background_task",
                side_effect=capture(local_entry),
            ),
        ):
            client = create_autospec(LifeSmartTCPClient, instance=True)
            client.async_connect.side_effect = _hang
            client.async_get_all_devices.return_value = [{DEVICE_ID_KEY: "dev"}]
            client_cls.return_value = client
            await hub._setup_local_client()

        assert [name for name, _task in created] == [
            f"lifesmart_local_{local_entry.entry_id}"
        ]

        manager, _client = make_manager(hass, cloud_entry)
        monkeypatch.setattr(manager, "_create_websocket", _hang)
        with patch.object(
            cloud_entry,
            "async_create_background_task",
            side_effect=capture(cloud_entry),
        ):
            manager.start()
            manager._ws = FakeWebSocket(
                SimpleNamespace(
                    type=aiohttp.WSMsgType.TEXT, data='{"code":0,"message":"success"}'
                )
            )
            manager._last_disconnect_time = datetime.now() - timedelta(minutes=31)
            await manager._perform_auth()

        assert [name for name, _task in created[1:]] == [
            f"lifesmart_ws_{cloud_entry.entry_id}",
            f"lifesmart_token_{cloud_entry.entry_id}",
            f"lifesmart_reconnect_refresh_{cloud_entry.entry_id}",
        ]
        manager.refresh_callback.assert_called_once()
    finally:
        pending = [task for _name, task in created]
        pending.append(hub._local_task)
        if manager is not None:
            pending.extend((manager._ws_task, manager._token_task))
        pending = [task for task in pending if task is not None]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_hub_unload_reraises_local_task_failure(hass, local_entry):
    """8888 连接任务以非取消异常结束：卸载时原样重抛，disconnect 仍被调用。"""
    hub = LifeSmartHub(hass, local_entry)
    hub.client = create_autospec(LifeSmartTCPClient, instance=True)

    async def boom():
        raise RuntimeError("boom")

    task = asyncio.create_task(boom())
    await asyncio.wait([task])
    hub._local_task = task

    with pytest.raises(RuntimeError, match="boom"):
        await hub.async_unload()

    hub.client.disconnect.assert_called_once()


# ---------------------------------------------------------------------------
# A2c-2：推送入口外部边界、构造时解析排除 / AI 配置
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_push_entry_normalizes_external_fields(hass, cloud_entry):
    """msg 不是非空 dict 时不分发；agt/me/idx 缺失或为 None 取空串，devtype 取 "unknown"。"""
    cloud_entry.add_to_hass(hass)
    hub = LifeSmartHub(hass, cloud_entry)
    packets = {
        "agt_none": (
            {DEVICE_TYPE_KEY: "SL_SW_IF3", HUB_ID_KEY: None, DEVICE_ID_KEY: "dev-agt-none", SUBDEVICE_INDEX_KEY: "P1"},
            generate_unique_id("SL_SW_IF3", "", "dev-agt-none", "P1"),
        ),
        "me_none": (
            {DEVICE_TYPE_KEY: "SL_SW_IF3", HUB_ID_KEY: "hub1", DEVICE_ID_KEY: None, SUBDEVICE_INDEX_KEY: "P2"},
            generate_unique_id("SL_SW_IF3", "hub1", "", "P2"),
        ),
        "devtype_missing": (
            {HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev-no-type", SUBDEVICE_INDEX_KEY: "P1"},
            generate_unique_id("unknown", "hub1", "dev-no-type", "P1"),
        ),
        "devtype_none": (
            {DEVICE_TYPE_KEY: None, HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev-none-type", SUBDEVICE_INDEX_KEY: "P1"},
            generate_unique_id("unknown", "hub1", "dev-none-type", "P1"),
        ),
        "idx_none": (
            {DEVICE_TYPE_KEY: "SL_SW_IF3", HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev-idx-none", SUBDEVICE_INDEX_KEY: None},
            generate_unique_id("SL_SW_IF3", "hub1", "dev-idx-none", ""),
        ),
        "idx_int": (
            {DEVICE_TYPE_KEY: "SL_SW_IF3", HUB_ID_KEY: "hub1", DEVICE_ID_KEY: "dev-idx-int", SUBDEVICE_INDEX_KEY: 2},
            generate_unique_id("SL_SW_IF3", "hub1", "dev-idx-int", "2"),
        ),
    }
    received = {name: [] for name in packets}
    unsubs = []
    for name, (_msg, unique_id) in packets.items():

        @callback
        def _record(data, name=name):
            received[name].append(data)

        unsubs.append(
            async_dispatcher_connect(
                hass, push_signal(cloud_entry.entry_id, unique_id), _record
            )
        )

    try:
        with patch(
            "custom_components.lifesmart.core.hub.async_dispatcher_send"
        ) as mock_dispatcher:
            for raw in ({"reload": True}, {"msg": "text"}, {"msg": [1]}):
                await hub.data_update_handler(raw)
            mock_dispatcher.assert_not_called()
        await hass.async_block_till_done()
        assert received == {name: [] for name in packets}

        for msg, _unique_id in packets.values():
            await hub.data_update_handler({"msg": msg})
        await hass.async_block_till_done()
    finally:
        for unsub in unsubs:
            unsub()

    assert received["agt_none"] == [packets["agt_none"][0]]
    assert received["me_none"] == [packets["me_none"][0]]
    assert received["devtype_missing"] == [packets["devtype_missing"][0]]
    assert received["devtype_none"] == [packets["devtype_none"][0]]
    assert received["idx_none"] == [packets["idx_none"][0]]
    assert received["idx_int"] == [packets["idx_int"][0]]


@pytest.mark.asyncio
async def test_exclude_config_is_parsed_once_at_construction(hass, cloud_entry):
    """构造后再改 options 不影响过滤结果（options 变化经 update listener 重载生效）。"""
    cloud_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        cloud_entry,
        options={CONF_EXCLUDE_ITEMS: "blocked-device", CONF_EXCLUDE_AGTS: "blocked-hub"},
    )
    hub = LifeSmartHub(hass, cloud_entry)
    hass.config_entries.async_update_entry(
        cloud_entry,
        options={CONF_EXCLUDE_ITEMS: "other-device", CONF_EXCLUDE_AGTS: "other-hub"},
    )
    blocked = {
        DEVICE_TYPE_KEY: "SL_SW_IF3",
        HUB_ID_KEY: "hub1",
        DEVICE_ID_KEY: "blocked-device",
        SUBDEVICE_INDEX_KEY: "P1",
    }
    other = {**blocked, DEVICE_ID_KEY: "other-device"}
    received = []

    @callback
    def _record(data):
        received.append(data)

    unsubs = [
        async_dispatcher_connect(
            hass,
            push_signal(
                cloud_entry.entry_id,
                generate_unique_id("SL_SW_IF3", "hub1", msg[DEVICE_ID_KEY], "P1"),
            ),
            _record,
        )
        for msg in (blocked, other)
    ]
    try:
        await hub.data_update_handler({"msg": blocked})
        await hub.data_update_handler({"msg": other})
        await hass.async_block_till_done()
    finally:
        for unsub in unsubs:
            unsub()

    assert hub.get_exclude_config() == ({"blocked-device"}, {"blocked-hub"})
    assert received == [other]
