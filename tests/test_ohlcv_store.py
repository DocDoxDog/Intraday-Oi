from datetime import datetime, timezone

from src.ohlcv_store import (
    clean_ohlcv_rows,
    is_market_closed_bar,
    upsert_market_ohlcv,
)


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


def test_cleaner_marks_in_progress_bar_as_not_closed_until_interval_ends():
    rows = [{
        "datetime": "2026-12-09T23:10:00Z",
        "open": 3800,
        "high": 3810,
        "low": 3790,
        "close": 3805,
    }]

    in_progress = clean_ohlcv_rows(
        rows,
        timeframe="m5",
        now=datetime(2026, 12, 9, 23, 12, tzinfo=timezone.utc),
    )
    completed = clean_ohlcv_rows(
        rows,
        timeframe="m5",
        now=datetime(2026, 12, 9, 23, 16, tzinfo=timezone.utc),
    )

    assert len(in_progress) == len(completed) == 1
    assert in_progress[0]["is_closed"] is False
    assert completed[0]["is_closed"] is True


def test_explicit_provider_open_flag_overrides_elapsed_bar_time():
    rows = [{
        "datetime": "2026-12-09T23:10:00Z",
        "open": 3800,
        "high": 3810,
        "low": 3790,
        "close": 3805,
        "is_closed": False,
    }]
    cleaned = clean_ohlcv_rows(
        rows,
        timeframe="m5",
        now=datetime(2026, 12, 9, 23, 30, tzinfo=timezone.utc),
    )
    assert len(cleaned) == 1
    assert cleaned[0]["is_closed"] is False


def test_canonical_writer_deduplicates_overlapping_twelve_data_bars():
    class Query:
        def __init__(self):
            self.payload = None
            self.conflict = None

        def upsert(self, payload, on_conflict):
            self.payload = payload
            self.conflict = on_conflict
            return self

        def execute(self):
            return type("Response", (), {"data": self.payload})()

    class Client:
        def __init__(self):
            self.queries = []

        def table(self, name):
            assert name == "market_ohlcv"
            query = Query()
            self.queries.append(query)
            return query

    client = Client()
    context = {
        "symbol": "XAU/USD",
        "ohlcv": {
            "m5": [
                {
                    "datetime": "2026-12-09T23:10:00Z",
                    "open": 3800,
                    "high": 3810,
                    "low": 3790,
                    "close": 3805,
                },
                {
                    "datetime": "2026-12-09T23:10:00+00:00",
                    "open": 3800,
                    "high": 3812,
                    "low": 3790,
                    "close": 3806,
                },
            ]
        },
    }

    written = upsert_market_ohlcv(
        client,
        context,
        now=datetime(2026, 12, 9, 23, 12, tzinfo=timezone.utc),
    )

    assert written == 1
    assert len(client.queries) == 1
    query = client.queries[0]
    assert query.conflict == "symbol,timeframe,ts_utc"
    assert len(query.payload) == 1
    assert query.payload[0]["symbol"] == "XAUUSD"
    assert query.payload[0]["close"] == 3806.0
    assert query.payload[0]["is_closed"] is False
