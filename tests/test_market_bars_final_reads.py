from __future__ import annotations

from src import historical_memory, supabase_client


def test_historical_memory_requests_only_final_market_bars():
    class Query:
        def __init__(self, client, table_name):
            self.client = client
            self.table_name = table_name
            self.filters = {}

        def select(self, *_args):
            return self

        def eq(self, key, value):
            self.filters[key] = value
            return self

        def order(self, *_args, **_kwargs):
            return self

        def limit(self, *_args):
            return self

        def execute(self):
            self.client.table_name = self.table_name
            self.client.filters = dict(self.filters)
            return type("Response", (), {"data": []})()

    class Client:
        def table(self, table_name):
            return Query(self, table_name)

    client = Client()
    result = historical_memory._fetch_tf(client, "XAU/USD", "h1")

    assert result == []
    assert client.table_name == "market_bars"
    assert client.filters == {
        "source": "twelve_data",
        "instrument": "XAU/USD",
        "timeframe": "h1",
        "is_final": True,
    }


def test_event_outcome_reader_uses_only_final_twelve_data_m5_bars(monkeypatch):
    event = {
        "id": "event-1",
        "event_time": "2026-12-27T00:00:00+00:00",
        "path_before": {"nodes": []},
    }
    bar = {
        "bar_time": "2026-12-27T00:05:00+00:00",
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
            if self.table_name == "market_bars":
                self.client.bar_filters = dict(self.filters)
                return type("Response", (), {"data": [bar]})()
            if self.table_name == "market_event_outcomes":
                if self.payload is not None:
                    self.client.outcomes.append(self.payload)
                    return type("Response", (), {"data": [self.payload]})()
                return type("Response", (), {"data": []})()
            raise AssertionError(self.table_name)

    class Client:
        def __init__(self):
            self.tables_seen = []
            self.bar_filters = {}
            self.outcomes = []

        def table(self, table_name):
            return Query(self, table_name)

    def fake_measure(_event, bars, *, nodes, horizon_seconds):
        assert bars == [bar]
        assert nodes == []
        assert horizon_seconds in supabase_client.HORIZONS_SECONDS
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
    client = Client()
    written = supabase_client.resolve_market_event_outcomes(
        client,
        instrument="XAU/USD",
    )

    assert written == len(supabase_client.HORIZONS_SECONDS)
    assert client.bar_filters == {
        "source": "twelve_data",
        "timeframe": "m5",
        "is_final": True,
        "instrument": "XAU/USD",
    }
    assert client.tables_seen.count("market_bars") == 1
    assert len(client.outcomes) == len(supabase_client.HORIZONS_SECONDS)
