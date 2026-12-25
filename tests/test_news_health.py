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
