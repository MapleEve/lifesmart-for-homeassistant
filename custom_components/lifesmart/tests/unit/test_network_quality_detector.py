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
def test_config_mode_is_normalized(mode, expected):
    detector = NetworkQualityDetector(config_network_mode=mode)

    assert detector.config_network_mode == expected


def test_auto_config_mode_is_not_a_quality_level():
    detector = NetworkQualityDetector(config_network_mode="auto")

    assert detector.config_network_mode == "auto"
    assert detector.quality_level == "normal"
    with pytest.raises(ValueError, match="Invalid network quality"):
        detector.get_timeout_config("auto")


@pytest.mark.parametrize("mode", ["unexpected", "unknown", "invalid", "", "   "])
def test_invalid_config_mode_is_rejected_instead_of_falling_back_to_normal(mode):
    with pytest.raises(ValueError, match="Invalid network mode"):
        NetworkQualityDetector(config_network_mode=mode)


def test_timeout_heartbeat_reconnect_configs_are_copied():
    detector = NetworkQualityDetector()
    detector.quality_level = "fast"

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
