from datetime import datetime, timezone

from src.ohlcv_store import clean_ohlcv_rows, is_market_closed_bar


def test_market_break_filter_uses_dst_aware_calendar():
    ts = datetime(2026, 12, 9, 22, 30, tzinfo=timezone.utc)
    assert is_market_closed_bar(ts) is True


def test_cleaner_drops_closed_bars_regardless_of_price_range():
    rows = [
        {"datetime":"2026-12-09T22:30:00Z","open":3800,"high":3810,"low":3790,"close":3805,"volume":1200},
        {"datetime":"2026-12-09T22:55:00Z","open":3800,"high":3810,"low":3790,"close":3805,"volume":2},
        {"datetime":"2026-12-09T23:10:00Z","open":3800,"high":3810,"low":3790,"close":3805,"volume":2},
    ]
    cleaned = clean_ohlcv_rows(rows, timeframe="m5")
    assert len(cleaned) == 1
    assert cleaned[0]["ts_utc"] == "2026-12-09T23:10:00+00:00"


def test_gc_storage_uses_cme_calendar():
    rows = [
        {"datetime":"2026-12-09T22:30:00Z","open":3800,"high":3810,"low":3790,"close":3805},
        {"datetime":"2026-12-09T23:10:00Z","open":3800,"high":3810,"low":3790,"close":3805},
    ]
    cleaned = clean_ohlcv_rows(rows, timeframe="m5", market_profile="CME_GC")
    assert len(cleaned) == 1
    assert cleaned[0]["ts_utc"] == "2026-12-09T23:10:00+00:00"
