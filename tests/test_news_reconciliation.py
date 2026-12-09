from datetime import datetime, timezone

from intelligence.news.reconcile import reconcile_news_evidence
from intelligence.news.usd_filter import gold_relevance


def _dt(hour: int) -> str:
    return datetime(2026, 12, 10, hour, 30, tzinfo=timezone.utc).isoformat()


def test_calendar_event_is_enriched_by_official_evidence():
    rows = reconcile_news_evidence([
        {
            "source": "Forex Factory",
            "headline": "USD — Consumer Price Index (CPI) y/y",
            "event_time": _dt(13),
            "published_at": _dt(13),
            "category": "MACRO",
            "entities": ("USD",),
            "calendar": {"forecast": "3.0", "actual": "3.1"},
        },
        {
            "source": "BLS_CPI",
            "headline": "Consumer Price Index — November 2026",
            "published_at": _dt(13),
            "category": "INFLATION",
            "url": "https://www.bls.gov/",
        },
    ])
    assert len(rows) == 1
    row = rows[0]
    assert row["fact_status"] == "OFFICIAL_CONFIRMED"
    assert row["fact_source"] == "BLS_CPI"
    assert row["consensus_source"] == "Forex Factory"
    assert row["actual"] == "3.1"
    assert set(row["source_provenance"]) == {"Forex Factory", "BLS_CPI"}


def test_non_usd_calendar_remains_excluded():
    ok, reason = gold_relevance({
        "source": "Forex Factory",
        "category": "MACRO",
        "calendar": {"country": "EUR"},
        "currency": "EUR",
        "headline": "ECB rate decision",
    })
    assert not ok
    assert reason == "calendar:not_USD"


def test_geopolitical_discovery_is_gold_relevant_without_usd_tag():
    ok, reason = gold_relevance({
        "source": "GDELT",
        "category": "GEOPOLITICAL",
        "headline": "Military escalation around a major shipping route",
        "entities": ("CNY",),
    })
    assert ok
    assert reason == "global_risk"


def test_official_event_without_calendar_is_preserved():
    rows = reconcile_news_evidence([
        {
            "source": "FED_MONETARY",
            "headline": "Federal Reserve issues statement",
            "published_at": _dt(19),
            "category": "MONETARY_POLICY",
        }
    ])
    assert len(rows) == 1
    assert rows[0]["fact_status"] == "OFFICIAL_ONLY"
