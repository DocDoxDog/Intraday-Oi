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
    assert plan["primary_setup"]["route"] == "SELL_BREAKDOWN"


def test_trade_plan_can_expose_squeeze_retest_as_pending_setup():
    from src.trade_plan_engine import build_trade_execution_plan

    state = {
        "price": {"cfd": 3810},
        "technical": {
            "h4": {"trend": "bullish"},
            "h1": {"trend": "bullish"},
            "m15": {"trend": "bullish"},
            "m5": {"trend": "bullish", "atr14": 10},
        },
        "levels": {
            "support_current": 3790,
            "resistance_current": 3820,
        },
        "decision": {"structural_bias": "BULLISH"},
        "liquidity": {"gate": "SWEEP_DETECTED", "preferred_event": "SELL_SIDE_SWEEP"},
        "market_map": {
            "long_reclaim_trigger": 3820,
            "long_reclaim_stop": 3805,
            "long_reclaim_trade_targets": [3835, 3850],
            "long_support_trigger": 3790,
            "long_support_invalidation": 3780,
            "long_support_trade_targets": [3810, 3830],
            "short_rejection_trigger": 3820,
            "short_rejection_stop": 3830,
            "short_rejection_trade_targets": [3790],
            "short_breakdown_trigger": 3790,
            "short_breakdown_stop": 3800,
            "short_breakdown_trade_targets": [3775],
        },
        "action_zones": {"setups": {}},
        "order_flow": {},
        "squeeze_playbook": {
            "status": "TRIGGERED",
            "direction": "UP",
            "action": "WAIT_RETEST",
            "retest_zone": {
                "type": "FVG",
                "low": 3802,
                "high": 3807,
                "mid": 3804.5,
            },
            "invalidation": 3798,
        },
    }
    plan = build_trade_execution_plan(state)
    assert plan["squeeze_setup"]["route"] == "SQUEEZE_RETEST"
    assert plan["squeeze_setup"]["state"] == "ARMED"
    assert plan["squeeze_setup"]["execution_ready"] is False
    assert plan["squeeze_setup"]["trigger"] == 3804.5
    assert plan["squeeze_setup"]["entry_mode"] == "PENDING_RETEST"
    assert plan["squeeze_setup"]["strategy"] == "GAMMA_SQUEEZE_RETEST"


def test_canonical_bullish_bos_label_confirms_live_trade_route():
    state = _state()
    state["technical"]["m5"]["bos"] = "bullish_bos"
    p = build_trade_execution_plan(state)
    assert p["long"]["state"] == "CONFIRMED"


def test_missing_liquidity_event_fails_closed_when_gate_not_detected():
    state = _state()
    state["liquidity"] = {"gate": "SWEEP_PENDING"}
    p = build_trade_execution_plan(state)
    assert p["long"]["state"] == "WAIT_LIQUIDITY_SWEEP"
    assert p["long"]["execution_ready"] is False


def test_mixed_market_does_not_force_a_direction_in_the_middle_of_range():
    state = _state(price=4187.0)
    state["decision_framework"]["steps"]["1_market_state"]["htf_structure"] = "mixed"
    state["levels"] = {"resistance_current": 4200.0, "support_current": 4175.0}
    state["technical"]["m15"] = {"trend": "bearish", "bos": "none", "atr14": 10}
    state["technical"]["m5"] = {"trend": "bearish", "bos": "none", "atr14": 5}
    state["market_map"] = {
        "long_reclaim_trigger": 4200.0,
        "long_reclaim_stop": 4190.0,
        "long_reclaim_trade_targets": [4230.0],
        "long_support_trigger": 4175.0,
        "long_support_invalidation": 4165.0,
        "long_support_trade_targets": [4200.0],
        "short_rejection_trigger": 4200.0,
        "short_rejection_stop": 4210.0,
        "short_rejection_trade_targets": [4175.0],
        "short_breakdown_trigger": 4175.0,
        "short_breakdown_stop": 4185.0,
        "short_breakdown_trade_targets": [4145.0],
    }
    state["action_zones"] = {"setups": {}}
    state["order_flow"] = {}
    plan = build_trade_execution_plan(state)
    assert plan["preferred_setup"] == "WAIT_RANGE"
    assert plan["primary_setup"]["side"] == "WAIT"
    assert plan["trade_permission"] == "PLACE_PENDING_ORDERS"


def test_routes_expose_broker_order_type_for_pending_execution():
    state = _state(price=4190.0)
    plan = build_trade_execution_plan(state)
    assert plan["long_reclaim"]["order_type"] == "BUY_STOP"
    assert plan["long_support"]["order_type"] == "BUY_LIMIT"
    assert plan["short_rejection"]["order_type"] == "SELL_LIMIT"
    assert plan["short_breakdown"]["order_type"] == "SELL_STOP"


def test_mid_range_prepares_pending_breakout_orders_without_waiting_for_liquidity_gate():
    state = _state(price=4187.0)
    state["decision_framework"]["steps"]["1_market_state"]["htf_structure"] = "mixed"
    state["decision"] = {"structural_bias": "MIXED"}
    state["levels"] = {"resistance_current": 4200.0, "support_current": 4175.0}
    state["market_map"] = {
        "long_reclaim_trigger": 4200.0,
        "long_reclaim_stop": 4190.0,
        "long_reclaim_trade_targets": [4230.0, 4250.0, 4270.0, 4300.0],
        "short_breakdown_trigger": 4175.0,
        "short_breakdown_stop": 4185.0,
        "short_breakdown_trade_targets": [4145.0, 4120.0, 4100.0, 4080.0],
    }
    state["action_zones"] = {"setups": {}}
    state["order_flow"] = {}
    plan = build_trade_execution_plan(state)
    assert plan["trade_permission"] == "PLACE_PENDING_ORDERS"
    assert len(plan["pending_orders"]) == 2
    assert {x["order_type"] for x in plan["pending_orders"]} == {"BUY_STOP", "SELL_STOP"}
    assert all(len(x["targets"]) >= 3 for x in plan["pending_orders"])


def test_pending_plan_survives_risk_gate_warning():
    state = _state(price=4190.0)
    state["market_map"]["long_reclaim_trade_targets"] = [4205.0]
    state["market_map"]["long_reclaim_tp1"] = 4205.0
    state["market_map"]["long_reclaim_stop"] = 4175.0
    state["market_map"]["short_rejection_trade_targets"] = [4195.0]
    state["market_map"]["short_rejection_stop"] = 4205.0
    state["order_flow"] = {}
    plan = build_trade_execution_plan(state)
    # Geometry remains visible as research context, but a blocked Risk Gate may
    # not enter the published pending-order set.
    assert plan["long_reclaim"]["pending_order_ready"] is False
    assert plan["long_reclaim"]["pending_plan_ready"] is True
    assert plan["long_reclaim"]["risk_plan_status"] == "WARNING"
    assert not any(order["route"] == "BUY_BREAKOUT" for order in plan["pending_orders"])
    assert plan["trade_permission"] == "WAIT_RISK"


def test_pending_order_types_map_to_route_intent():
    state = _state(price=4190.0)
    plan = build_trade_execution_plan(state)
    assert len(plan["pending_orders"]) == 1
    order = plan["pending_orders"][0]
    assert order["route"] == "BUY_BREAKOUT"
    assert order["order_type"] == "BUY_STOP"


def test_validate_pending_orders_rejects_incoherent_geometry_and_orders_targets():
    from src.trade_plan_engine import validate_pending_orders

    good_long = {"role": "PRIMARY", "side": "LONG", "route": "BUY_BREAKOUT", "order_type": "BUY_STOP",
                 "entry": 100.0, "stop": 95.0, "targets": [120.0, 110.0, 90.0, 110.0, None], "rr": [9, 9, 9]}
    wrong_stop = {"role": "ALTERNATIVE", "side": "SHORT", "entry": 100.0, "stop": 95.0, "targets": [90.0]}
    wrong_targets = {"role": "ALTERNATIVE", "side": "SHORT", "entry": 100.0, "stop": 105.0, "targets": [101.0, 100.0]}
    no_side = {"side": "", "entry": 1, "stop": 0, "targets": [2]}
    missing = {"side": "LONG", "entry": None, "stop": 1.0, "targets": [2.0]}

    valid, rejected = validate_pending_orders([good_long, wrong_stop, wrong_targets, no_side, missing])

    assert len(valid) == 1
    order = valid[0]
    assert order["targets"] == [110.0, 120.0]            # reward side only, nearest first, deduped
    assert order["rr"] == [2.0, 4.0]                      # recomputed, not trusted from input
    assert [r["reason"] for r in rejected] == [
        "STOP_ON_WRONG_SIDE_OF_ENTRY", "NO_TARGET_ON_REWARD_SIDE", "UNKNOWN_SIDE", "MISSING_ENTRY_OR_STOP",
    ]
    assert good_long["targets"][0] == 120.0               # input is not mutated


def test_validate_pending_orders_short_side_orders_targets_nearest_first():
    from src.trade_plan_engine import validate_pending_orders

    order = {"role": "PRIMARY", "side": "SHORT", "entry": 100.0, "stop": 104.0, "targets": [80.0, 96.0, 90.0]}
    valid, rejected = validate_pending_orders([order])
    assert not rejected
    assert valid[0]["targets"] == [96.0, 90.0, 80.0]
    assert valid[0]["rr"] == [1.0, 2.5, 5.0]


def test_non_range_does_not_publish_opposite_pending_contingency():
    state = _state(price=4190.0)
    plan = build_trade_execution_plan(state)

    assert plan["preferred_setup"] == "BUY_BREAKOUT"
    assert len(plan["pending_orders"]) == 1
    assert plan["pending_orders"][0]["route"] == "BUY_BREAKOUT"
    assert plan["pending_orders"][0]["role"] == "PRIMARY"
    assert plan["alternative_setup"]["route"] == "SELL_REJECTION"
    assert plan["publication_reason"] == "PRIMARY_SELECTED_SINGLE_DIRECTION"


def test_transition_boundary_prefers_risk_qualified_side_instead_of_dual_plan():
    state = _state(price=4200.0)
    state["decision_framework"]["steps"]["1_market_state"]["htf_structure"] = "mixed"
    state["decision"] = {"structural_bias": "MIXED"}
    state["technical"]["m15"] = {"trend": "bullish", "bos": "none", "momentum_5": 0}
    state["technical"]["m5"] = {"trend": "bullish", "bos": "none", "momentum_5": 0}

    # Override both canonical arrays and legacy scalar TP fields because the
    # engine intentionally accepts either source format.
    state["market_map"]["long_reclaim_trade_targets"] = [4205.0]
    state["market_map"]["long_reclaim_tp1"] = 4205.0
    state["market_map"]["long_reclaim_stop"] = 4175.0

    state["market_map"]["short_rejection_trade_targets"] = [4140.0]
    state["market_map"]["short_rejection_tp1"] = 4140.0
    state["market_map"]["short_rejection_stop"] = 4205.0
    state["order_flow"] = {}

    plan = build_trade_execution_plan(state)

    assert plan["structural_bias"] == "MIXED"
    assert plan["publication_reason"] == "ALTERNATIVE_SELECTED_AFTER_PRIMARY_RISK_FAILURE"
    assert plan["primary_setup"]["route"] == "SELL_REJECTION"
    assert len(plan["pending_orders"]) == 1
    order = plan["pending_orders"][0]
    assert order["route"] == "SELL_REJECTION"
    assert order["order_type"] == "SELL_LIMIT"
    assert order["role"] == "PRIMARY"
    assert order["risk_status"] == "PASS"
    assert plan["alternative_setup"]["route"] == "BUY_BREAKOUT"
    assert plan["trade_permission"] == "PLACE_PENDING_ORDERS"


def test_clear_structure_never_flips_direction_for_risk_only():
    state = _state(price=4200.0)
    state["market_map"]["long_reclaim_trade_targets"] = [4205.0]
    state["market_map"]["long_reclaim_stop"] = 4175.0
    state["market_map"]["short_rejection_trade_targets"] = [4190.0]
    state["market_map"]["short_rejection_stop"] = 4205.0

    plan = build_trade_execution_plan(state)

    assert plan["structural_bias"] == "BULLISH"
    assert plan["primary_setup"]["route"] == "BUY_BREAKOUT"
    assert plan["pending_orders"] == []
    assert plan["publication_reason"] == "PRIMARY_SELECTED_SINGLE_DIRECTION"
    assert plan["trade_permission"] == "WAIT_RISK"


def test_wait_range_keeps_two_opposite_boundaries_as_oco():
    state = _state(price=4187.0)
    state["decision_framework"]["steps"]["1_market_state"]["htf_structure"] = "mixed"
    state["decision"] = {"structural_bias": "MIXED"}
    state["levels"] = {"resistance_current": 4200.0, "support_current": 4175.0}
    state["market_map"] = {
        "long_reclaim_trigger": 4200.0,
        "long_reclaim_stop": 4190.0,
        "long_reclaim_trade_targets": [4230.0, 4250.0, 4270.0],
        "short_breakdown_trigger": 4175.0,
        "short_breakdown_stop": 4185.0,
        "short_breakdown_trade_targets": [4145.0, 4120.0, 4100.0],
    }
    state["action_zones"] = {"setups": {}}
    state["order_flow"] = {}

    plan = build_trade_execution_plan(state)

    assert plan["publication_reason"] == "RANGE_OCO_TWO_BOUNDARIES"
    assert len(plan["pending_orders"]) == 2
    assert {x["order_type"] for x in plan["pending_orders"]} == {"BUY_STOP", "SELL_STOP"}


def test_pending_plan_survives_risk_gate_warning_without_publishing_contingency():
    state = _state(price=4190.0)
    state["market_map"]["long_reclaim_trade_targets"] = [4205.0]
    state["market_map"]["long_reclaim_tp1"] = 4205.0
    state["market_map"]["long_reclaim_stop"] = 4175.0
    state["market_map"]["short_rejection_trade_targets"] = [4199.0]
    state["market_map"]["short_rejection_stop"] = 4205.0
    state["order_flow"] = {}

    plan = build_trade_execution_plan(state)

    assert plan["long_reclaim"]["pending_order_ready"] is False
    assert plan["long_reclaim"]["pending_plan_ready"] is True
    assert plan["long_reclaim"]["risk_plan_status"] == "WARNING"
    assert plan["pending_orders"] == []
    assert plan["trade_permission"] == "WAIT_RISK"



def test_pending_publication_contract_keeps_one_direction_outside_range():
    from src.trade_plan_engine import _enforce_pending_publication_contract

    orders = [
        {"route": "BUY_BREAKOUT", "side": "LONG", "role": "PRIMARY"},
        {"route": "SELL_REJECTION", "side": "SHORT", "role": "ALTERNATIVE"},
    ]

    kept, rejected = _enforce_pending_publication_contract(
        orders,
        wait_range=False,
        primary_route="BUY_BREAKOUT",
    )

    assert kept == [orders[0]]
    assert rejected[0]["reason"] == "MULTIPLE_DIRECTIONAL_PENDING_ORDERS"


def test_pending_publication_contract_allows_range_oco():
    from src.trade_plan_engine import _enforce_pending_publication_contract

    orders = [
        {"route": "BUY_BREAKOUT", "side": "LONG"},
        {"route": "SELL_BREAKDOWN", "side": "SHORT"},
    ]

    kept, rejected = _enforce_pending_publication_contract(
        orders,
        wait_range=True,
        primary_route="WAIT_RANGE",
    )

    assert kept == orders
    assert rejected == []


def test_rr_qualified_tp1_skips_nearest_sub_one_r_strike():
    state = _state(price=4190.0)
    state["market_map"]["long_reclaim_tp1"] = 4205.0
    state["market_map"]["long_reclaim_tp2"] = 4210.0
    state["market_map"]["long_reclaim_tp3"] = 4220.0
    state["market_map"]["long_reclaim_stop"] = 4194.5
    plan = build_trade_execution_plan(state)
    setup = plan["long_reclaim"]
    assert setup["source_targets"][:3] == [4205.0, 4210.0, 4220.0]
    assert setup["targets"][0] == 4210.0
    assert setup["rejected_targets"] == [4205.0]
    assert setup["rr"][0] >= 1.0
    assert setup["pending_order_ready"] is True


def test_range_breakout_uses_in_box_stop_and_skips_sub_one_r_tp1():
    state = _state(price=3757.0)
    state["decision_framework"]["steps"]["1_market_state"]["htf_structure"] = "mixed"
    state["decision"] = {"structural_bias": "MIXED"}
    state["levels"] = {"resistance_current": 3764.9, "support_current": 3749.9}
    state["technical"]["m5"] = {"trend": "bullish", "bos": "none", "momentum_5": 0, "atr14": 5.0}
    state["market_map"] = {
        "long_reclaim_trigger": 3764.9,
        "long_reclaim_stop": 3759.9,
        "long_reclaim_trade_targets": [3769.9, 3774.9],
        "short_breakdown_trigger": 3749.9,
        "short_breakdown_stop": 3754.9,
        "short_breakdown_trade_targets": [3744.9, 3739.9],
    }
    state["action_zones"] = {"setups": {}}
    state["order_flow"] = {}
    plan = build_trade_execution_plan(state)
    buy = next(order for order in plan["pending_orders"] if order["order_type"] == "BUY_STOP")
    assert buy["stop"] == 3757.4
    assert buy["targets"][0] == 3774.9
    assert buy["rr"][0] >= 1.0
    assert buy["stop"] > 3749.9

def test_risk_failed_route_cannot_fallback_into_a_new_executable_target_map():
    state = _state(price=4190.0)
    state["levels"]["resistance_far"] = 4250.0
    state["market_map"]["long_reclaim_tp1"] = 4205.0
    state["market_map"]["long_reclaim_tp2"] = None
    state["market_map"]["long_reclaim_tp3"] = None
    state["market_map"]["long_reclaim_stop"] = 4175.0

    plan = build_trade_execution_plan(state)

    assert plan["long_reclaim"]["pending_plan_ready"] is True
    assert plan["long_reclaim"]["pending_order_ready"] is False
    assert plan["long_reclaim"]["risk_plan_status"] == "WARNING"
    assert plan["pending_orders"] == []
    assert plan["trade_permission"] == "WAIT_RISK"

