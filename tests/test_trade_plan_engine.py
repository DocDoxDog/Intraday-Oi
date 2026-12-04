from src.trade_plan_engine import build_trade_execution_plan


def _state(price=4210.0):
    return {
        "price": {"cfd": price},
        "levels": {"resistance_current": 4200.0, "support_current": 4175.0,
                   "resistance_main": 4200.0, "support_main": 4175.0},
        "market_map": {"R1": 4230.0, "R2": 4250.0, "R3": 4270.0,
                       "S1": 4160.0, "S2": 4140.0, "S3": 4120.0,
                       "long_trigger": 4200.0, "short_trigger": 4175.0,
                       "long_invalidation": 4175.0, "short_invalidation": 4200.0,
                       "long_reclaim_trigger": 4200.0, "long_reclaim_stop": 4175.0,
                       "long_reclaim_tp1": 4230.0,
                       "long_support_trigger": 4175.0, "long_support_invalidation": 4140.0,
                       "long_support_tp1": 4230.0,
                       "short_rejection_trigger": 4200.0, "short_rejection_stop": 4205.0,
                       "short_rejection_tp1": 4160.0,
                       "short_breakdown_trigger": 4175.0, "short_breakdown_stop": 4180.0,
                       "short_breakdown_tp1": 4160.0,
                       "long_trade_targets": [4230.0],
                       "short_trade_targets": [4160.0]},
        "decision_framework": {"steps": {"1_market_state": {"htf_structure": "bullish"}}},
        "technical": {
            "m15": {"trend": "bullish", "bos": "bullish", "momentum_5": 1},
            "m5": {"trend": "bullish", "bos": "bullish", "momentum_5": 1},
        },
    }


def test_long_becomes_confirmed_only_after_all_conditions():
    p = build_trade_execution_plan(_state())
    assert p["long"]["state"] == "CONFIRMED"
    assert p["state"] == "CONFIRMED"
    assert p["long"]["rr"][0] == 1.2


def test_touch_without_confirmation_stays_triggered():
    s = _state(price=4200.0)
    s["technical"]["m5"]["bos"] = None
    p = build_trade_execution_plan(s)
    assert p["long"]["state"] == "TRIGGERED_WAIT_CONFIRMATION"
    assert p["state"] == "TRIGGERED"


def test_below_trigger_is_armed():
    p = build_trade_execution_plan(_state(price=4190.0))
    assert p["long"]["state"] == "ARMED"


def test_structural_key_levels_are_not_automatic_trade_targets():
    state = _state(price=4140.0)
    state["levels"] = {
        "resistance_current": 4141.33,
        "support_current": 4076.33,
        "resistance_main": 4141.33,
        "support_main": 4076.33,
    }
    state["market_map"] = {
        "R1": 4146.33, "R2": 4161.33, "R3": 4176.33,
        "S1": None, "S2": None, "S3": None,
        "long_trade_targets": [],
        "short_trade_targets": [],
    }
    p = build_trade_execution_plan(state)
    assert p["long"]["targets"] == []
    assert p["long"]["rr"] == []
    # No route-specific trigger was supplied, so the v3 engine must fail closed.
    assert p["long"]["state"] == "DATA_INSUFFICIENT"



def test_execution_waits_for_preferred_liquidity_sweep():
    state = _state(price=4200.0)
    state["decision_framework"]["steps"]["1_market_state"]["htf_structure"] = "bearish"
    state["technical"]["m15"]["trend"] = "bearish"
    state["technical"]["m5"]["trend"] = "bearish"
    state["liquidity"] = {
        "preferred_event": "BUY_SIDE_SWEEP",
        "gate": "SWEEP_PENDING",
    }
    plan = build_trade_execution_plan(state)
    assert plan["short_rejection"]["state"] == "WAIT_LIQUIDITY_SWEEP"
    assert plan["short_rejection"]["execution_ready"] is False

def test_location_breach_switches_primary_route_even_when_htf_is_bullish():
    state = _state(price=4160.0)
    plan = build_trade_execution_plan(state)
    assert plan["route_bias"] == "BEARISH_TACTICAL_BREACH"
    assert plan["primary_setup"]["side"] == "SHORT"
    assert plan["primary_setup"]["route"] == "SHORT_BREAKDOWN"
