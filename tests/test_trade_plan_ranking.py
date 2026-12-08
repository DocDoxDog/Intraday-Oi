from src.trade_plan_ranking import rank_trade_routes

def _state(bias="BULLISH", gex=75_000_000, price=3780.94):
    return {
        "price": {"cfd": price},
        "decision": {"structural_bias": bias},
        "market_state": {"gamma": {"net_gex": gex}},
        "order_flow": {"delta_oi_put": 404, "delta_oi_call": 678},
    }

def _route(name, side, order_type, trigger, rr, worthwhile=True, state="ARMED"):
    return {
        "route": name, "side": side, "order_type": order_type,
        "trigger": trigger, "stop": trigger - 10 if side.startswith("LONG") else trigger + 10,
        "targets": [], "rr": rr, "state": state,
        "pending_order_ready": True, "worthwhile": worthwhile,
    }

def test_positive_gamma_bullish_midrange_compares_all_four_routes():
    routes = [
        _route("BUY_SUPPORT", "LONG_SUPPORT", "BUY_LIMIT", 3770.24, [1.0, 2.0]),
        _route("SELL_REJECTION", "SHORT", "SELL_LIMIT", 3790.24, [1.1, 2.1]),
        _route("BUY_BREAKOUT", "LONG", "BUY_STOP", 3790.24, [0.5, 0.9]),
        _route("SELL_BREAKDOWN", "SHORT", "SELL_STOP", 3770.24, [0.5, 1.1]),
    ]
    out = rank_trade_routes(routes, _state())
    assert len(out["ranking"]) == 4
    assert out["best_route"] == "SELL_REJECTION"
    assert out["ranking"][0]["score"] > out["ranking"][2]["score"]

def test_negative_gamma_bearish_prefers_sell_stop_when_rr_matches():
    routes = [
        _route("BUY_SUPPORT", "LONG_SUPPORT", "BUY_LIMIT", 3770, [2.0]),
        _route("SELL_REJECTION", "SHORT", "SELL_LIMIT", 3790, [2.0]),
        _route("BUY_BREAKOUT", "LONG", "BUY_STOP", 3790, [2.0]),
        _route("SELL_BREAKDOWN", "SHORT", "SELL_STOP", 3770, [2.0]),
    ]
    out = rank_trade_routes(routes, _state("BEARISH", -75_000_000, 3780))
    assert out["best_route"] == "SELL_BREAKDOWN"

def test_no_worthwhile_route_returns_no_best_setup():
    routes = [
        _route("BUY_BREAKOUT", "LONG", "BUY_STOP", 3790, [0.25], False),
        _route("SELL_BREAKDOWN", "SHORT", "SELL_STOP", 3770, [0.25], False),
    ]
    out = rank_trade_routes(routes, _state())
    assert out["best_route"] is None
    assert "ไม่มี setup" in out["selection_reason"]


def test_aggregate_oi_does_not_flip_route_direction():
    routes = [
        _route("BUY_SUPPORT", "LONG_SUPPORT", "BUY_LIMIT", 3770.24, [2.0]),
        _route("SELL_REJECTION", "SHORT", "SELL_LIMIT", 3790.24, [2.0]),
        _route("BUY_BREAKOUT", "LONG", "BUY_STOP", 3790.24, [2.0]),
        _route("SELL_BREAKDOWN", "SHORT", "SELL_STOP", 3770.24, [2.0]),
    ]
    base = rank_trade_routes(routes, _state())
    reversed_oi_state = _state()
    reversed_oi_state["order_flow"] = {"delta_oi_put": 678, "delta_oi_call": 404}
    reversed_result = rank_trade_routes(routes, reversed_oi_state)

    assert base["best_route"] == reversed_result["best_route"]
    assert [x["score"] for x in base["ranking"]] == [x["score"] for x in reversed_result["ranking"]]
