from datetime import datetime, timezone

from intelligence.news.news_store import (
    _desired_stage,
    build_market_news_row,
    filter_market_news_actions,
)


def _calendar_action(**overrides):
    row = {
        "source": "Forex Factory",
        "external_id": "ff-123",
        "headline": "US CPI",
        "event_time": "2026-12-09T16:30:00+00:00",
        "actual": None,
        "forecast": "2.8",
        "previous": "2.7",
        "category": "MACRO",
        "event_phase": "PRE_T15",
    }
    row.update(overrides)
    return row


def test_market_news_uid_is_stable_for_equivalent_iso_timestamps():
    a = build_market_news_row(
        _calendar_action(event_time="2026-12-09T16:30:00+00:00"),
    )
    b = build_market_news_row(
        _calendar_action(event_time="2026-12-09T23:30:00+07:00"),
    )
    assert a is not None and b is not None
    assert a["news_uid"] == b["news_uid"]


def test_calendar_published_at_is_only_set_after_actual_exists():
    scheduled = build_market_news_row(
        _calendar_action(actual=None),
    )
    released = build_market_news_row(
        _calendar_action(
            actual="3.1",
            event_phase="RELEASE",
        ),
    )
    assert scheduled is not None and released is not None
    assert scheduled["published_at_utc"] is None
    assert released["published_at_utc"] == "2026-12-09T16:30:00+00:00"


def test_stage_mapping_keeps_t90_from_blocking_t15():
    assert _desired_stage({"event_phase": "PRE_T90"}) == "NEW"
    assert _desired_stage({"event_phase": "PRE_T15"}) == "PRE_30M"
    assert _desired_stage({"event_phase": "RELEASE"}) == "ACTUAL_RELEASED"


def test_market_news_stage_filter_blocks_duplicate_and_allows_progression():
    action = _calendar_action(event_phase="PRE_T15")
    allowed = filter_market_news_actions([action], stages={})
    assert len(allowed) == 1
    assert allowed[0]["_market_news_stage"] == "PRE_30M"

    blocked = filter_market_news_actions(
        [action],
        stages={allowed[0]["_market_news_uid"]: "PRE_30M"},
    )
    assert blocked == []

    release = _calendar_action(
        event_phase="RELEASE",
        actual="3.1",
    )
    release_uid = build_market_news_row(release)["news_uid"]
    progressed = filter_market_news_actions(
        [release],
        stages={release_uid: "PRE_30M"},
    )
    assert len(progressed) == 1
    assert progressed[0]["_market_news_stage"] == "ACTUAL_RELEASED"


def test_breaking_stage_is_durable_and_idempotent():
    action = _calendar_action(
        source="Forex Factory",
        external_id="breaking-1",
        headline="Fed emergency statement",
        event_phase="BREAKING",
        event_time=None,
        published_at="2026-12-09T16:30:00+00:00",
        category="BREAKING",
    )
    row = build_market_news_row(action)
    assert row is not None
    assert _desired_stage(action) == "BREAKING_SENT"

    allowed = filter_market_news_actions([action], stages={})
    assert len(allowed) == 1
    assert allowed[0]["_market_news_stage"] == "BREAKING_SENT"

    uid = allowed[0]["_market_news_uid"]
    assert filter_market_news_actions(
        [action], stages={uid: "BREAKING_SENT"}
    ) == []
