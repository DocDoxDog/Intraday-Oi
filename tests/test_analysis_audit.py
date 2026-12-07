from src.analysis_audit import audit_analysis, downgrade_execution_on_audit_failure
from src.market_state import _levels


def _base_state():
    return {
        "future_price": 3790.0,
        "cfd_price": 3766.0,
        "basis_diff": 24.0,
        "news_context": [{"headline": "test", "relevance": "MEDIUM"}],
        "raw_series": {
            "gex": {
                "call_wall": 3795.0,
                "put_wall": 3770.0,
                "rows": [
                    {"strike": 3810.0, "net_gex": 100.0},
                    {"strike": 3740.0, "net_gex": -100.0},
                ],
            },
            "market_state": {
                "gamma": {
                    "net_gex": 1_000_000.0,
                    "call_wall": 3771.0,
                    "put_wall": 3746.0,
                    "gamma_flip": 3760.0,
                },
                "volatility": {"iv": 22.3, "skew": 1.2},
                "flow": {"delta_oi_put": 556.0, "delta_oi_call": 587.0},
                "technical": {
                    "h4": {"trend": "mixed"},
                    "h1": {"trend": "bullish"},
                    "m15": {"trend": "bullish", "bos": "bullish_bos", "sweep": "sell_side_sweep"},
                    "m5": {"trend": "bullish", "bos": "bullish_bos", "sweep": "none"},
                },
                "liquidity": {"preferred_event": "SELL_SIDE_SWEEP", "gate": "WAITING"},
                "dex": {"net_dex": 12000000.0},
                "levels": {
                    "version": "levels-v2",
                    "resistance_current": 3771.0,
                    "support_current": 3746.0,
                    "resistance_main": 3771.0,
                    "support_main": 3746.0,
                    "level_collision": False,
                },
            },
            "market_psychology": {
                "dealer": {"regime": "POSITIVE_GAMMA"},
                "squeeze": {"status": "NOT_CONFIRMED", "score": 1, "direction": "MIXED"},
                "price_journey": {"timeframes": {"m15": {"origin_close": 3740.0, "move_from_origin": 26.0}}},
                "positioning_events": [{"side": "CALL", "strike": 3771.0, "delta_oi": 100.0}],
                "wall_events": [
                    {"time": "2026-12-07T01:00:00Z", "wall": "PUT_WALL", "reaction": "REJECT_DOWN"},
                    {"time": "2026-12-07T02:00:00Z", "wall": "CALL_WALL", "reaction": "REJECT_UP"},
                ],
                "players": {
                    "call": {"limitations": ["OI change alone does not identify aggressor side"]},
                    "put": {"limitations": ["OI change alone does not identify aggressor side"]},
                },
                "evidence_contract": {
                    "not_observable": [
                        "actual dealer inventory",
                        "customer identity",
                        "option aggressor side when quote/trade initiation is absent",
                    ]
                },
            },
            "runtime_quality": {"status": "PASS"},
        },
    }


def _ready_ai():
    return {
        "analysis_status": "DEVELOPING",
        "base_case": "bull",
        "alternative_case": "bear",
        "trade_plan": {
            "direction": "BULLISH",
            "execution_plan": {
                "trade_permission": "ENTER_CONDITION_SATISFIED",
                "primary_setup": {
                    "side": "LONG",
                    "trigger": 3771.0,
                    "stop": 3760.0,
                    "targets": [3786.0],
                    "execution_ready": True,
                },
            },
        },
    }


def test_levels_use_distinct_current_boundaries():
    parsed = _base_state()
    levels = _levels(parsed)
    assert levels["resistance_current"] == 3771.0
    assert levels["support_current"] == 3746.0
    assert levels["support_current"] < parsed["cfd_price"] < levels["resistance_current"]


def test_analysis_audit_passes_coherent_payload():
    out = audit_analysis(_base_state(), _ready_ai())
    assert out["status"] == "PASS"
    assert out["issues"] == []


def test_level_collision_blocks_execution_authority():
    parsed = _base_state()
    parsed["raw_series"]["market_state"]["levels"]["resistance_current"] = 3766.0
    parsed["raw_series"]["market_state"]["levels"]["support_current"] = 3766.0
    parsed["raw_series"]["market_state"]["levels"]["level_collision"] = True

    out = audit_analysis(parsed, _ready_ai())
    assert out["status"] == "BLOCKED"
    assert "LEVEL_COLLISION" in out["issues"]

    downgraded = downgrade_execution_on_audit_failure(_ready_ai(), out)
    execution = downgraded["trade_plan"]["execution_plan"]
    assert execution["trade_permission"] == "HOLD_ANALYSIS_CONFLICT"
    assert execution["primary_setup"]["execution_ready"] is False
    assert downgraded["analysis_status"] == "DATA_CONFLICT"


def test_unmatched_gamma_regime_is_caught():
    parsed = _base_state()
    parsed["raw_series"]["market_psychology"]["dealer"]["regime"] = "NEGATIVE_GAMMA"
    out = audit_analysis(parsed, _ready_ai())
    assert "PSYCHOLOGY_DEALER_GAMMA_MISMATCH" in out["issues"]
