from datetime import datetime, timezone
from types import SimpleNamespace

from intelligence.news import free_feed


def test_one_discovery_provider_failure_preserves_other_provider(monkeypatch):
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(free_feed, "fetch_gdelt", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(
        free_feed,
        "fetch_forex_factory_calendar",
        lambda: [{"headline": "USD — Core PCE", "published_at": now, "event_time": now}],
    )
    monkeypatch.setattr(free_feed, "gold_relevance", lambda row: (True, "test"))
    monkeypatch.setattr(
        free_feed,
        "normalize_news",
        lambda row, detected_at: SimpleNamespace(published_at=now, headline=row["headline"]),
    )
    monkeypatch.setattr(free_feed, "cluster_news", lambda rows: ["cluster"])

    result = free_feed.collect_free_news_with_health(detected_at=now)
    assert result.status == "PARTIAL"
    assert len(result.items) == 1
    assert result.source_status["GDELT"] == "FAILED"
    assert result.source_status["FOREX_FACTORY_CALENDAR"] == "HEALTHY"


def test_both_discovery_provider_failures_are_reported(monkeypatch):
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    def fail():
        raise RuntimeError("offline")
    monkeypatch.setattr(free_feed, "fetch_gdelt", fail)
    monkeypatch.setattr(free_feed, "fetch_forex_factory_calendar", fail)

    result = free_feed.collect_free_news_with_health(detected_at=now)
    assert result.status == "FAILED"
    assert result.sources_attempted == 2
    assert result.sources_succeeded == 0
    assert result.sources_failed == 2
