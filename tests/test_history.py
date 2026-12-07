from src.history import _history_contract_prefix



def test_history_contract_prefix_stable():
    first = "Gold (OG|GC) OG1V6 (1.23 DTE) vs 4210.8 (+8.5) - Open Interest"
    second = "Gold (OG|GC) OG1V6 (0.21 DTE) vs 4208.5 (+6.9) - Open Interest"
    assert _history_contract_prefix(first) == "Gold (OG|GC) OG1V6"
    assert _history_contract_prefix(second) == "Gold (OG|GC) OG1V6"


def test_historical_memory_exposes_requested_horizons(monkeypatch):
    import src.historical_memory as hm

    class DummyQuery:
        def select(self, *args): return self
        def eq(self, *args): return self
        def gte(self, *args): return self
        def lt(self, *args): return self
        def order(self, *args, **kwargs): return self
        def limit(self, *args): return self
        def execute(self):
            return type("R", (), {"data": []})()

    class DummyClient:
        def table(self, *args): return DummyQuery()

    monkeypatch.setattr(hm, "get_client", lambda: DummyClient())
    out = hm.load_multi_timeframe_memory()
    assert all(k in out["horizons"] for k in ("1H", "4H", "today", "yesterday", "week", "month", "year"))
