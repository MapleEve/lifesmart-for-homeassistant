"""Real behavior tests for LifeSmart concurrency manager."""

from __future__ import annotations

import asyncio

import pytest

from custom_components.lifesmart.core.concurrency_manager import ConcurrencyManager


@pytest.mark.asyncio
async def test_safe_wrappers_return_values_track_stats_and_clear_active_operations():
    manager = ConcurrencyManager()

    async def refresh(value, *, suffix):
        assert manager._held_locks[asyncio.current_task()] == "token_refresh"
        return f"{value}-{suffix}"

    def update(value):
        return value + 1

    async def update_async(value):
        assert manager._held_locks[asyncio.current_task()] == "config_update"
        return value * 2

    async def device_update(value):
        return value + 10

    async def message_process(value):
        return value.upper()

    async def sync_func():
        assert manager._held_locks[asyncio.current_task()] == "device_sync"
        return "synced"

    async def recovery_func():
        assert manager._held_locks[asyncio.current_task()] == "recovery"
        return "recovered"

    async def conn_func():
        assert manager._held_locks[asyncio.current_task()] == "connection"
        return "connected"

    assert await manager.safe_token_refresh(refresh, "token", suffix="ok") == "token-ok"
    assert await manager.safe_config_update(update, 1) == 2
    assert await manager.safe_config_update(update_async, 3) == 6
    assert await manager.safe_device_update(device_update, 5) == 15
    assert await manager.safe_message_processing(message_process, "abc") == "ABC"
    assert await manager.safe_device_sync(sync_func) == "synced"
    assert await manager.safe_recovery_operation(recovery_func) == "recovered"
    assert await manager.safe_connection_operation(conn_func) == "connected"

    stats = manager.get_concurrency_stats()
    assert stats["active_operations"] == 0
    assert stats["operations"] == []
    assert stats["held_locks"] == {}
    assert stats["lock_stats"]["token_refresh"]["acquired"] == 1
    assert stats["queue_size"] == 0


@pytest.mark.asyncio
async def test_safe_wrappers_raise_and_cleanup_active_state():
    manager = ConcurrencyManager()

    async def broken():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_token_refresh(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_device_update(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_message_processing(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_device_sync(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_recovery_operation(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_connection_operation(broken)

    assert manager.get_concurrency_stats()["active_operations"] == 0
    assert manager._held_locks == {}


@pytest.mark.asyncio
async def test_message_queue_get_timeout_and_shutdown_cleanup(monkeypatch):
    manager = ConcurrencyManager()

    await manager.add_message_to_queue("payload")
    assert manager.get_concurrency_stats()["queue_size"] == 1
    assert await manager.get_message_from_queue() == "payload"

    monkeypatch.setattr("custom_components.lifesmart.core.concurrency_manager.CONCURRENCY_QUEUE_TIMEOUT", 0.001)
    assert await manager.get_message_from_queue() is None

    await manager.add_message_to_queue("leftover-1")
    await manager.add_message_to_queue("leftover-2")
    manager._active_operations.add("stuck")

    sleep_calls = []

    async def fake_sleep(delay):
        sleep_calls.append(delay)
        manager._active_operations.clear()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    await manager.shutdown()

    assert sleep_calls == [1]
    assert manager._message_queue.empty()
    assert manager._held_locks == {}


@pytest.mark.asyncio
async def test_device_locks_serialize_operations_and_cleanup(monkeypatch):
    manager = ConcurrencyManager()
    events = []

    # Avoid recursively calling the monkeypatched sleep inside the replacement.
    original_sleep = asyncio.sleep

    async def fake_rate_limit(delay):
        events.append(("sleep", delay))
        await original_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fake_rate_limit)

    async def async_operation(value):
        events.append(("async", value))
        return value * 2

    def sync_operation(value):
        events.append(("sync", value))
        return value + 1

    first_lock = manager.get_device_lock("agt/me")
    assert manager.get_device_lock("agt/me") is first_lock

    assert await manager.execute_device_operation("agt/me", async_operation, 3) == 6
    assert await manager.execute_device_operation("agt/me", sync_operation, 4) == 5
    assert events == [("sleep", 0.01), ("async", 3), ("sleep", 0.01), ("sync", 4)]

    with pytest.raises(RuntimeError, match="device failure"):
        await manager.execute_device_operation(
            "agt/me",
            lambda: (_ for _ in ()).throw(RuntimeError("device failure")),
        )

    manager.get_device_lock("other")
    assert set(manager._device_locks) == {"agt/me", "other"}
    manager.cleanup_device_locks({"agt/me", "missing"})
    assert set(manager._device_locks) == {"other"}
    manager.cleanup_device_locks()
    assert manager._device_locks == {}
