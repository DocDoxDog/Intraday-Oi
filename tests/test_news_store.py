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


def test_market_news_persists_source_validated_neutral_surprise():
    row = build_market_news_row(
        _calendar_action(
            actual="3.1%",
            forecast="2.9%",
            actual_source="forexfactory_html",
            forecast_source="forexfactory_json",
            published_at="2026-12-09T16:30:00+00:00",
        )
    )

    assert row is not None
    assert row["surprise_status"] == "VALIDATED"
    assert row["surprise_value"] == "0.2"
    assert row["surprise_unit"] == "%"
    assert row["surprise_direction"] == "ABOVE"
    assert row["actual_source"] == "forexfactory_html"
    assert row["forecast_source"] == "forexfactory_json"


def test_market_news_does_not_compare_actual_and_forecast_with_different_units():
    row = build_market_news_row(
        _calendar_action(
            actual="3.1%",
            forecast="3.1",
            actual_source="official_actual",
            forecast_source="official_forecast",
            published_at="2026-12-09T16:30:00+00:00",
        )
    )

    assert row is not None
    assert row["surprise_status"] == "UNIT_MISMATCH"
    assert row["surprise_value"] is None
    assert row["surprise_direction"] is None


def test_market_news_does_not_infer_surprise_without_source_provenance():
    row = build_market_news_row(
        _calendar_action(
            actual="3.1",
            forecast="2.9",
            published_at="2026-12-09T16:30:00+00:00",
        )
    )

    assert row is not None
    assert row["surprise_status"] == "SOURCE_UNVERIFIED"
    assert row["surprise_value"] is None


def test_news_normalization_keeps_surprise_status_and_release_timestamp_separate():
    from intelligence.news.normalization import normalize_news

    published = datetime(2026, 12, 9, 16, 30, tzinfo=timezone.utc)
    item = normalize_news(
        {
            "headline": "US CPI",
            "source": "Forex Factory",
            "url": "https://example.test/cpi",
            "published_at": published,
            "event_time": published,
            "calendar": {
                "actual": "3.1%",
                "forecast": "2.9%",
                "actual_source": "forexfactory_html",
                "forecast_source": "forexfactory_json",
                "data_status": "HTML_ENRICHED",
                "retrieved_at": published,
            },
        },
        detected_at=published,
    )

    legacy = item.as_legacy_dict()
    assert legacy["event_time"] == published.isoformat()
    assert legacy["published_at"] == published.isoformat()
    assert legacy["calendar_retrieved_at"] == published.isoformat()
    assert legacy["surprise_status"] == "VALIDATED"
    assert legacy["surprise_value"] == "0.2"
    assert legacy["surprise_direction"] == "ABOVE"
