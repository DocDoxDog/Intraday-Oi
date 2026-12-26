from src.analysis_audit import audit_analysis, downgrade_execution_on_audit_failure
from src.market_state import _gamma_state, _levels


def _base_state():
    return {
        "future_price": 3790.0,
        "cfd_price": 3766.0,
        "basis_diff": 24.0,
        "price_conversion": {"basis_aligned": True},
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
                "price_journey": {"timeframes": {"m15": {"origin_close": 3740.0, "move_from_origin": 26.0, "recent_high": 3772.0, "recent_low": 3735.0}}},
                "positioning_events": [{"side": "CALL", "strike": 3771.0, "delta_oi": 100.0, "near_wall": True}],
                "dealer": {"regime": "POSITIVE_GAMMA"},
                "squeeze": {"status": "NOT_CONFIRMED", "score": 1, "direction": "MIXED"},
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
    assert levels["support_current_source"] == "PUT_WALL"
    assert levels["resistance_current_source"] == "CALL_WALL"


def test_analysis_audit_passes_coherent_payload():
    out = audit_analysis(_base_state(), _ready_ai())
    assert out["status"] == "PASS"
    assert out["issues"] == []
    assert out["coverage"]["gamma"]["covered"] is True
    assert out["coverage"]["iv"]["covered"] is True
    assert out["coverage"]["squeeze"]["covered"] is True
    assert out["coverage"]["price_journey"]["covered"] is True
    assert out["coverage"]["oi"]["covered"] is True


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


def test_audit_treats_price_above_boundary_as_breakout_state():
    parsed = _base_state()
    parsed["raw_series"]["market_state"]["levels"]["support_current"] = 3750.0
    parsed["raw_series"]["market_state"]["levels"]["resistance_current"] = 3760.0
    out = audit_analysis(parsed, _ready_ai())
    assert "PRICE_ABOVE_REACTION_RESISTANCE" in out["warnings"]
    assert "CURRENT_RESISTANCE_NOT_ABOVE_PRICE" not in out["issues"]
    assert "CURRENT_BOUNDARIES_DO_NOT_BRACKET_PRICE" not in out["issues"]


def test_audit_does_not_block_when_reaction_boundaries_are_distinct():
    parsed = _base_state()
    parsed["raw_series"]["gex"]["call_wall"] = 3770.0
    parsed["raw_series"]["gex"]["put_wall"] = 3770.0
    parsed["raw_series"]["market_state"]["gamma"]["call_wall"] = 3746.0
    parsed["raw_series"]["market_state"]["gamma"]["put_wall"] = 3746.0
    parsed["raw_series"]["market_state"]["levels"]["resistance_main"] = 3746.0
    parsed["raw_series"]["market_state"]["levels"]["support_main"] = 3746.0
    # The executable reaction boundaries remain distinct even though the
    # raw option-wall map has a collision.
    parsed["raw_series"]["market_state"]["levels"]["resistance_current"] = 3776.0
    parsed["raw_series"]["market_state"]["levels"]["support_current"] = 3740.0
    out = audit_analysis(parsed, _ready_ai())
    assert out["status"] != "BLOCKED"
    assert "LEVEL_COLLISION" not in out["issues"]



def test_audit_rejects_broken_structural_target_chain():
    parsed = _base_state()
    parsed["raw_series"]["market_state"]["levels"]["structure_up_chain"] = [3770.0, 3765.0]
    parsed["raw_series"]["market_state"]["levels"]["structure_down_chain"] = [3740.0, 3750.0]
    out = audit_analysis(parsed, _ready_ai())
    assert "UP_STRUCTURE_CHAIN_NOT_ABOVE_RESISTANCE" in out["issues"]
    assert "UP_STRUCTURE_CHAIN_NOT_MONOTONIC" in out["issues"]
    assert "DOWN_STRUCTURE_CHAIN_NOT_BELOW_SUPPORT" in out["issues"]
    assert "DOWN_STRUCTURE_CHAIN_NOT_MONOTONIC" in out["issues"]


def test_levels_keep_nearest_chain_node_when_multi_expiry_has_a_far_node():
    parsed = _base_state()
    parsed["raw_series"]["multi_expiry_gamma_zones"] = {
        "support_nodes": [3630.0],
        "resistance_nodes": [3800.0],
    }
    parsed["raw_series"]["gex"]["rows"].extend([
        {"strike": 3750.0, "net_gex": -200.0},
        {"strike": 3805.0, "net_gex": 250.0},
    ])
    levels = _levels(parsed)
    assert levels["support_current"] == 3746.0
    assert levels["gamma_wall_down_chain"][0] == 3726.0



def test_reversed_raw_walls_use_source_oi_fallback_consistently_for_audit():
    parsed = _base_state()
    parsed["raw_series"]["gex"]["call_wall"] = 3750.0
    parsed["raw_series"]["gex"]["put_wall"] = 3800.0
    parsed["raw_series"]["strike_rows"] = [
        {"strike": 3815.0, "oiCall": 1500.0, "oiPut": 100.0},
        {"strike": 3775.0, "oiCall": 100.0, "oiPut": 2000.0},
    ]
    gamma = _gamma_state(parsed, {})
    levels = _levels(parsed)
    parsed["raw_series"]["market_state"]["gamma"] = gamma
    parsed["raw_series"]["market_state"]["levels"] = levels

    assert gamma["call_wall_source"] == "OI_POSITIONING_FALLBACK"
    assert gamma["put_wall_source"] == "OI_POSITIONING_FALLBACK"
    assert levels["resistance_main"] > parsed["cfd_price"]
    assert levels["support_main"] < parsed["cfd_price"]
    assert levels["support_main"] < levels["resistance_main"]
    audit = audit_analysis(parsed, _ready_ai())
    assert "OPTION_WALLS_REVERSED" not in audit["issues"]
    assert "GAMMA_COORDINATE_MISMATCH_CALL_WALL" not in audit["issues"]
    assert "GAMMA_COORDINATE_MISMATCH_PUT_WALL" not in audit["issues"]
