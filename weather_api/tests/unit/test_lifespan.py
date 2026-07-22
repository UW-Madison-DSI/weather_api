"""Unit tests for the hourly-refresh window math (lifespan.compute_refresh_window)."""

from datetime import UTC, datetime

from weather_api.lifespan import compute_refresh_window


def test_window_mid_hour():
    now = datetime(2026, 7, 22, 14, 37, tzinfo=UTC)
    wake_at, lookback_start, target = compute_refresh_window(now, fetch_delay_minutes=10, lookback_hours=3)
    assert wake_at == datetime(2026, 7, 22, 15, 10, tzinfo=UTC)  # 10 min past next hour
    assert target == datetime(2026, 7, 22, 14, 0, tzinfo=UTC)  # just-completed hour
    assert lookback_start == datetime(2026, 7, 22, 12, 0, tzinfo=UTC)  # 3h window ending at target


def test_lookback_one_hour_is_single_point():
    now = datetime(2026, 7, 22, 14, 37, tzinfo=UTC)
    _, lookback_start, target = compute_refresh_window(now, fetch_delay_minutes=10, lookback_hours=1)
    assert lookback_start == target


def test_on_the_hour():
    now = datetime(2026, 7, 22, 14, 0, 0, tzinfo=UTC)
    wake_at, _, target = compute_refresh_window(now, fetch_delay_minutes=10, lookback_hours=3)
    assert wake_at == datetime(2026, 7, 22, 15, 10, tzinfo=UTC)
    assert target == datetime(2026, 7, 22, 14, 0, tzinfo=UTC)


def test_zero_delay():
    now = datetime(2026, 7, 22, 14, 37, tzinfo=UTC)
    wake_at, _, _ = compute_refresh_window(now, fetch_delay_minutes=0, lookback_hours=3)
    assert wake_at == datetime(2026, 7, 22, 15, 0, tzinfo=UTC)
