from src.decision_object import build_decision_object
from src.market_analyst_v4 import build_v4_scenarios, render_v4_bundle


def _parsed(*, truth="FRESH", cfd=4142.0):
    market_state = {
        "range": {"low": 4136.0, "high": 4146.0},
        "levels": {
            "support_current": 4136.0,
            "resistance_current": 4146.0,
            "support_deep": 4130.0,
            "resistance_far": 4195.0,
        },
        "gamma": {
            "net_gex": -27_000_000,
            "gamma_mean": 4140.0,
            "positive_gamma_zone": 4160.0,
            "negative_gamma_zone": 4100.0,
            "call_wall": 4180.0,
            "put_wall": 4080.0,
        },
        "data_health": {"status": "OK"},
        "analysis_audit": {"status": "PASS"},
        "decision_framework": {
            "steps": {"1_market_state": {"htf_structure": "bullish"}}
        },
        "technical": {
            "h4": {"trend": "bullish", "swing_low": 4130.0},
            "h1": {"trend": "bullish", "swing_low": 4130.0},
            "m15": {"trend": "bullish"},
            "m5": {"trend": "bullish", "bos": "bullish"},
        },
        "market_map": {
            "long_trigger": 4141.0,
            "short_trigger": 4076.0,
            "long_invalidation": 4130.0,
            "short_invalidation": 4195.0,
            "structural_resistance_nodes": [4146.0, 4161.0, 4176.0],
            "structural_support_nodes": [4060.0, 4040.0],
            "call_wall": 4180.0,
            "put_wall": 4080.0,
            "pivot": 4140.0,
            "source": "QUIKSTRIKE_GEX_STRIKES_NORMALIZED_TO_CFD",
            "roles": {"long_trigger": "CALL_WALL_RECLAIM", "short_trigger": "PUT_WALL_BREAKDOWN"},
        },
    }
    if truth != "FRESH":
        market_state["data_truth"] = truth
    return {
        "observed_at": "2026-12-14T00:45:00+00:00",
        "cfd_price": cfd,
        "future_price": cfd + 14.64,
        "basis_diff": 14.64,
        "vol": 21.69,
        "dte": 0.99,
        "delivery_price_snapshot": {
            "price": 4139.50,
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-14T00:44:30+00:00",
            "received_at": "2026-12-14T00:44:35+00:00",
            "snapshot_id": "snap-fresh-001",
            "quality_status": "FRESH",
        },
        "raw_series": {
            "data_truth": truth,
            "market_state": market_state,
            "canonical_execution_plan": {
                "state": "CONFIRMED",
                "trade_permission": "ENTER_CONDITION_SATISFIED",
                "risk_status": "PASS",
                "primary_setup": {
                    "side": "LONG",
                    "order_type": "BUY_STOP",
                    "trade_permission": "ENTER_CONDITION_SATISFIED",
                    "risk_status": "PASS",
                    "execution_ready": True,
                },
            },
        },
        "news_context": [],
    }


def test_v4_bundle_is_three_cards_and_does_not_emit_legacy_sections():
    parsed = _parsed()
    decision = build_decision_object(parsed, {})
    read, market_map, scenario = render_v4_bundle(parsed, {}, decision)

    assert "MARKET READ · V4" in read
    assert "MARKET MAP · V4" in market_map
    assert "SCENARIO / TRADE PLAN · V4" in scenario
    assert "Expectation:" in read
    assert "STRUCTURAL RESISTANCE" in market_map
    assert "GAMMA CONTEXT — NOT EXECUTION TARGETS" in market_map
    assert "LONG SCENARIO" in scenario and "SHORT SCENARIO" in scenario
    assert "Executive Thesis" not in read
    assert "Derivatives and Volatility Microstructure Analysis" not in read
    assert "Entry:" not in scenario and "SL:" not in scenario and "TP1:" not in scenario


def test_v4_scenario_requires_all_gates_before_entry_permission():
    parsed = _parsed()
    decision = build_decision_object(parsed, {})
    result = build_v4_scenarios(parsed, {}, decision)
    long = result["scenarios"]["long"]

    assert long["status"] == "CONFIRMED"
    assert long["execution_eligible"] is True
    assert long["risk_gate"]["entry_permitted"] is True
    assert long["risk_gate"]["reason"] == "ALL_GATES_PASSED"


def test_v4_stale_reference_blocks_entry_even_when_structure_is_confirmed():
    parsed = _parsed()
    parsed["delivery_price_snapshot"]["quality_status"] = "STALE"
    decision = build_decision_object(parsed, {})
    result = build_v4_scenarios(parsed, {}, decision)
    long = result["scenarios"]["long"]

    assert long["status"] == "CONFIRMED"
    assert long["risk_gate"]["source_quality_ok"] is False
    assert long["risk_gate"]["entry_permitted"] is False


def test_v4_invalidated_scenario_does_not_remain_armed():
    parsed = _parsed(cfd=4125.0)
    result = build_v4_scenarios(parsed, {}, build_decision_object(parsed, {}))

    assert result["scenarios"]["long"]["status"] == "INVALIDATED"
