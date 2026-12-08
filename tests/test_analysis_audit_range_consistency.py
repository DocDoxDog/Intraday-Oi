from src.analysis_audit import audit_analysis


def _parsed():
    return {
        "cfd_price": 3780.0,
        "raw_series": {
            "market_state": {
                "levels": {"support_current": 3770.0, "resistance_current": 3790.0},
                "gamma": {"net_gex": 50_000_000},
                "technical": {"m5": {"atr14": 10}},
                "decision_framework": {"steps": {"1_market_state": {"htf_structure": "mixed"}}},
                "flow": {"oi_change_put": 100, "oi_change_call": 200},
                "volatility": {"iv": 30},
            },
            "market_psychology": {
                "dealer": {"regime": "POSITIVE_GAMMA"},
                "squeeze": {"status": "NOT_CONFIRMED", "direction": "MIXED"},
                "evidence_contract": {"not_observable": ["aggressor side is not observable from OI"]},
            },
        },
    }


def test_audit_blocks_directional_primary_in_mixed_midrange():
    ai = {
        "trade_plan": {
            "direction": "SELL",
            "execution_plan": {
                "preferred_setup": "SELL_REJECTION",
                "primary_setup": {"route": "SELL_REJECTION", "side": "SHORT"},
                "pending_orders": [{"route": "SELL_REJECTION", "entry": 3790, "stop": 3800}],
            },
            "base_case": "range",
            "alternative_case": "break",
        }
    }
    audit = audit_analysis(_parsed(), ai)
    assert audit["status"] == "BLOCKED"
    assert "MIXED_MIDRANGE_PRIMARY_DIRECTION" in audit["issues"]


def test_audit_accepts_wait_range_in_mixed_midrange():
    ai = {
        "trade_plan": {
            "direction": "WAIT",
            "execution_plan": {
                "preferred_setup": "WAIT_RANGE",
                "primary_setup": {"route": "WAIT_RANGE", "side": "WAIT"},
                "pending_orders": [{"route": "BUY_SUPPORT", "entry": 3770, "stop": 3760}],
            },
        }
    }
    audit = audit_analysis(_parsed(), ai)
    assert "MIXED_MIDRANGE_PRIMARY_DIRECTION" not in audit["issues"]
