from datetime import UTC, datetime

from src.news_reaction import build_news_reaction_research, measure_news_reaction


def _bars():
    return [
        {
            "datetime": "2026-12-06T00:00:00+00:00",
            "open": 4000,
            "high": 4002,
            "low": 3998,
            "close": 4000,
            "is_final": True,
        },
        {
            "datetime": "2026-12-06T00:05:00+00:00",
            "open": 4000,
            "high": 4050,
            "low": 3995,
            "close": 4040,
            "is_final": True,
        },
        {
            "datetime": "2026-12-06T00:10:00+00:00",
            "open": 4040,
            "high": 4060,
            "low": 4035,
            "close": 4050,
            "is_final": True,
        },
        {
            "datetime": "2026-12-06T00:15:00+00:00",
            "open": 4050,
            "high": 4055,
            "low": 4020,
            "close": 4030,
            "is_final": True,
        },
        {
            "datetime": "2026-12-06T00:30:00+00:00",
            "open": 4030,
            "high": 4040,
            "low": 3980,
            "close": 3990,
            "is_final": True,
        },
        {
            "datetime": "2026-12-06T01:00:00+00:00",
            "open": 3990,
            "high": 4010,
            "low": 3950,
            "close": 3960,
            "is_final": True,
        },
        {
            "datetime": "2026-12-06T04:00:00+00:00",
            "open": 3960,
            "high": 3975,
            "low": 3900,
            "close": 3920,
            "is_final": True,
        },
    ]


def test_news_reaction_excludes_event_bar_and_detects_reversal_and_wall_rejection():
    event = {
        "external_id": "cpi-1",
        "source": "BLS_CPI",
        "headline": "CPI release",
        "event_time": "2026-12-06T00:00:00+00:00",
        "actual": 3.3,
        "forecast": 3.2,
        "previous": 3.1,
        "gold_bias": "POTENTIALLY_NEGATIVE",
        "impact_tier": "CRITICAL",
        "event_type": "SCHEDULED_CALENDAR",
    }
    result = measure_news_reaction(
        event,
        bars=_bars(),
        as_of=datetime(2026, 12, 6, 5, tzinfo=UTC),
        put_wall=3985,
        call_wall=4045,
    )
    assert result["status"] == "READY"
    assert "4h" not in result["ready_horizons"]
    assert result["reversal_5m_to_30m"] is True
    assert result["surprise"]["delta"] == 0.1
    assert result["hypothesis_direction"] == "DOWN"
    assert result["hypothesis_edge_t30"] is not None
    assert result["horizons"]["t_plus_5m"]["wall_state"] == "REJECT_CALL"
    assert result["horizons"]["t_plus_30m"]["wall_state"] == "REJECT_PUT"
    assert result["quality"]["event_bar_excluded_from_reaction"] is True


def test_news_reaction_uses_four_hour_bar_only_when_available():
    event = {
        "external_id": "fed-1",
        "headline": "Fed",
        "event_time": "2026-12-06T00:00:00+00:00",
        "gold_bias": "POTENTIALLY_SUPPORTIVE",
    }
    result = measure_news_reaction(
        event,
        bars=_bars(),
        as_of=datetime(2026, 12, 6, 5, tzinfo=UTC),
        put_wall=3985,
        call_wall=4045,
    )
    assert "240m" in result["ready_horizons"]
    assert result["horizons"]["t_plus_240m"]["price"] == 3920


def test_news_reaction_research_is_chronological_and_bounded():
    items = [
        {
            "external_id": "a",
            "headline": "A",
            "event_time": "2026-12-06T00:00:00+00:00",
        },
        {
            "external_id": "b",
            "headline": "B",
            "event_time": "2026-12-06T00:30:00+00:00",
        },
        {
            "external_id": "future",
            "headline": "future",
            "event_time": "2026-12-06T08:00:00+00:00",
        },
    ]
    result = build_news_reaction_research(
        items,
        technical_context={"ohlcv": {"m5": _bars()}},
        as_of=datetime(2026, 12, 6, 1, tzinfo=UTC),
        limit=10,
    )
    assert result["stats"]["events"] == 2
    assert [row["event_id"] for row in result["events"]] == ["a", "b"]


def test_no_lookahead_from_unfinalized_bars():
    event = {
        "external_id": "n1",
        "event_time": "2026-12-06T00:00:00+00:00",
    }
    bars = _bars()
    bars[1]["is_final"] = False
    result = measure_news_reaction(
        event,
        bars=bars,
        as_of=datetime(2026, 12, 6, 1, tzinfo=UTC),
    )
    assert "5m" not in result["ready_horizons"]
