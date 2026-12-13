from datetime import datetime

from src.market_calendar import (
    cme_gc_status, exness_xauusd_status, is_bar_open,
    is_market_open, market_status,
)

def utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def test_winter_daily_break_and_close_only_are_not_open():
    assert market_status(utc("2026-12-09T22:30:00Z")) == "CLOSED"
    assert market_status(utc("2026-12-09T23:00:45Z")) == "CLOSE_ONLY"
    assert market_status(utc("2026-12-09T23:10:00Z")) == "OPEN"

def test_summer_dst_uses_exchange_local_timezones():
    assert market_status(utc("2026-07-08T21:30:00Z")) == "CLOSED"
    assert market_status(utc("2026-07-08T22:10:00Z")) == "OPEN"

def test_weekly_close_and_reopen():
    assert not is_market_open(utc("2026-12-12T10:00:00Z"))
    assert market_status(utc("2026-12-13T23:03:00Z")) == "CLOSE_ONLY"
    assert is_market_open(utc("2026-12-13T23:10:00Z"))

def test_profile_calendars_are_explicit():
    assert cme_gc_status(utc("2026-12-09T22:30:00Z")) == "CLOSED"
    assert exness_xauusd_status(utc("2026-12-09T22:30:00Z")) == "CLOSED"
    assert market_status(utc("2026-12-09T21:30:00Z"), "CME_GC") == "OPEN"

def test_bar_crossing_close_is_removed():
    assert not is_bar_open(utc("2026-12-09T21:45:00Z"), "m15")
    assert is_bar_open(utc("2026-12-09T21:30:00Z"), "m15")

def test_invalid_timestamps_fail_closed():
    assert not is_market_open("not-a-timestamp")
    assert not is_bar_open(None, "m15")
