from datetime import datetime, timezone

from intelligence.news.health import combine_news_source_health, mark_news_pipeline_failure


def test_combined_health_marks_partial_when_any_source_fails():
    result = combine_news_source_health({
        "official": {"sources_attempted": 6, "sources_succeeded": 5, "sources_failed": 1, "items_returned": 3},
        "discovery": {"sources_attempted": 2, "sources_succeeded": 1, "sources_failed": 1, "items_returned": 2},
    })
    assert result["status"] == "PARTIAL"
    assert result["sources_succeeded"] == 6
    assert result["sources_failed"] == 2
    assert result["items_returned"] == 5


def test_no_news_requires_successful_empty_collection():
    result = combine_news_source_health({
        "official": {"sources_attempted": 2, "sources_succeeded": 2, "sources_failed": 0, "items_returned": 0},
        "discovery": {"sources_attempted": 2, "sources_succeeded": 2, "sources_failed": 0, "items_returned": 0},
    })
    assert result["status"] == "NO_NEWS"


def test_failed_pipeline_cannot_be_reported_as_no_news():
    result = mark_news_pipeline_failure(
        {"status": "NO_NEWS", "sources_succeeded": 4, "source_errors": []},
        ValueError("bad payload"),
    )
    assert result["status"] == "PARTIAL"
    assert result["pipeline_status"] == "FAILED"
    assert result["pipeline_error"] == "ValueError"



def test_news_renderer_does_not_claim_no_news_when_feed_is_partial():
    from types import SimpleNamespace
    from src.desk_voice import render_news

    decision = SimpleNamespace(voice={
        "news": [],
        "news_status": "PARTIAL",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "ยืนยันไม่ได้ว่าไม่มีข่าว" in text
    assert "ไม่มีข่าวแรง" not in text


def test_news_renderer_reports_verified_empty_feed():
    from types import SimpleNamespace
    from src.desk_voice import render_news

    decision = SimpleNamespace(voice={
        "news": [],
        "news_status": "NO_NEWS",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "ตรวจ feed สำเร็จแล้ว" in text


def test_news_renderer_shows_scheduled_medium_events():
    from types import SimpleNamespace
    from src.desk_voice import render_news

    decision = SimpleNamespace(voice={
        "news": ["• [MEDIUM] USD — Core PCE Price Index m/m · คาด 0.2% · ก่อน 0.3%"],
        "news_status": "HEALTHY",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "Core PCE Price Index" in text
