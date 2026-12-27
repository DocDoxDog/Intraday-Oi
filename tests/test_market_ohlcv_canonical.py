from __future__ import annotations

from src import ohlcv_store, supabase_client


def test_legacy_market_bars_writer_is_only_a_compatibility_wrapper(monkeypatch):
    client = object()
    calls = []

    monkeypatch.setattr(supabase_client, "get_client", lambda: client)

    def fake_upsert(received_client, technical_context, **kwargs):
        calls.append((received_client, technical_context, kwargs))
        return 7

    monkeypatch.setattr(ohlcv_store, "upsert_market_ohlcv", fake_upsert)
    context = {
        "symbol": "XAU/USD",
        "ohlcv": {"m5": [{"datetime": "2026-12-27T00:00:00Z"}]},
    }

    result = supabase_client.upsert_market_bars(context)

    assert result == 7
    assert calls == [(client, context, {"symbol": "XAUUSD"})]


def test_market_event_outcomes_reads_closed_m5_from_canonical_warehouse(monkeypatch):
    event = {
        "id": "event-1",
        "event_time": "2026-12-27T00:00:00+00:00",
        "path_before": {"nodes": []},
    }
    bar = {
        "ts_utc": "2026-12-27T00:05:00+00:00",
        "open": 3800,
        "high": 3805,
        "low": 3798,
        "close": 3802,
        "volume": 100,
    }

    class Query:
        def __init__(self, client, table_name):
            self.client = client
            self.table_name = table_name
            self.filters = {}
            self.payload = None

        def select(self, *_args):
            return self

        def eq(self, key, value):
            self.filters[key] = value
            return self

        def order(self, *_args, **_kwargs):
            return self

        def limit(self, *_args):
            return self

        def insert(self, payload):
            self.payload = payload
            return self

        def execute(self):
            self.client.tables_seen.append(self.table_name)
            if self.table_name == "market_events":
                return type("Response", (), {"data": [event]})()
            if self.table_name == "market_ohlcv":
                self.client.ohlcv_filters = dict(self.filters)
                return type("Response", (), {"data": [bar]})()
            if self.table_name == "market_event_outcomes":
                if self.payload is not None:
                    self.client.outcome_rows.append(self.payload)
                    return type("Response", (), {"data": [self.payload]})()
                return type("Response", (), {"data": []})()
            raise AssertionError(self.table_name)

    class Client:
        def __init__(self):
            self.tables_seen = []
            self.ohlcv_filters = {}
            self.outcome_rows = []

        def table(self, table_name):
            return Query(self, table_name)

    client = Client()
    seen = []

    def fake_measure(received_event, bars, *, nodes, horizon_seconds):
        seen.append((received_event, bars, nodes, horizon_seconds))
        return {
            "observed_at": "2026-12-27T00:10:00+00:00",
            "forward_return": 0.001,
            "forward_range": 0.002,
            "mfe": 0.003,
            "mae": -0.001,
            "next_node_hit": None,
            "next_node_id": None,
            "time_to_next_node_seconds": None,
            "outcome_state": "OBSERVED",
            "metrics": {},
        }

    monkeypatch.setattr(supabase_client, "measure_outcome", fake_measure)
    written = supabase_client.resolve_market_event_outcomes(
        client,
        instrument="XAU/USD",
    )

    assert written == len(supabase_client.HORIZONS_SECONDS)
    assert client.ohlcv_filters == {
        "symbol": "XAUUSD",
        "timeframe": "m5",
        "is_closed": True,
    }
    assert "market_bars" not in client.tables_seen
    assert client.tables_seen.count("market_ohlcv") == 1
    assert seen
    assert seen[0][1][0]["bar_time"] == bar["ts_utc"]
    assert len(client.outcome_rows) == len(supabase_client.HORIZONS_SECONDS)
