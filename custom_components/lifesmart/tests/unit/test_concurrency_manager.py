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

    async def message_process(value):
        return value.upper()

    async def conn_func():
        assert manager._held_locks[asyncio.current_task()] == "connection"
        return "connected"

    assert await manager.safe_token_refresh(refresh, "token", suffix="ok") == "token-ok"
    assert await manager.safe_config_update(update, 1) == 2
    assert await manager.safe_config_update(update_async, 3) == 6
    assert await manager.safe_message_processing(message_process, "abc") == "ABC"
    assert await manager.safe_connection_operation(conn_func) == "connected"

    stats = manager.get_concurrency_stats()
    assert stats["active_operations"] == 0
    assert stats["operations"] == []
    assert stats["held_locks"] == {}
    assert stats["lock_stats"]["token_refresh"]["acquired"] == 1
    assert "queue_size" not in stats


@pytest.mark.asyncio
async def test_safe_wrappers_raise_and_cleanup_active_state():
    manager = ConcurrencyManager()

    async def broken():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_token_refresh(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_message_processing(broken)

    with pytest.raises(ValueError, match="boom"):
        await manager.safe_connection_operation(broken)

    assert manager.get_concurrency_stats()["active_operations"] == 0
    assert manager._held_locks == {}


@pytest.mark.asyncio
async def test_shutdown_waits_for_active_operations(monkeypatch):
    manager = ConcurrencyManager()
    manager._active_operations.add("stuck")

    sleep_calls = []

    async def fake_sleep(delay):
        sleep_calls.append(delay)
        manager._active_operations.clear()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    await manager.shutdown()

    assert sleep_calls == [1]
    assert manager._held_locks == {}
