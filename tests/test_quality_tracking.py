from datetime import datetime, timedelta, UTC

from intelligence.news.ranking import _freshness_score
from src import quality_tracking as q
from src.edge_shadow import red_team

NOW = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)


class _Query:
    def __init__(self, client, name):
        self.client, self.name = client, name

    def __getattr__(self, attr):
        if attr == "not_":
            return self

        def call(*args, **_):
            if attr in {"insert", "upsert", "update"}:
                self.client.writes.append((self.name, attr, args[0]))
            return self

        return call

    def execute(self):
        return type("R", (), {"data": self.client.data.get(self.name, [])})()


class _Client:
    def __init__(self, **data):
        self.data, self.writes = data, []

    def table(self, name):
        return _Query(self, name)


def test_base_rate_is_smoothed_and_route_specific():
    filled = {"route": "A", "entry_hit_at": "x"}
    history = [{**filled, "tp1_hit_at": "y"}, {**filled, "sl_hit_at": "z"}, {**filled, "sl_hit_at": "z"}]
    assert q.base_rate(history, "A") == 0.4
    assert q.base_rate(history, "B") == 0.5


def test_unfilled_plan_is_not_scored():
    client = _Client()
    q.resolve_forecast(client, "id", {}, NOW)
    q.resolve_forecast(client, "id", {"entry_hit_at": "a", "sl_hit_at": "b"}, NOW)
    assert [w[2]["outcome"] for w in client.writes] == [0]


def test_revision_is_written_only_when_numbers_change():
    item = {"source": "S", "headline": "CPI", "event_time": NOW.isoformat(), "actual": "3.1%", "forecast": "3.0%"}
    client = _Client()
    assert q.record_news_revisions(client, [item]) == 1
    row = client.writes[0][2][0]
    stored = _Client(market_news_revisions=[row])
    assert q.record_news_revisions(stored, [item]) == 0
    assert q.record_news_revisions(stored, [{**item, "actual": "3.2%"}]) == 1
    assert q._number("-12K") == -12000


def test_price_change_uses_closed_bars_and_refuses_gaps():
    bars = [{"ts_utc": (NOW + timedelta(minutes=m)).isoformat(), "close": 4000 + m} for m in (-5, 0, 10)]
    assert q.price_change(bars, NOW, 5) == 5
    assert q.price_change(bars, NOW, 15) == 15
    assert q.price_change(bars, NOW, 60) is None


def test_news_weight_decays_by_category():
    assert _freshness_score(0) == 24
    assert _freshness_score(12) == 12
    assert _freshness_score(48, "GEOPOLITICAL") == 12
    assert _freshness_score(500) == 2


def test_red_team_objects_to_near_event_and_poor_reward():
    parsed = {"raw_series": {"news_context": [
        {"impact_tier": "HIGH", "event_time": (NOW + timedelta(minutes=10)).isoformat()}]}}
    plan = {"trade_plan": {"execution_plan": {"long_support": {"trigger": 100, "stop": 90, "targets": [105]}}}}
    assert red_team(parsed, plan, now=NOW) == [
        "HIGH_IMPACT_EVENT_WITHIN_30M", "TP1_REWARD_BELOW_RISK:long_support"]
