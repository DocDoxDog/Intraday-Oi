"""Regression tests for the Gold Market Intelligence v1 engines."""
from src.auction import build_auction_profile
from src.order_flow import build_order_flow_context
from src.risk_engine import evaluate_setup_risk
from src.regime_engine import build_market_regime
from src.action_zone_engine import build_action_zones
from src.confirmation_engine import confirm_setup

def candles():
    return [
        {"datetime":"2026-10-07T01:00:00Z","open":4200,"high":4204,"low":4198,"close":4202,"volume":100},
        {"datetime":"2026-10-07T01:05:00Z","open":4202,"high":4205,"low":4200,"close":4204,"volume":200},
        {"datetime":"2026-10-07T01:10:00Z","open":4204,"high":4206,"low":4201,"close":4203,"volume":150},
        {"datetime":"2026-10-07T01:15:00Z","open":4203,"high":4204,"low":4199,"close":4200,"volume":250},
    ]

def base_state():
    return {
        "price":{"cfd":4200.0},
        "technical":{
            "h4":{"trend":"bearish"},
            "h1":{"trend":"bearish"},
            "m15":{"trend":"bearish"},
            "m5":{"trend":"bearish","bos":"bearish_bos","close":4199,"previous_close":4201,
                   "atr14":4.0,"sweep":"none"},
        },
        "levels":{"resistance_main":4210.0,"support_main":4190.0,
                  "resistance_current":4210.0,"support_current":4190.0},
        "market_map":{"long_trigger":4210.0,"short_trigger":4190.0,
                      "long_support_trigger":4190.0,
                      "long_invalidation":4205.0,"short_invalidation":4215.0},
        "auction":{"status":"OK","mode":"BAR_PROXY","bin_size":0.5,"poc":4200.0},
        "news":[],
        "order_flow":{"status":"UNKNOWN"},
    }

def test_auction_profile_is_bar_proxy_and_has_value_area():
    result = build_auction_profile(candles(), bin_size=0.5)
    assert result["status"] == "OK"
    assert result["mode"] == "BAR_PROXY"
    assert result["approximation"] == "CALENDAR_DAY_APPROX"
    assert result["poc"] is not None
    assert result["vah"] >= result["val"]

def test_order_flow_stays_unknown_without_source():
    result = build_order_flow_context()
    assert result["status"] == "UNKNOWN"
    assert result["availability"] == "NOT_PROVIDED"

def test_order_flow_classifies_explicit_aggressor_side():
    result = build_order_flow_context(
        trades=[
            {"aggressor_side":"BUY","price":4200,"size":3},
            {"aggressor_side":"SELL","price":4199.5,"size":1},
        ]
    )
    assert result["status"] == "OK"
    assert result["aggression"]["buy"] == 3
    assert result["aggression"]["sell"] == 1
    assert result["aggression"]["delta"] == 2

def test_risk_gate_rejects_stop_that_is_too_far_for_atr():
    result = evaluate_setup_risk(
        "LONG", 4200, 4180, [4220], atr=5.0, max_stop_atr=3.0
    )
    assert result["status"] == "NO_TRADE"
    assert result["reason"] == "STOP_TOO_FAR"

def test_risk_gate_rejects_missing_or_sub_1r_target():
    result = evaluate_setup_risk("LONG", 4200, 4195, [4204])
    assert result["status"] == "NO_TRADE"
    assert result["reason"] == "RR_BELOW_MIN"

def test_regime_is_trend_when_higher_timeframes_align():
    state = base_state()
    state["technical"]["h4"]["trend"] = "bullish"
    state["technical"]["h1"]["trend"] = "bullish"
    state["technical"]["m15"]["trend"] = "bullish"
    result = build_market_regime(state)
    assert result["regime"] == "TREND"
    assert result["bias"] == "BULLISH"

def test_action_zone_does_not_trigger_from_price_touch_alone():
    state = base_state()
    state["price"]["cfd"] = 4210.0
    state["technical"]["m5"]["bos"] = "none"
    result = build_action_zones(state)
    setup = result["setups"]["breakout_retest_long"]
    assert setup["state"] == "IN_ZONE"

def test_action_zone_can_detect_break_and_retest_proxy():
    state = base_state()
    state["technical"]["h4"]["trend"] = "bullish"
    state["technical"]["h1"]["trend"] = "bullish"
    state["technical"]["m15"]["trend"] = "bullish"
    state["technical"]["m5"].update({
        "trend":"bullish","bos":"bullish_bos","previous_close":4209.5,"close":4211.0
    })
    state["price"]["cfd"] = 4211.0
    result = build_action_zones(state)
    setup = result["setups"]["breakout_retest_long"]
    assert setup["state"] == "TRIGGERED"

def test_confirmation_requires_zone_event_and_lower_timeframe_structure():
    state = base_state()
    setup = {
        "setup_type":"BREAKOUT_RETEST","side":"SHORT","zone_price":4190,
        "state":"TRIGGERED","event_required":"breakdown + acceptance + retest failure"
    }
    result = confirm_setup(setup, state)
    assert result["state"] == "CONFIRMED"
    assert result["confirmed"] is True


def test_market_map_uses_real_structural_nodes_not_a_five_dollar_ladder():
    from src.market_state import _deterministic_trade_levels

    parsed = {
        "future_price": 4152.8,
        "cfd_price": 4127.56726,
        "technical_context": {"atr14": 10.0},
        "raw_series": {
            "gex": {
                "rows": [
                    {"strike": 4160, "net_gex": 27},
                    {"strike": 4200, "net_gex": 64},
                    {"strike": 4225, "net_gex": 54},
                    {"strike": 4100, "net_gex": -133},
                    {"strike": 4125, "net_gex": -54},
                    {"strike": 4150, "net_gex": -33},
                ]
            },
            "multi_expiry_gamma_zones": {
                "resistance_nodes": [4160, 4200, 4225],
                "support_nodes": [4150, 4125, 4100],
            },
            "market_state": {
                "decision_framework": {
                    "steps": {"1_market_state": {"htf_structure": "bearish"}}
                }
            },
        },
    }
    levels = {
        "resistance_main": 4134.76726,
        "support_main": 4074.76726,
        "resistance_current": 4134.76726,
        "support_current": 4074.76726,
    }
    result = _deterministic_trade_levels(parsed, levels, {})

    assert result["long_key_levels"] == [4134.76726, 4174.76726, 4199.76726]
    assert result["short_key_levels"] == [4124.76726, 4099.76726, 4074.76726]
    assert result["long_key_levels"] != [4134.76726, 4139.76726, 4144.76726]
    assert result["short_key_levels"] != [4124.76726, 4119.76726, 4114.76726]



def test_local_trade_map_uses_atr_normalized_window():
    from src.market_state import _deterministic_trade_levels

    parsed = {
        "future_price": 4120.0,
        "cfd_price": 4120.0,
        "technical_context": {"atr14": 5.0},
        "raw_series": {
            "gex": {
                "rows": [
                    {"strike": 4125.0, "oiTotal": 500, "net_gex": 40},
                    {"strike": 4115.0, "oiTotal": 600, "net_gex": -50},
                    {"strike": 4160.0, "oiTotal": 2000, "net_gex": 20},
                    {"strike": 4080.0, "oiTotal": 2000, "net_gex": -20},
                ]
            },
            "multi_expiry_gamma_zones": {
                "resistance_nodes": [4125.0, 4160.0],
                "support_nodes": [4115.0, 4080.0],
            }
        },
    }
    levels = {"resistance_main": 4160.0, "support_main": 4080.0}

    out = _deterministic_trade_levels(parsed, levels, {})

    assert out["local_distance_mode"] == "ATR"
    assert out["local_max_atr"] == 1.5
    assert out["local_action_resistance"] == 4125.0
    assert out["local_action_support"] == 4115.0


def test_trade_execution_plan_exposes_four_customer_routes():
    from src.trade_plan_engine import build_trade_execution_plan

    state = base_state()
    state["market_map"].update({
        "call_wall": 4210.0,
        "put_wall": 4190.0,
        "long_reclaim_trigger": 4210.0,
        "long_reclaim_stop": 4205.0,
        "long_reclaim_tp1": 4215.0,
        "long_support_trigger": 4190.0,
        "long_support_invalidation": 4185.0,
        "long_support_tp1": 4195.0,
        "short_rejection_trigger": 4210.0,
        "short_rejection_stop": 4215.0,
        "short_rejection_tp1": 4205.0,
        "short_breakdown_trigger": 4190.0,
        "short_breakdown_stop": 4195.0,
        "short_breakdown_tp1": 4185.0,
    })
    state["action_zones"] = {}
    plan = build_trade_execution_plan(state)

    assert plan["long_reclaim"]["route"] == "BUY_BREAKOUT"
    assert plan["long_support"]["route"] == "BUY_SUPPORT"
    assert plan["short_rejection"]["route"] == "SELL_REJECTION"
    assert plan["short_breakdown"]["route"] == "SELL_BREAKDOWN"
    assert len(plan["routes"]) == 4

def test_execution_routes_ignore_distant_levels():
    from src.market_state import _deterministic_trade_levels

    parsed = {
        "future_price": 4140.0,
        "cfd_price": 4120.0,
        "technical_context": {"atr14": 5.0},
        "raw_series": {
            "gex": {
                "rows": [
                    {"strike": 4145.0, "oiTotal": 1000, "net_gex": 10},
                    {"strike": 4080.0, "oiTotal": 1200, "net_gex": -12},
                    {"strike": 4160.0, "oiTotal": 900, "net_gex": 9},
                    {"strike": 4060.0, "oiTotal": 800, "net_gex": -8},
                ]
            },
            "multi_expiry_gamma_zones": {
                "resistance_nodes": [4160.0, 4180.0],
                "support_nodes": [4080.0, 4060.0],
            }
        },
    }
    levels = {
        "resistance_main": 4125.0,
        "resistance_far": 4140.0,
        "support_main": 4060.0,
        "support_deep": 4040.0,
    }
    out = _deterministic_trade_levels(parsed, levels, {"gamma_mean": 4125.0})

    assert out["local_action_resistance"] is None
    assert out["local_action_support"] is None
    assert out["long_reclaim_trigger"] is None
    assert out["short_breakdown_trigger"] is None
    assert 4125.0 not in out["long_key_levels"]
    assert 4125.0 not in out["short_key_levels"]



def test_order_flow_ignores_ambiguous_generic_side_field():
    result = build_order_flow_context(
        trades=[
            {"side": "BUY", "price": 4200.0, "size": 3},
            {"side": "SELL", "price": 4199.5, "size": 2},
        ]
    )

    assert result["status"] == "UNKNOWN"
    assert result["aggression"]["delta"] is None
    assert result["aggression"]["trade_count"] == 0
    assert result["unclassified_trade_count"] == 2


def test_order_flow_rejects_malformed_book_without_best_bid_and_ask():
    result = build_order_flow_context(
        book=[{"bid_size": 10, "ask_size": 5}]
    )

    assert result["status"] == "UNKNOWN"
    assert result["book"]["status"] == "UNKNOWN"
    assert result["book"].get("imbalance") is None


def test_order_flow_rejects_crossed_top_of_book_snapshot():
    result = build_order_flow_context(
        book=[{
            "bid_price": 4200.25,
            "ask_price": 4200.00,
            "bid_size": 10,
            "ask_size": 8,
        }]
    )

    assert result["status"] == "UNKNOWN"
    assert result["book"]["status"] == "CROSSED"
    assert result["book"].get("imbalance") is None


def test_order_flow_quote_test_requires_complete_non_crossed_two_sided_quote():
    one_sided = build_order_flow_context(
        trades=[{"price": 4200.25, "ask": 4200.25, "size": 2}]
    )
    locked = build_order_flow_context(
        trades=[{"price": 4200.25, "bid": 4200.25, "ask": 4200.25, "size": 2}]
    )
    crossed = build_order_flow_context(
        trades=[{"price": 4200.25, "bid": 4200.50, "ask": 4200.00, "size": 2}]
    )

    assert one_sided["aggression"]["delta"] is None
    assert locked["aggression"]["delta"] is None
    assert crossed["aggression"]["delta"] is None
    assert one_sided["unclassified_trade_count"] == 1
