from datetime import datetime, timezone
from src.ohlcv_store import clean_ohlcv_rows, is_market_closed_bar


def test_market_break_filter_uses_ict_clock():
    # 04:30 ICT = 21:30 UTC previous day, daily maintenance break.
    ts = datetime(2026, 12, 9, 21, 30, tzinfo=timezone.utc)
    assert is_market_closed_bar(ts) is True


def test_ohlcv_cleaner_drops_bad_and_closed_bars():
    rows = [
        {
            "datetime": "2026-12-09T21:30:00+00:00",
            "open": 3800,
            "high": 3800,
            "low": 3800,
            "close": 3800,
        },
        {
            "datetime": "2026-12-09T14:15:00+00:00",
            "open": 3800,
            "high": 3810,
            "low": 3790,
            "close": 3805,
            "volume": 2,
        },
        {
            "datetime": "2026-12-09T14:30:00+00:00",
            "open": -1,
            "high": 3810,
            "low": 3790,
            "close": 3805,
        },
    ]
    cleaned = clean_ohlcv_rows(rows, timeframe="m5")
    assert len(cleaned) == 1
    assert cleaned[0]["close"] == 3805.0
