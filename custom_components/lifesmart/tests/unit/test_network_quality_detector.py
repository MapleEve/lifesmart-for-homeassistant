"""Real behavior tests for network quality adaptation without real network."""

from __future__ import annotations

import pytest

from custom_components.lifesmart.core.const import (
    WS_HEARTBEAT_CONFIG,
    WS_RECONNECT_CONFIG,
    WS_TIMEOUT_FAST_NETWORK,
    WS_TIMEOUT_NORMAL_NETWORK,
    WS_TIMEOUT_SLOW_NETWORK,
)
from custom_components.lifesmart.core.network_quality_detector import (
    NetworkQualityDetector,
    calculate_reconnect_delay,
)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("fast", "fast"),
        (" FAST ", "fast"),
        ("normal", "normal"),
        ("slow", "slow"),
    ],
)
def test_config_mode_maps_to_quality_without_network(mode, expected):
    detector = NetworkQualityDetector(config_network_mode=mode)

    assert detector._map_config_mode_to_quality(mode) == expected


def test_auto_config_mode_is_detection_path_not_quality_fallback():
    detector = NetworkQualityDetector(config_network_mode="auto")

    assert detector.config_network_mode == "auto"
    with pytest.raises(ValueError, match="detection mode"):
        detector._map_config_mode_to_quality("auto")


@pytest.mark.parametrize("mode", ["unexpected", "unknown", "invalid", "", "   "])
def test_invalid_config_mode_is_rejected_instead_of_falling_back_to_normal(mode):
    with pytest.raises(ValueError, match="Invalid network mode"):
        NetworkQualityDetector(config_network_mode=mode)


@pytest.mark.asyncio
async def test_manual_network_mode_short_circuits_latency_probe(monkeypatch):
    detector = NetworkQualityDetector(config_network_mode="slow")

    async def fail_if_called(_ws_url):  # pragma: no cover - assertion helper
        raise AssertionError("manual mode must not perform network latency checks")

    monkeypatch.setattr(detector, "_measure_latency", fail_if_called)

    assert await detector.detect_network_quality("wss://example.invalid/ws") == "slow"
    assert detector.stats["total_checks"] == 0


@pytest.mark.asyncio
async def test_auto_detection_updates_history_stats_and_cache(monkeypatch):
    detector = NetworkQualityDetector()
    calls = []

    async def fake_latency(ws_url):
        calls.append(ws_url)
        return 42.0

    monkeypatch.setattr(detector, "_measure_latency", fake_latency)
    monkeypatch.setattr(
        "custom_components.lifesmart.core.network_quality_detector.time.time",
        lambda: 1000.0,
    )

    assert await detector.detect_network_quality("wss://api.example/ws") == "fast"
    assert detector.avg_latency == 42.0
    assert detector.connection_success_rate == 1.0
    assert detector.stats["total_checks"] == 1
    assert detector.stats["successful_checks"] == 1
    assert detector.stats["quality_changes"] == 1
    assert detector.stats["last_quality_change"] is not None

    # Same timestamp is inside the quality check interval and must return cached state.
    assert await detector.detect_network_quality("wss://api.example/ws") == "fast"
    assert calls == ["wss://api.example/ws"]


@pytest.mark.asyncio
async def test_auto_detection_failure_returns_slow_without_mutating_success_stats(monkeypatch):
    detector = NetworkQualityDetector()

    async def broken_latency(_ws_url):
        raise RuntimeError("synthetic probe failure")

    monkeypatch.setattr(detector, "_measure_latency", broken_latency)
    monkeypatch.setattr(
        "custom_components.lifesmart.core.network_quality_detector.time.time",
        lambda: 2000.0,
    )

    assert await detector.detect_network_quality("wss://api.example/ws") == "slow"
    assert detector.stats["total_checks"] == 0
    assert detector.quality_level == "normal"


def test_history_window_and_quality_thresholds_are_real_state_transitions():
    detector = NetworkQualityDetector()

    for latency in range(1, 12):
        detector._update_history(float(latency), True)

    assert detector._latency_history == [2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0]
    assert detector._connection_history == [True] * 10
    assert detector._calculate_quality_level() == "fast"

    detector.avg_latency = 50.0
    detector.connection_success_rate = 0.9
    assert detector._calculate_quality_level() == "normal"

    detector.avg_latency = 250.0
    detector.connection_success_rate = 1.0
    assert detector._calculate_quality_level() == "normal"

    detector.avg_latency = 700.0
    detector.connection_success_rate = 1.0
    assert detector._calculate_quality_level() == "slow"

    detector.avg_latency = 20.0
    detector.connection_success_rate = 0.6
    assert detector._calculate_quality_level() == "slow"


def test_timeout_heartbeat_reconnect_and_stats_configs_are_copied():
    detector = NetworkQualityDetector()
    detector.quality_level = "fast"
    detector._update_history(12.34, True)
    detector.connection_success_rate = 0.98765
    detector.stats["avg_latency_ms"] = detector.avg_latency

    fast_timeout = detector.get_timeout_config()
    assert fast_timeout == WS_TIMEOUT_FAST_NETWORK
    assert fast_timeout is not WS_TIMEOUT_FAST_NETWORK

    fast_timeout["connect_timeout"] = -1
    assert detector.get_timeout_config("fast") == WS_TIMEOUT_FAST_NETWORK
    assert detector.get_timeout_config("normal") == WS_TIMEOUT_NORMAL_NETWORK
    assert detector.get_timeout_config("slow") == WS_TIMEOUT_SLOW_NETWORK
    with pytest.raises(ValueError, match="Invalid network quality"):
        detector.get_timeout_config("unknown")
    with pytest.raises(ValueError, match="Invalid network quality"):
        detector.get_timeout_config("auto")

    assert detector.get_heartbeat_interval("fast") == WS_HEARTBEAT_CONFIG["fast_network"]
    assert detector.get_heartbeat_interval("normal") == WS_HEARTBEAT_CONFIG["normal_network"]
    assert detector.get_heartbeat_interval("slow") == WS_HEARTBEAT_CONFIG["slow_network"]
    with pytest.raises(ValueError, match="Invalid network quality"):
        detector.get_heartbeat_interval("unknown")

    assert detector.get_max_reconnect_attempts("fast") == WS_RECONNECT_CONFIG["max_attempts_fast"]
    assert detector.get_max_reconnect_attempts("normal") == WS_RECONNECT_CONFIG["max_attempts_normal"]
    assert detector.get_max_reconnect_attempts("slow") == WS_RECONNECT_CONFIG["max_attempts_slow"]
    with pytest.raises(ValueError, match="Invalid network quality"):
        detector.get_max_reconnect_attempts("unknown")

    stats = detector.get_stats()
    assert stats["current_quality"] == "fast"
    assert stats["avg_latency_ms"] == 12.34
    assert stats["success_rate"] == 0.988
    assert stats["config_mode"] == "auto"


def test_reconnect_delay_uses_quality_bounds_and_optional_jitter(monkeypatch):
    multiplier = WS_RECONNECT_CONFIG["backoff_multiplier"]
    capped = WS_RECONNECT_CONFIG["max_backoff_seconds"]

    assert calculate_reconnect_delay(1, 2, "normal", add_jitter=False) == 2
    assert calculate_reconnect_delay(2, 2, "fast", add_jitter=False) == 2 * multiplier * 0.7
    assert calculate_reconnect_delay(2, 2, "slow", add_jitter=False) == 2 * multiplier * 1.3
    assert calculate_reconnect_delay(20, 100, "normal", add_jitter=False) == capped

    monkeypatch.setattr(
        "custom_components.lifesmart.core.network_quality_detector.random.uniform",
        lambda low, high: high,
    )
    jittered = calculate_reconnect_delay(1, 10, "normal", add_jitter=True)
    assert jittered == 10 + (10 * WS_RECONNECT_CONFIG["jitter_factor"])

    assert calculate_reconnect_delay(1, 0, "fast", add_jitter=False) == 1.0

    with pytest.raises(ValueError, match="Invalid network quality"):
        calculate_reconnect_delay(1, 2, "unknown", add_jitter=False)
    with pytest.raises(ValueError, match="Invalid network quality"):
        calculate_reconnect_delay(1, 2, "auto", add_jitter=False)


@pytest.mark.parametrize("attempt", [5000, 100000])
@pytest.mark.parametrize(
    ("quality", "factor"), [("fast", 0.7), ("normal", 1.0), ("slow", 1.3)]
)
def test_reconnect_delay_huge_attempt_is_capped_without_overflow(
    attempt, quality, factor
):
    capped = WS_RECONNECT_CONFIG["max_backoff_seconds"]

    delay = calculate_reconnect_delay(attempt, 2, quality, add_jitter=False)

    assert delay == max(1.0, capped * factor)
