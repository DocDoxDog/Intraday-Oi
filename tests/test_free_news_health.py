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


def test_future_scheduled_calendar_event_is_not_dropped(monkeypatch):
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    scheduled = datetime(2026, 12, 25, 18, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(free_feed, "fetch_gdelt", lambda: [])
    monkeypatch.setattr(
        free_feed,
        "fetch_forex_factory_calendar",
        lambda: [{
            "headline": "USD — Core PCE Price Index m/m",
            "published_at": scheduled,
            "event_time": scheduled,
            "category": "MACRO",
        }],
    )
    monkeypatch.setattr(free_feed, "gold_relevance", lambda row: (True, "calendar"))
    monkeypatch.setattr(
        free_feed,
        "normalize_news",
        lambda row, detected_at: SimpleNamespace(
            published_at=scheduled,
            event_time=scheduled,
            headline=row["headline"],
        ),
    )
    monkeypatch.setattr(free_feed, "cluster_news", lambda rows: ["cluster"])

    result = free_feed.collect_free_news_with_health(detected_at=now)
    assert result.status == "HEALTHY"
    assert len(result.items) == 1
    assert result.items[0].event_time == scheduled


def test_future_discovery_headline_is_not_misclassified_as_calendar(monkeypatch):
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    scheduled = datetime(2026, 12, 25, 18, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(free_feed, "fetch_gdelt", lambda: [{
        "headline": "Future dated geopolitical item",
        "published_at": scheduled,
    }])
    monkeypatch.setattr(free_feed, "fetch_forex_factory_calendar", lambda: [])
    monkeypatch.setattr(free_feed, "gold_relevance", lambda row: (True, "test"))
    monkeypatch.setattr(
        free_feed,
        "normalize_news",
        lambda row, detected_at: SimpleNamespace(
            published_at=scheduled,
            event_time=None,
            headline=row["headline"],
        ),
    )

    result = free_feed.collect_free_news_with_health(detected_at=now)
    assert result.status == "NO_NEWS"
    assert result.items == []
