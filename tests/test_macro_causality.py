from src.macro_causality import build_macro_event_causality


def _action(**extra):
    row = {
        "headline": "USD — Nonfarm Payrolls",
        "event_type": "SCHEDULED_CALENDAR",
        "actual": "-6K",
        "forecast": "90K",
        "previous": "144K",
        "impact_tier": "CRITICAL",
    }
    row.update(extra)
    return row


def test_weak_nfp_creates_dovish_pressure_and_bullish_gold_channel():
    result = build_macro_event_causality(_action())
    assert result["event_kind"] == "NFP"
    assert result["surprise"]["delta"] == -96000
    assert result["surprise"]["strength"] == "EXTREME"
    assert result["policy"]["bias"] == "DOVISH_PRESSURE"
    assert result["gold"]["fundamental_bias"] == "BULLISH"


def test_lower_unemployment_can_conflict_with_weak_nfp():
    result = build_macro_event_causality(
        _action(unemployment_actual="4.0%", unemployment_forecast="4.1%")
    )
    assert result["policy"]["bias"] == "MIXED"



def test_related_unemployment_detail_can_make_nfp_policy_read_mixed():
    result = build_macro_event_causality(
        _action(),
        related_events=[{
            "headline": "USD — Unemployment Rate",
            "event_type": "SCHEDULED_CALENDAR",
            "actual": "4.0%",
            "forecast": "4.1%",
        }],
    )
    assert result["policy"]["bias"] == "MIXED"
    assert result["related_events"][0]["event_kind"] == "UNEMPLOYMENT"

def test_strong_nfp_creates_hawkish_pressure_and_bearish_gold_channel():
    result = build_macro_event_causality(
        _action(actual="+180K", forecast="+90K")
    )
    assert result["policy"]["bias"] == "HAWKISH_PRESSURE"
    assert result["gold"]["fundamental_bias"] == "BEARISH"


def test_time_series_can_detect_reversal():
    parsed = {
        "raw_series": {
            "time_series": {
                "news_event_windows": [{
                    "post_5m_return": 0.006,
                    "post_30m_return": -0.004,
                }]
            }
        }
    }
    result = build_macro_event_causality(
        _action(external_id="nfp-2026-12", event_time="2026-12-12T13:30:00Z"),
        {
            "raw_series": {
                "time_series": {
                    "news_event_windows": [{
                        "external_id": "nfp-2026-12",
                        "event_time": "2026-12-12T13:30:00Z",
                        "post_5m_return": 0.006,
                        "post_30m_return": -0.004,
                    }]
                }
            }
        },
    )
    assert result["market_reaction"]["reversal_risk"] == "CONFIRMED"


def test_event_engine_does_not_create_trade_signal():
    result = build_macro_event_causality(_action())
    assert "entry" not in result
    assert "trade_plan" not in result



def test_jobless_claims_use_unemployment_direction_semantics():
    result = build_macro_event_causality(
        _action(
            headline="USD — Initial Jobless Claims",
            actual="240K",
            forecast="220K",
        )
    )
    assert result["event_kind"] == "UNEMPLOYMENT"
    assert result["policy"]["bias"] == "DOVISH_PRESSURE"
    assert result["gold"]["fundamental_bias"] == "BULLISH"


def test_ppi_is_treated_as_inflation_not_generic():
    result = build_macro_event_causality(
        _action(
            headline="USD — Producer Price Index",
            actual="3.2%",
            forecast="3.0%",
        )
    )
    assert result["event_kind"] == "CPI"
    assert result["policy"]["bias"] == "HAWKISH_PRESSURE"
    assert result["gold"]["fundamental_bias"] == "BEARISH"


def test_unmatched_event_does_not_borrow_latest_unrelated_market_reaction():
    parsed = {
        "raw_series": {
            "time_series": {
                "news_event_windows": [{
                    "external_id": "different-release",
                    "event_time": "2026-12-12T13:45:00Z",
                    "post_5m_return": -0.01,
                    "post_30m_return": -0.02,
                }]
            }
        }
    }

    result = build_macro_event_causality(
        _action(external_id="nfp-release", event_time="2026-12-12T13:30:00Z"),
        parsed,
    )

    assert result["market_reaction"]["post_5m_return"] is None
    assert result["market_reaction"]["post_30m_return"] is None
    assert result["market_reaction"]["post_5m_direction"] == "UNKNOWN"


def test_event_reaction_matches_equivalent_utc_timestamp_formats():
    parsed = {
        "raw_series": {
            "time_series": {
                "news_event_windows": [{
                    "event_time": "2026-12-12T13:30:00+00:00",
                    "post_5m_return": 0.003,
                    "post_30m_return": 0.005,
                }]
            }
        }
    }

    result = build_macro_event_causality(
        _action(event_time="2026-12-12T13:30:00Z"),
        parsed,
    )

    assert result["market_reaction"]["post_5m_return"] == 0.003
    assert result["market_reaction"]["post_30m_return"] == 0.005
