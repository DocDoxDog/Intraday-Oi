from src.agentic_research import build_agentic_research, build_evidence_packet, evaluate_scenarios
from src.research_registry import is_allowed, is_forbidden, tools_for


def _parsed():
    return {
        "observed_at": "2026-12-04T10:00:00+00:00",
        "future_price": 3662.0,
        "cfd_price": 3655.5,
        "basis_diff": 6.5,
        "dte": 3,
        "vol": 18.4,
        "news_context": [],
        "raw_series": {
            "market_state": {
                "gamma": {
                    "net_gex": -18_000_000,
                    "call_wall": 3670.0,
                    "put_wall": 3630.0,
                    "gamma_flip": 3658.0,
                },
                "flow": {
                    "oi_put": 1200,
                    "oi_call": 1000,
                    "oi_change_put": 80,
                    "oi_change_call": 130,
                    "churn": 2.1,
                    "net_delta_exposure": -50_000,
                },
                "volatility": {
                    "iv": 18.4,
                    "skew": 1.2,
                    "iv_change_1h": 0.4,
                },
                "technical": {
                    "h1": {"trend": "bullish"},
                    "m15": {"trend": "bullish"},
                    "m5": {"trend": "bullish"},
                },
                "decision": {
                    "structural_bias": "BULLISH",
                    "tactical_direction": "BULLISH",
                    "regime": "TREND_UP",
                },
                "liquidity": {
                    "preferred_event": "SELL_SIDE_SWEEP",
                    "gate": "WAIT_SWEEP",
                },
                "quant": {
                    "timeframes": {
                        "m15": {"return_zscore": 2.7, "atr_percentile": 96}
                    }
                },
                "macro": {"macro_bias": "GOLD_SUPPORTIVE"},
            }
        },
    }


def _execution():
    return {
        "primary_setup": {
            "route": "BUY_BREAKOUT",
            "side": "LONG",
            "state": "CONFIRMED",
            "trigger": 3670.0,
            "stop": 3658.0,
            "targets": [3690.0],
            "execution_ready": True,
            "risk": {"status": "PASS"},
            "risk_blocked": False,
            "rr": [1.67],
        }
    }


def test_evidence_packet_is_source_bounded_and_stable():
    parsed = _parsed()
    first = build_evidence_packet(parsed, execution_plan=_execution())
    second = build_evidence_packet(parsed, execution_plan=_execution())
    assert first["packet_id"] == second["packet_id"]
    assert first["gamma"]["net_gex"] == -18_000_000
    assert first["flow"]["oi_change_call"] == 130


def test_agentic_research_defaults_to_shadow_and_no_live_permission():
    result = build_agentic_research(parsed=_parsed(), execution_plan=_execution())
    assert result["mode"] == "SHADOW_ONLY"
    assert result["evaluator"]["live_permission"] == "DISABLED"
    assert result["evaluator"]["decision"] == "APPROVE_SHADOW"
    assert result["summary"]["signal_count"] >= 5
    assert len(result["scenario_tree"]) >= 3


def test_runtime_gate_can_turn_candidate_into_reject():
    result = build_agentic_research(
        parsed=_parsed(),
        execution_plan=_execution(),
        runtime_quality={"delivery_allowed": False, "status": "BLOCKED"},
    )
    assert result["evaluator"]["decision"] == "REJECT"
    assert "runtime_quality_blocked" in result["evaluator"]["reasons"]


def test_tool_registry_is_role_scoped_and_no_execution_override_exists():
    assert is_allowed("analyst", "read_edge_registry")
    assert not is_allowed("analyst", "place_live_order")
    assert "read_risk_gate" in tools_for("executor")
    assert is_forbidden("calculate_gex_from_raw_chain")
    assert is_forbidden("override_risk_gate")


def test_evaluator_requires_rr_and_geometry():
    packet = build_evidence_packet(_parsed(), execution_plan={"primary_setup": {}})
    result = evaluate_scenarios(packet, [], [])
    assert result["decision"] == "SEND_BACK"
    assert "execution_geometry_incomplete" in result["reasons"]
