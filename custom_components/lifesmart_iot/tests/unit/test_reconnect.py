"""Unit tests for pure-Python exponential backoff reconnect delay."""

from __future__ import annotations

import pytest

from custom_components.lifesmart_iot.core.const import WS_RECONNECT_CONFIG
from custom_components.lifesmart_iot.core.reconnect import (
    BACKOFF_MULTIPLIER,
    JITTER_FACTOR,
    MAX_BACKOFF_SECONDS,
    MIN_DELAY_SECONDS,
    calculate_reconnect_delay,
)


def test_reconnect_constants_match_ws_config():
    assert BACKOFF_MULTIPLIER == WS_RECONNECT_CONFIG["backoff_multiplier"]
    assert MAX_BACKOFF_SECONDS == WS_RECONNECT_CONFIG["max_backoff_seconds"]
    assert JITTER_FACTOR == WS_RECONNECT_CONFIG["jitter_factor"]


def test_backoff_growth_and_cap_without_jitter():
    assert calculate_reconnect_delay(1, 2, add_jitter=False) == 2.0
    assert (
        calculate_reconnect_delay(2, 2, add_jitter=False)
        == 2 * BACKOFF_MULTIPLIER
    )
    assert (
        calculate_reconnect_delay(3, 2, add_jitter=False)
        == 2 * (BACKOFF_MULTIPLIER**2)
    )
    assert (
        calculate_reconnect_delay(20, 100, add_jitter=False)
        == float(MAX_BACKOFF_SECONDS)
    )
    assert (
        calculate_reconnect_delay(1, 500, add_jitter=False)
        == float(MAX_BACKOFF_SECONDS)
    )


@pytest.mark.parametrize("attempt", [5000, 100000, 10**9])
def test_huge_attempt_is_capped_without_overflow(attempt):
    delay = calculate_reconnect_delay(attempt, 2, add_jitter=False)
    assert delay == float(MAX_BACKOFF_SECONDS)


def test_minimum_floor_of_one_second(monkeypatch):
    assert calculate_reconnect_delay(1, 0, add_jitter=False) == MIN_DELAY_SECONDS
    assert calculate_reconnect_delay(1, -5, add_jitter=False) == MIN_DELAY_SECONDS
    assert calculate_reconnect_delay(0, 0.5, add_jitter=False) == MIN_DELAY_SECONDS

    monkeypatch.setattr(
        "custom_components.lifesmart_iot.core.reconnect.random.uniform",
        lambda low, high: low,
    )
    assert calculate_reconnect_delay(1, 1.0, add_jitter=True) == MIN_DELAY_SECONDS


def test_jitter_bounds(monkeypatch):
    monkeypatch.setattr(
        "custom_components.lifesmart_iot.core.reconnect.random.uniform",
        lambda low, high: high,
    )
    upper = calculate_reconnect_delay(1, 10, add_jitter=True)
    assert upper == 10.0 + (10.0 * JITTER_FACTOR)

    monkeypatch.setattr(
        "custom_components.lifesmart_iot.core.reconnect.random.uniform",
        lambda low, high: low,
    )
    lower = calculate_reconnect_delay(1, 10, add_jitter=True)
    assert lower == 10.0 - (10.0 * JITTER_FACTOR)


def test_real_jitter_stays_within_expected_range():
    base = 10.0
    low = base * (1.0 - JITTER_FACTOR)
    high = base * (1.0 + JITTER_FACTOR)
    for _ in range(50):
        delay = calculate_reconnect_delay(1, base, add_jitter=True)
        assert low <= delay <= high
