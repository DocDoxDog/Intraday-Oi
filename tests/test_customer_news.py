from __future__ import annotations

from types import SimpleNamespace

from src.customer_briefing import render_macro_news
from src.customer_news import select_customer_news
from src.decision_object import _catalyst
from src.desk_voice import render_news, voice_inputs


def _parsed(*, status: str = "HEALTHY", pipeline_status: str = "OK") -> dict:
    return {
        "observed_at": "2026-12-25T18:00:00+00:00",
        "cfd_price": 4500.0,
        "future_price": 4510.0,
        "raw_series": {
            "news_source_health": {
                "status": status,
                "pipeline_status": pipeline_status,
                "sources_attempted": 3,
                "sources_succeeded": 3,
                "sources_failed": 0,
            },
            "news_event": {
                "customer_card_alert_actions": [
                    {
                        "headline": "Old scheduled CPI alert",
                        "event_key": "old-cpi",
                        "impact_tier": "CRITICAL",
                        "freshness": "STALE",
                        "event_time": "2026-12-25T13:30:00+00:00",
                    },
                ],
                "alert_actions": [
                    {
                        "headline": "USD — Core PCE Price Index m/m",
                        "event_key": "core-pce",
                        "impact_tier": "MEDIUM",
                        "freshness": "FRESH",
                        "event_phase": "PRE_T15",
                        "event_time": "2026-12-28T13:30:00+00:00",
                        "calendar": {
                            "forecast": "0.2%",
                            "previous": "0.3%",
                        },
                        "source": "Forex Factory",
                    },
                ],
            },
        },
        "news_context": [
            {
                "headline": "US GDP — prior-day publication",
                "canonical_event_id": "us-gdp-q3",
                "currency": "USD",
                "impact_tier": "HIGH",
                "freshness": "FRESH",
                "published_at": "2026-12-25T10:00:00+00:00",
                "actual": "3.1%",
                "forecast": "2.8%",
                "previous": "3.0%",
                "source": "BEA",
            },
            {
                "headline": "US GDP older than one day",
                "impact_tier": "CRITICAL",
                "freshness": "FRESH",
                "published_at": "2026-12-24T10:00:00+00:00",
            },
        ],
    }


def test_shared_selector_merges_alerts_and_context_with_one_freshness_rule() -> None:
    result = select_customer_news(_parsed())
    headlines = {item["headline"] for item in result["items"]}

    assert result["status"] == "HEALTHY"
    assert headlines == {
        "USD — Core PCE Price Index m/m",
        "US GDP — prior-day publication",
    }
    core_pce = next(item for item in result["items"] if item["headline"].startswith("USD"))
    assert core_pce["forecast"] == "0.2%"
    assert core_pce["previous"] == "0.3%"
    assert "Old scheduled CPI alert" not in headlines
    assert "US GDP older than one day" not in headlines


def test_scheduled_event_inside_seven_day_window_is_kept_and_outside_is_rejected() -> None:
    parsed = _parsed()
    events = parsed["raw_series"]["news_event"]["alert_actions"]
    events[0]["event_time"] = "2027-01-03T18:00:00+00:00"
    events[0]["published_at"] = "2026-12-25T17:55:00+00:00"

    result = select_customer_news(parsed)
    assert "USD — Core PCE Price Index m/m" not in {
        item["headline"] for item in result["items"]
    }


def test_prior_ict_day_headline_is_kept_inside_rolling_24_hour_window() -> None:
    result = select_customer_news(_parsed())
    assert "US GDP — prior-day publication" in {
        item["headline"] for item in result["items"]
    }


def test_voice_and_decision_catalyst_use_the_same_news_set() -> None:
    parsed = _parsed()
    voice = voice_inputs(parsed, {})
    catalyst = _catalyst(parsed, {})

    voice_headlines = {line for line in voice["news"]}
    catalyst_headlines = {item["headline"] for item in catalyst["items"]}
    assert "Core PCE Price Index m/m" in " ".join(voice_headlines)
    assert "US GDP — prior-day publication" in " ".join(voice_headlines)
    assert catalyst_headlines == {
        "USD — Core PCE Price Index m/m",
        "US GDP — prior-day publication",
    }
    assert voice["news_status"] == catalyst["news_status"] == "HEALTHY"
    assert voice["news_pipeline_status"] == catalyst["news_pipeline_status"] == "OK"


def test_discord_macro_news_uses_both_context_and_scheduled_alert_rows() -> None:
    text = render_macro_news(_parsed(), {})

    assert "Core PCE Price Index m/m" in text
    assert "US GDP — prior-day publication" in text
    assert "0.2%" in text
    assert "3.1%" in text
    assert "กำหนดการ 2026-12-28T13:30:00+00:00" in text
    assert "Old scheduled CPI alert" not in text


def test_unknown_feed_health_never_becomes_verified_no_news() -> None:
    parsed = _parsed(status="UNKNOWN")
    parsed["raw_series"]["news_event"] = {}
    parsed["news_context"] = []

    selection = select_customer_news(parsed)
    catalyst = _catalyst(parsed, {})
    text = render_macro_news(parsed, {})
    voice = voice_inputs(parsed, {})

    assert selection["status"] == "UNKNOWN"
    assert catalyst["has_new_catalyst"] is False
    assert "ยังยืนยันไม่ได้ว่าไม่มีข่าว" in catalyst["summary"]
    assert "ยังยืนยันไม่ได้ว่าไม่มีข่าว" in text
    assert voice["news_status"] == "UNKNOWN"
    assert "ยืนยันไม่ได้ว่าไม่มีข่าว" in render_news(SimpleNamespace(voice=voice))


def test_verified_empty_feed_is_distinct_from_unknown_and_partial() -> None:
    parsed = _parsed(status="NO_NEWS")
    parsed["raw_series"]["news_event"] = {}
    parsed["news_context"] = []

    catalyst = _catalyst(parsed, {})
    text = render_macro_news(parsed, {})

    assert catalyst["has_new_catalyst"] is False
    assert "ตรวจสอบ feed สำเร็จแล้ว" in catalyst["summary"]
    assert "ตรวจสอบ feed สำเร็จแล้ว" in text


def test_partial_feed_with_headlines_marks_both_voice_and_discord_copy() -> None:
    parsed = _parsed(status="PARTIAL")
    voice = voice_inputs(parsed, {})
    text = render_macro_news(parsed, {})

    assert voice["news"]
    assert "ข้อมูลบางส่วน" in render_news(SimpleNamespace(voice=voice))
    assert "ข้อมูลบางส่วน" in text


def test_no_news_status_with_eligible_events_is_downgraded_to_partial() -> None:
    parsed = _parsed(status="NO_NEWS")
    result = select_customer_news(parsed)

    assert result["items"]
    assert result["status"] == "PARTIAL"
