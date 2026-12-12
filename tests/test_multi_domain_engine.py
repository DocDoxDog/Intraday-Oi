from src.multi_domain_engine import _psych, _technical_setup_candidates


def test_technical_candidates_are_source_derived_and_distinct():
    parsed = {
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {"open": 100, "high": 103, "low": 99, "close": 102, "datetime": "2026-10-27T10:00:00Z"},
                    {"open": 102, "high": 107, "low": 100, "close": 103, "datetime": "2026-10-27T10:05:00Z"},
                ],
                "m15": [
                    {"open": 110, "high": 112, "low": 105, "close": 108, "datetime": "2026-10-27T10:00:00Z"},
                    {"open": 108, "high": 109, "low": 104, "close": 106, "datetime": "2026-10-27T10:15:00Z"},
                ],
                "h1": [
                    {"open": 100, "high": 115, "low": 95, "close": 110, "datetime": "2026-10-27T10:00:00Z"},
                ],
            }
        }
    }
    state = {
        "price": {"cfd": 105},
        "technical": {
            "m5": {
                "trend": "bullish",
                "bos": "bullish_bos",
                "fvg": {"side": "bullish", "low": 100, "high": 102},
                "prior_high": 110,
                "prior_low": 95,
                "fibonacci": {"swing_high": 115, "swing_low": 95, "retracement_62": 102.6, "retracement_79": 99.2},
            },
            "m15": {
                "trend": "bearish",
                "fvg": {"side": "bearish", "low": 108, "high": 110},
                "prior_high": 112,
                "prior_low": 104,
                "fibonacci": {"swing_high": 115, "swing_low": 100, "retracement_62": 105.7, "retracement_79": 103.15},
            },
            "h1": {
                "trend": "bullish",
                "fibonacci": {"swing_high": 115, "swing_low": 95, "retracement_62": 102.6, "retracement_79": 99.2},
                "prior_high": 115,
                "prior_low": 95,
            },
        },
    }
    rows = _technical_setup_candidates(state, parsed)
    assert len(rows) >= 3
    keys = {(x["side"], x["entry"], x["stop"], x["targets"][0]) for x in rows}
    assert len(keys) == len(rows)
    assert all(x["geometry_source"] == "OHLC_DERIVED" for x in rows)
    assert all(x["targets"] for x in rows)


def test_technical_candidates_reject_bad_geometry():
    parsed = {"technical_context": {"ohlcv": {"m5": [{"high": 101, "low": 99, "close": 100}]}}}
    state = {
        "price": {"cfd": 100},
        "technical": {
            "m5": {
                "trend": "bullish",
                "fvg": {"side": "bullish", "low": 102, "high": 103},
                "prior_high": 101,
                "prior_low": 99,
                "fibonacci": {"swing_high": 101, "swing_low": 99, "retracement_62": 99.76, "retracement_79": 99.42},
            }
        },
    }
    rows = _technical_setup_candidates(state, parsed)
    assert all(x["stop"] < x["entry"] < x["targets"][0] for x in rows if x["side"] == "LONG")


def test_per_strike_oi_effect_is_exposed_and_scores_matching_route():
    from src.multi_domain_engine import _oi_effect_for_candidate, _psych

    state = {
        "market_map": {"local_trade_max_distance": 20},
        "psychology": {
            "positioning_intent": {
                "hypotheses": [
                    {
                        "side": "CALL",
                        "strike": 3800.0,
                        "delta_oi": 150,
                        "hypothesis": "CALL_POSITIONING_VALIDATED",
                        "confidence_score": 5,
                        "read": "call build validated",
                    },
                    {
                        "side": "PUT",
                        "strike": 3740.0,
                        "delta_oi": 120,
                        "hypothesis": "PUT_SUPPORT_OR_HEDGE",
                        "confidence_score": 3,
                    },
                ]
            }
        },
    }

    score, reason, item = _oi_effect_for_candidate(state, "LONG", 3800.0)
    assert score == 5.0
    assert "OI CALL" in reason
    assert item["strike"] == 3800.0

    psych = _psych(state)
    assert psych["oi_effects"]
    assert psych["oi_effects"][0]["strike"] == 3800.0


def test_macro_regime_uses_explicit_bias_and_data_eligibility_not_status():
    from src.multi_domain_engine import _macro

    parsed = {
        "raw_series": {
            "macro_state": {
                "status": "OK",
                "macro_bias": "GOLD_SUPPORTIVE",
                "bias_eligible": True,
                "as_of": "2026-12-11",
                "data_quality": {"core_fresh": True},
                "series": {
                    "real_10y": {"direction_5obs": "DOWN"},
                    "broad_usd": {"direction_5obs": "DOWN"},
                },
            },
            "news_event": {
                "actions": [{
                    "headline": "US CPI",
                    "event_time": "2026-12-12T13:30:00Z",
                    "macro_causality": {
                        "event_kind": "CPI",
                        "surprise": {"direction": "HAWKISH", "strength": "STRONG"},
                        "policy": {"bias": "HAWKISH_PRESSURE"},
                        "gold": {"fundamental_bias": "BEARISH"},
                        "market_reaction": {"post_5m_direction": "UP", "reversal_risk": "HIGH"},
                    },
                }]
            },
        },
        "news_context": [{"relevance": "HIGH", "market_channels": ["rates", "USD"]}],
    }

    result = _macro(parsed, {})

    assert result["status"] == "OK"
    assert result["regime"] == "GOLD_SUPPORTIVE"
    assert result["bias_eligible"] is True
    assert result["event_causality"][0]["event_kind"] == "CPI"
    assert result["event_causality"][0]["policy_bias"] == "HAWKISH_PRESSURE"
    assert result["channels"] == ["rates", "USD"]


def test_macro_status_alone_cannot_be_misread_as_market_regime():
    from src.multi_domain_engine import _macro

    result = _macro(
        {"raw_series": {"macro_state": {"status": "OK", "macro_bias": "GOLD_SUPPORTIVE"}}},
        {},
    )

    assert result["status"] == "OK"
    assert result["regime"] == "UNKNOWN"
    assert result["bias_eligible"] is False


def test_market_structure_and_microstructure_are_separate_domains():
    from datetime import datetime, timezone
    from src.multi_domain_engine import _market_microstructure, _market_structure

    state = {
        "technical": {
            "h1": {"bos": "bullish_bos", "sweep": "sell_side_sweep"},
            "m5": {"choch": "bearish_choch"},
        }
    }
    parsed = {
        "product_symbol": "XAUUSDm",
        "raw_series": {
            "order_flow_source": {
                "source": "CME_TEST_FIXTURE",
                "instrument": "GC",
                "observed_at": "2026-12-12T10:00:00Z",
                "trades": [
                    {"aggressor_side": "BUY", "price": 4200.0, "size": 3},
                    {"aggressor_side": "SELL", "price": 4199.5, "size": 1},
                ],
                "book": [{
                    "bid_price": 4199.5,
                    "ask_price": 4200.0,
                    "bid_size": 10,
                    "ask_size": 5,
                }],
            }
        }
    }

    structure = _market_structure(state)
    microstructure = _market_microstructure(
        state, parsed, now=datetime(2026, 12, 12, 10, 1, tzinfo=timezone.utc)
    )

    assert "h1:bos=bullish_bos" in structure["structure_events"]
    assert "h1:sweep=sell_side_sweep" in structure["liquidity_events"]
    assert structure["interpretation"].startswith("OHLC-derived")
    assert microstructure["status"] == "AVAILABLE"
    assert microstructure["instrument_relation"] == "CROSS_MARKET_GOLD_FUTURES"
    assert microstructure["aggressor_flow"]["classification"] == "NET_AGGRESSIVE_BUYING"
    assert microstructure["order_book"]["depth_bias"] == "BID_DEPTH_HEAVY"
    assert microstructure["observed_at"] == "2026-12-12T10:00:00Z"


def test_microstructure_stays_unknown_without_real_trades_or_book():
    from src.multi_domain_engine import _market_microstructure

    result = _market_microstructure({}, {"raw_series": {}})

    assert result["status"] == "UNKNOWN"
    assert result["aggressor_flow"]["classification"] == "UNKNOWN"
    assert result["order_book"]["depth_bias"] == "UNKNOWN"
    assert any("No tick trades or order-book observations" in item for item in result["limitations"])


def test_stale_or_unattributed_order_flow_cannot_become_intraday_evidence():
    from datetime import datetime, timezone
    from src.multi_domain_engine import _market_microstructure

    now = datetime(2026, 12, 12, 10, 10, tzinfo=timezone.utc)
    parsed = {
        "product_symbol": "XAUUSDm",
        "raw_series": {
            "order_flow_source": {
                "source": "CME_TEST_FIXTURE",
                "instrument": "GC",
                "observed_at": "2026-12-12T10:00:00Z",
                "trades": [{"aggressor_side": "BUY", "price": 4200, "size": 5}],
            }
        }
    }

    stale = _market_microstructure({}, parsed, now=now)
    assert stale["status"] == "UNKNOWN"
    assert stale["availability"] == "SOURCE_STALE"
    assert stale["aggressor_flow"]["classification"] == "UNKNOWN"

    parsed["raw_series"]["order_flow_source"]["observed_at"] = "2026-12-12T10:09:00Z"
    parsed["raw_series"]["order_flow_source"].pop("source")
    unattributed = _market_microstructure({}, parsed, now=now)
    assert unattributed["status"] == "UNKNOWN"
    assert unattributed["availability"] == "SOURCE_PROVENANCE_MISSING"


def test_market_structure_price_events_do_not_create_order_flow_votes():
    from src.evidence_fusion import build_evidence_fusion
    from src.multi_domain_engine import _market_microstructure

    microstructure = _market_microstructure(
        {"technical": {"m5": {"sweep": "sell_side_sweep"}}},
        {"raw_series": {}},
    )
    result = build_evidence_fusion(
        {"raw_series": {"market_psychology": {"price_journey": {"timeframes": {"m15": {"direction": "UP"}}}}}},
        {"decision": {"structural_bias": "BULLISH"}},
        {"microstructure": microstructure},
    )

    assert microstructure["status"] == "UNKNOWN"
    assert not any(row["domain"] == "classified_trade_flow" for row in result["directional_evidence"])


def test_physical_gold_economics_is_separate_from_cftc_futures_positioning():
    from src.multi_domain_engine import _gold_market_economics

    result = _gold_market_economics({
        "raw_series": {
            "cot_state": {
                "status": "OK",
                "as_of": "2026-12-08",
                "managed_money_net": 12345,
            }
        }
    })

    assert result["status"] == "UNKNOWN"
    assert result["directional_signal"] == "NONE"
    assert result["futures_positioning_context"]["managed_money_net"] == 12345
    assert "not physical gold demand" in result["futures_positioning_context"]["note"]


def test_psychology_packet_carries_observable_events_and_non_directional_hypotheses():
    from src.multi_domain_engine import _psych

    state = {
        "flow": {"oi_change_put": 20},
        "gamma": {"net_gex": -5000},
        "technical": {"m15": {"sweep": "buy_side_sweep"}},
        "psychology": {
            "status": "VALID",
            "state": "FAILED_BREAKOUT",
            "wall_events": [{"wall": "CALL_WALL", "reaction": "REJECT_UP", "level": 4200}],
            "fresh_wall_events": [{"wall": "CALL_WALL", "reaction": "REJECT_UP", "level": 4200}],
            "wall_event_freshness_m15_bars": 3,
            "squeeze": {
                "status": "DEVELOPING",
                "direction": "UP",
                "failure": False,
                "limitations": ["Price-action proxy only."],
            },
            "dealer": {
                "regime": "NEGATIVE_GAMMA",
                "mechanism": "Potential hedge feedback if price accelerates.",
                "limitations": ["Dealer inventory is not directly observed."],
            },
            "positioning_context": {"status": "AVAILABLE", "oi_change_put": 20},
            "positioning_intent": {
                "market_game": "FAILED_BREAKOUT_TRAP",
                "strongest": {"hypothesis": "CALL_BUILD_REJECTED"},
                "hypotheses": [{"hypothesis": "CALL_BUILD_REJECTED", "strike": 4200}],
                "interpretation_contract": {"what_we_cannot_say": ["Who bought or wrote the option."]},
            },
            "players": {
                "trapped_side": "UNKNOWN",
                "call": {"read": "Call-side rejection hypothesis.", "limitations": ["No participant identity."]},
                "put": {"read": "Put-side support hypothesis."},
            },
            "wall_migration": {"status": "STABLE"},
        },
    }

    result = _psych(state)

    assert result["status"] == "VALID"
    assert result["observed_state"] == "FAILED_BREAKOUT"
    assert result["state"] == "FAILED_BREAKOUT"
    assert result["players"]["trapped_side"] == "UNKNOWN"
    assert result["recent_wall_events"][0]["reaction"] == "REJECT_UP"
    assert result["squeeze_hypothesis"]["status"] == "DEVELOPING"
    assert result["dealer_hedging_hypothesis"]["regime"] == "NEGATIVE_GAMMA"
    assert result["positioning_intent"]["market_game"] == "FAILED_BREAKOUT_TRAP"
    assert result["option_side_hypotheses"][0]["side"] == "CALL"
    assert result["option_side_hypotheses"][0]["read"] == "Call-side rejection hypothesis."
    assert result["wall_migration"]["status"] == "STABLE"
    assert result["directional_vote"] == "NONE"
    assert "do not identify participant emotion" in result["interpretation"]


def test_missing_psychology_evidence_does_not_create_behavioral_claims():
    from src.multi_domain_engine import _psych

    result = _psych({})

    assert result["status"] == "UNKNOWN"
    assert result["observed_state"] == "UNKNOWN"
    assert result["recent_wall_events"] == []
    assert result["directional_vote"] == "NONE"



def test_order_flow_packet_without_instrument_identity_is_not_usable():
    from datetime import datetime, timezone
    from src.multi_domain_engine import _market_microstructure

    parsed = {
        "raw_series": {
            "order_flow_source": {
                "source": "CME_TEST_FIXTURE",
                "observed_at": "2026-12-12T10:09:00Z",
                "trades": [{"aggressor_side": "BUY", "price": 4200, "size": 5}],
            }
        }
    }
    result = _market_microstructure(
        {}, parsed, now=datetime(2026, 12, 12, 10, 10, tzinfo=timezone.utc)
    )

    assert result["status"] == "UNKNOWN"
    assert result["availability"] == "SOURCE_INSTRUMENT_MISSING"


def test_multi_domain_psychology_distinguishes_fresh_wall_reactions_from_history():
    state = {
        "psychology": {
            "status": "VALID",
            "state": "OBSERVE",
            "wall_events": [{"time": "2026-12-12T09:00:00Z", "age_m15_bars": 20}],
            "fresh_wall_events": [{"time": "2026-12-12T12:00:00Z", "age_m15_bars": 1}],
            "wall_event_freshness_m15_bars": 3,
            "players": {},
            "positioning_intent": {},
        }
    }

    result = _psych(state)

    assert result["wall_events"][0]["age_m15_bars"] == 20
    assert result["recent_wall_events"][0]["age_m15_bars"] == 1
    assert result["wall_event_freshness_m15_bars"] == 3
