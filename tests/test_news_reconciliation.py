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


def test_official_actual_overrides_stale_calendar_value():
    rows = reconcile_news_evidence([
        {
            "source": "Forex Factory",
            "headline": "USD — Nonfarm Payrolls",
            "event_time": _dt(13),
            "published_at": _dt(13),
            "category": "MACRO",
            "entities": ("USD",),
            "calendar": {"forecast": "100K", "actual": "90K", "previous": "80K"},
        },
        {
            "source": "BLS_EMPLOYMENT",
            "headline": "Employment Situation — November 2026",
            "published_at": _dt(13),
            "category": "LABOR",
            "actual": "95K",
            "previous": "82K",
            "url": "https://www.bls.gov/",
        },
    ])
    assert len(rows) == 1
    assert rows[0]["forecast"] == "100K"
    assert rows[0]["actual"] == "95K"
    assert rows[0]["previous"] == "82K"


def test_duplicate_identical_official_rows_do_not_create_index_collision():
    rows = reconcile_news_evidence([
        {
            "source": "Forex Factory",
            "headline": "USD — CPI",
            "event_time": _dt(13),
            "published_at": _dt(13),
            "category": "MACRO",
            "entities": ("USD",),
            "calendar": {"forecast": "3.0"},
        },
        {
            "source": "BLS_CPI",
            "headline": "Consumer Price Index",
            "published_at": _dt(13),
            "category": "INFLATION",
            "actual": "3.1",
        },
        {
            "source": "BLS_CPI",
            "headline": "Consumer Price Index",
            "published_at": _dt(13),
            "category": "INFLATION",
            "actual": "3.1",
        },
    ])
    assert len(rows) == 2
    assert sum(row.get("fact_status") == "OFFICIAL_CONFIRMED" for row in rows) == 1
    assert sum(row.get("fact_status") == "OFFICIAL_ONLY" for row in rows) == 1


def test_family_uses_whole_words_not_substrings():
    from intelligence.news.reconcile import _family

    assert _family({"headline": "Shipping rates surge"}) == "OTHER"
    assert _family({"headline": "Fed forward guidance signals patience"}) != "GEOPOLITICS"
    assert _family({"headline": "Software stocks rally"}) != "GEOPOLITICS"
    assert _family({"headline": "Dollar slides after payrolls"}) == "NFP"
    assert _family({"headline": "Missile strikes hit port"}) == "GEOPOLITICS"
