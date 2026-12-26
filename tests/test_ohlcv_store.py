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


class _Query:
    def __init__(self, client):
        self.client = client
    def select(self, value):
        self.client.select_value = value
        return self
    def eq(self, key, value):
        self.client.filters[key] = value
        return self
    def order(self, key, desc=False):
        self.client.ordering = (key, desc)
        return self
    def limit(self, value):
        return self
    def gte(self, key, value):
        return self
    def lte(self, key, value):
        return self
    def upsert(self, rows, on_conflict=None):
        self.client.rows = rows
        self.client.on_conflict = on_conflict
        return self
    def execute(self):
        return type("Result", (), {"data": self.client.response})()

class _Client:
    def __init__(self, response=None):
        self.response = response or []
        self.filters = {}
        self.rows = []
        self.tables = []
        self.select_value = None
        self.ordering = None
    def table(self, name):
        self.tables.append(name)
        return _Query(self)

def test_ohlcv_warehouse_uses_canonical_market_bars():
    from src.ohlcv_store import load_market_ohlcv
    client = _Client(response=[{
        "instrument": "XAU/USD", "timeframe": "m5",
        "bar_time": "2026-12-27T23:10:00+00:00",
        "open": 3800, "high": 3810, "low": 3790, "close": 3805,
        "volume": 10, "is_final": True,
        "provenance": {"basis_reference": 1.5},
    }])
    rows = load_market_ohlcv(client, symbol="XAU/USD", timeframe="m5")
    assert client.tables == ["market_bars"]
    assert client.filters == {
        "source": "twelve_data", "instrument": "XAU/USD", "timeframe": "m5"
    }
    assert rows[0]["ts_utc"] == "2026-12-27T23:10:00+00:00"
    assert rows[0]["basis"] == 1.5
    assert rows[0]["is_closed"] is True
