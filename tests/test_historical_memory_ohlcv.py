from __future__ import annotations

from datetime import datetime, timezone

from src import historical_memory


def test_historical_memory_reads_canonical_ohlcv_and_derives_calendar_buckets(monkeypatch):
    rows_by_tf = {
        "h1": [
            {
                "ts_utc": "2026-12-22T03:00:00+00:00",
                "open": 100, "high": 105, "low": 98, "close": 103,
                "volume": 10, "is_closed": True,
            },
            {
                "ts_utc": "2026-12-26T18:00:00+00:00",
                "open": 103, "high": 107, "low": 102, "close": 106,
                "volume": 20, "is_closed": True,
            },
            {
                "ts_utc": "2026-12-27T02:00:00+00:00",
                "open": 106, "high": 109, "low": 104, "close": 108,
                "volume": 15, "is_closed": True,
            },
            {
                "ts_utc": "2026-12-27T06:00:00+00:00",
                "open": 108, "high": 112, "low": 107, "close": 111,
                "volume": 18, "is_closed": True,
            },
        ],
        "h4": [
            {
                "ts_utc": "2026-12-27T00:00:00+00:00",
                "open": 106, "high": 110, "low": 105, "close": 108,
                "volume": 50, "is_closed": True,
            }
        ],
        "m15": [
            {
                "ts_utc": "2026-12-25T18:00:00+00:00",
                "open": 99, "high": 101, "low": 98, "close": 100,
                "volume": 4, "is_closed": True,
            },
            {
                "ts_utc": "2026-12-26T18:00:00+00:00",
                "open": 103, "high": 104, "low": 102, "close": 103.5,
                "volume": 3, "is_closed": True,
            },
            {
                "ts_utc": "2026-12-27T06:45:00+00:00",
                "open": 110, "high": 112, "low": 109, "close": 111.5,
                "volume": 6, "is_closed": True,
            },
        ],
    }

    class Query:
        def __init__(self, client, table_name):
            self.client = client
            self.table_name = table_name
            self.filters = {}
            self.limit_value = 500
            self.order_desc = True

        def select(self, *_args):
            return self

        def eq(self, key, value):
            self.filters[key] = value
            return self

        def gte(self, key, value):
            self.filters[f"{key}__gte"] = value
            return self

        def lt(self, key, value):
            self.filters[f"{key}__lt"] = value
            return self

        def order(self, _key, desc=False):
            self.order_desc = bool(desc)
            return self

        def limit(self, value):
            self.limit_value = value
            return self

        def execute(self):
            assert self.table_name == "market_ohlcv"
            self.client.tables_seen.add(self.table_name)
            self.client.symbols_seen.add(self.filters.get("symbol"))
            self.client.timeframes_seen.add(self.filters.get("timeframe"))
            rows = list(rows_by_tf.get(self.filters.get("timeframe"), []))
            if self.filters.get("is_closed") is True:
                rows = [row for row in rows if row.get("is_closed") is True]
            lower = self.filters.get("ts_utc__gte")
            upper = self.filters.get("ts_utc__lt")
            if lower:
                rows = [row for row in rows if row["ts_utc"] >= lower]
            if upper:
                rows = [row for row in rows if row["ts_utc"] < upper]
            rows.sort(key=lambda row: row["ts_utc"], reverse=self.order_desc)
            return type("Response", (), {"data": rows[:self.limit_value]})()

    class Client:
        def __init__(self):
            self.tables_seen = set()
            self.symbols_seen = set()
            self.timeframes_seen = set()

        def table(self, table_name):
            return Query(self, table_name)

    client = Client()
    monkeypatch.setattr(historical_memory, "get_client", lambda: client)

    result = historical_memory.load_multi_timeframe_memory(
        instrument="XAU/USD",
        now=datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc),
    )

    horizons = result["horizons"]
    assert result["version"] == "historical-memory-v3"
    assert result["symbol"] == "XAUUSD"
    assert result["source"] == "market_ohlcv"
    assert client.tables_seen == {"market_ohlcv"}
    assert client.symbols_seen == {"XAUUSD"}
    assert client.timeframes_seen == {"h1", "h4", "m15"}

    assert horizons["1H"]["bars"] == 4
    assert horizons["4H"]["bars"] == 1
    assert horizons["1D"]["bars"] == 3
    assert horizons["1D"]["source_timeframe"] == "h1_aggregated_daily"
    assert horizons["1W"]["bars"] == 1
    assert horizons["1M"]["bars"] == 1
    assert horizons["today"]["bars"] == 2
    assert horizons["yesterday"]["bars"] == 1
    assert horizons["week"]["bars"] == 3
    assert horizons["month"]["bars"] == 3
    assert horizons["year"]["bars"] == 3
    assert result["history_quality"]["status"] == "VALID"


def test_historical_memory_returns_no_data_when_canonical_ohlcv_is_empty(monkeypatch):
    class Query:
        def select(self, *_args): return self
        def eq(self, *_args): return self
        def order(self, *_args, **_kwargs): return self
        def limit(self, *_args): return self
        def gte(self, *_args): return self
        def lt(self, *_args): return self
        def execute(self):
            return type("Response", (), {"data": []})()

    class Client:
        def table(self, name):
            assert name == "market_ohlcv"
            return Query()

    monkeypatch.setattr(historical_memory, "get_client", lambda: Client())
    result = historical_memory.load_multi_timeframe_memory(
        instrument="XAU/USD",
        now=datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc),
    )
    assert result["history_quality"]["status"] == "NO_DATA"
    assert result["horizons"]["today"]["status"] == "NO_DATA"
    assert result["horizons"]["year"]["status"] == "NO_DATA"
