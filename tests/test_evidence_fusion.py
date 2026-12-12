from src.evidence_fusion import build_evidence_fusion


def test_open_interest_never_casts_a_directional_vote():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "cfd_price": 4200,
        "raw_series": {
            "market_state": {"gamma": {"net_gex": -1000000, "call_wall": 4250, "put_wall": 4150}},
            "totals": {"oi_change_total": 5000},
        },
    }
    result = build_evidence_fusion(parsed, {}, {})
    assert result["expectation"] == "UNCONFIRMED"
    assert result["oi_context"]["oi_change_state"] == "OPEN_INTEREST_EXPANSION"
    assert result["oi_context"]["gex_state"] == "NEGATIVE_NET_GEX_ESTIMATE"
    assert result["oi_context"]["directional_vote"] == "NONE"
    assert "actual inventory" in " ".join(result["oi_context"]["limitations"]).lower()


def test_fusion_reports_conflicts_between_independent_domains():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "macro_state": {"status": "OK", "bias_eligible": True, "macro_bias": "GOLD_SUPPORTIVE"},
            "market_psychology": {"price_journey": {"timeframes": {"m15": {"direction": "DOWN"}}}},
        },
    }
    state = {"decision": {"structural_bias": "BEARISH"}}
    multi = {"microstructure": {"status": "AVAILABLE", "instrument_relation": "DIRECT_TARGET", "aggressor_flow": {"classification": "NET_AGGRESSIVE_SELLING"}}}
    result = build_evidence_fusion(parsed, state, multi)
    assert result["expectation"] == "BEARISH"
    assert result["confidence"] == "STRONG_ALIGNMENT"
    assert result["available_directional_domains"] == 3
    assert any(x["domain"] == "price_journey_corroboration" and x["weight"] == 0 for x in result["directional_evidence"])
    assert result["weighted_votes"]["BEARISH"] > result["weighted_votes"]["BULLISH"]


def test_event_risk_uses_only_upcoming_timestamped_events():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "news_context": [
            {"headline": "CPI", "relevance": "HIGH", "event_time": "2026-12-11T10:45:00+00:00"},
            {"headline": "Old event", "relevance": "HIGH", "event_time": "2026-12-11T09:00:00+00:00"},
        ],
    }
    result = build_evidence_fusion(parsed, {}, {})
    assert result["event_risk"]["status"] == "ELEVATED"
    assert [x["headline"] for x in result["event_risk"]["events"]] == ["CPI"]


def test_correlated_price_structure_and_journey_do_not_create_false_strong_alignment():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "market_psychology": {
                "price_journey": {"timeframes": {"m15": {"direction": "DOWN"}}}
            }
        },
    }
    state = {"decision": {"structural_bias": "BEARISH"}}
    result = build_evidence_fusion(parsed, state, {})
    assert result["expectation"] == "BEARISH"
    assert result["available_directional_domains"] == 1
    assert result["confidence"] == "LOW_ALIGNMENT"
    assert result["weighted_votes"]["BEARISH"] == 3



def test_stale_macro_context_is_visible_but_excluded_from_directional_fusion():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "macro_state": {
                "status": "PARTIAL",
                "bias_eligible": False,
                "macro_bias": "GOLD_SUPPORTIVE",
                "data_quality": {"core_fresh": False},
            }
        },
    }
    state = {"decision": {"structural_bias": "BEARISH"}}

    result = build_evidence_fusion(parsed, state, {})

    assert result["expectation"] == "BEARISH"
    assert result["weighted_votes"]["BULLISH"] == 0
    assert not any(row["domain"] == "macro" for row in result["directional_evidence"])
    assert result["macro_context"]["bias_eligible"] is False
    assert result["macro_context"]["regime"] == "UNKNOWN"
    assert result["macro_context"]["source_label"] == "GOLD_SUPPORTIVE"
    assert result["macro_context"]["exclusion_reason"] == "CORE_MACRO_DATA_NOT_FRESH_ALIGNED_OR_VALID"


def test_fresh_core_macro_vote_survives_optional_feed_partial_status():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "macro_state": {
                "status": "PARTIAL",
                "bias_eligible": True,
                "macro_bias": "GOLD_SUPPORTIVE",
                "data_quality": {"core_fresh": True, "series_missing": ["breakeven_10y"]},
            }
        },
    }

    result = build_evidence_fusion(parsed, {}, {})

    assert result["expectation"] == "BULLISH"
    assert result["weighted_votes"]["BULLISH"] == 1
    assert any(row["domain"] == "macro" for row in result["directional_evidence"])


def test_physical_gold_economics_cannot_cast_an_intraday_order_flow_vote():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {},
    }
    domains = {
        "microeconomics": {
            "status": "AVAILABLE",
            "instrument_relation": "DIRECT_TARGET",
            "aggressor_flow": {"classification": "NET_AGGRESSIVE_BUYING"},
        }
    }

    result = build_evidence_fusion(parsed, {}, domains)

    assert result["expectation"] == "UNCONFIRMED"
    assert not any(row["domain"] == "classified_trade_flow" for row in result["directional_evidence"])


def test_fusion_preserves_distinct_microstructure_and_physical_economics_domains():
    domains = {
        "microstructure": {
            "status": "AVAILABLE",
            "instrument_relation": "DIRECT_TARGET",
            "aggressor_flow": {"classification": "NET_AGGRESSIVE_BUYING"},
        },
        "microeconomics": {
            "status": "AVAILABLE",
            "metrics": {"gold_etf_demand_tonnes": {"value": 211.168, "unit": "tonnes"}},
        },
    }

    result = build_evidence_fusion({"observed_at": "2026-12-11T10:00:00+00:00"}, {}, domains)

    assert result["expectation"] == "BULLISH"
    assert result["microstructure"]["status"] == "AVAILABLE"
    assert result["microeconomics"]["metrics"]["gold_etf_demand_tonnes"]["value"] == 211.168
    assert result["gold_market_economics"] == result["microeconomics"]


def test_stale_wall_history_is_not_reported_as_latest_psychology_reaction():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "market_psychology": {
                "state": "OBSERVE",
                "wall_events": [{"reaction": "REJECT_UP", "age_m15_bars": 18}],
                "fresh_wall_events": [],
            }
        },
    }

    result = build_evidence_fusion(parsed, {}, {})

    assert result["market_psychology"]["last_wall_reaction"] is None


def test_fusion_prefers_current_domain_psychology_over_stale_raw_snapshot():
    parsed = {
        "observed_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "market_psychology": {
                "wall_events": [{"reaction": "REJECT_UP"}],
                "fresh_wall_events": [{"reaction": "REJECT_UP"}],
            }
        },
    }
    domains = {
        "psychology": {
            "state": "OBSERVE",
            "wall_events": [{"reaction": "ACCEPT_UP", "age_m15_bars": 0}],
            "fresh_wall_events": [{"reaction": "ACCEPT_UP", "age_m15_bars": 0}],
        }
    }

    result = build_evidence_fusion(parsed, {}, domains)

    assert result["market_psychology"]["last_wall_reaction"] == "ACCEPT_UP"


def test_cross_market_gold_futures_flow_is_a_lower_weight_proxy_vote():
    domains = {
        "microstructure": {
            "status": "AVAILABLE",
            "instrument_relation": "CROSS_MARKET_GOLD_FUTURES",
            "aggressor_flow": {"classification": "NET_AGGRESSIVE_BUYING"},
        }
    }

    result = build_evidence_fusion(
        {"observed_at": "2026-12-11T10:00:00+00:00"}, {}, domains
    )

    vote = next(x for x in result["directional_evidence"] if x["domain"] == "cross_market_gold_futures_flow")
    assert vote["direction"] == "BULLISH"
    assert vote["weight"] == 1
    assert result["expectation"] == "BULLISH"
