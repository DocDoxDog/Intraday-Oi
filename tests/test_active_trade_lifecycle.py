from datetime import datetime, timezone


def _plan():
    return {
        "plan_id": "plan-1",
        "as_of": "2026-12-09T13:03:00+00:00",
        "route": "BUY_BREAKOUT",
        "side": "LONG",
        "state_at_creation": "PENDING",
        "entry": 3786.12,
        "stop": 3773.62,
        "targets": [3791.12, 3796.12, 3801.12, 3806.12, 3811.12],
        "status": "PENDING",
        "outcome_snapshot": {
            "order_type": "BUY_STOP",
            "original_stop": 3773.62,
            "active_stop": 3773.62,
            "hit_tps": [],
        },
    }


def test_pending_trade_triggers_and_locks_original_geometry():
    from src.trade_plan_engine import evaluate_active_trade_state

    state = evaluate_active_trade_state(
        _plan(),
        current_price=3789.12,
        raw_series={"market_state": {"gamma": {"gamma_flip": 3722.87}}},
        now=datetime(2026, 12, 9, 13, 18, tzinfo=timezone.utc),
    )
    assert state["status"] == "RUNNING"
    assert state["entry"] == 3786.12
    assert state["original_stop"] == 3773.62
    assert state["targets"] == [3791.12, 3796.12, 3801.12, 3806.12, 3811.12]
    assert state["unrealized_r"] > 0


def test_tp1_secures_breakeven_without_replacing_original_stop():
    from src.trade_plan_engine import evaluate_active_trade_state

    plan = _plan()
    plan["status"] = "RUNNING"
    plan["entry_hit_at"] = "2026-12-09T13:10:00+00:00"
    plan["outcome_snapshot"]["active_stop"] = 3773.62
    state = evaluate_active_trade_state(
        plan,
        current_price=3792.0,
        raw_series={"market_state": {"gamma": {"gamma_flip": 3722.87}}},
        now=datetime(2026, 12, 9, 13, 20, tzinfo=timezone.utc),
    )
    assert state["status"] == "TP1_SECURED"
    assert state["active_stop"] == 3786.12
    assert state["original_stop"] == 3773.62
    assert 1 in state["hit_tps"]


def test_active_trade_state_overlays_pending_plan_for_all_renderers():
    from src.trade_plan_engine import apply_active_trade_state

    execution = {
        "state": "WAIT",
        "trade_permission": "PLACE_PENDING_ORDERS",
        "pending_orders": [{
            "side": "LONG",
            "order_type": "BUY_STOP",
            "entry": 3786.12,
            "stop": 3773.62,
            "targets": [3791.12, 3796.12, 3801.12, 3806.12],
            "rr": [0.4, 0.8, 1.2, 1.6],
        }],
    }
    active = {
        "plan_id": "plan-1",
        "status": "RUNNING",
        "side": "LONG",
        "route": "BUY_BREAKOUT",
        "order_type": "BUY_STOP",
        "entry": 3786.12,
        "original_stop": 3773.62,
        "active_stop": 3786.12,
        "targets": [3791.12, 3796.12, 3801.12, 3806.12],
        "rr": [0.4, 0.8, 1.2, 1.6],
        "hit_tps": [1],
        "current_price": 3792.0,
        "unrealized_r": 0.47,
    }
    out = apply_active_trade_state(execution, active)
    assert out["state"] == "RUNNING"
    assert out["trade_permission"] == "ACTIVE_TRADE_MANAGEMENT"
    assert out["pending_orders"][0]["entry"] == 3786.12
    assert out["pending_orders"][0]["stop"] == 3786.12
    assert out["pending_orders"][0]["original_stop"] == 3773.62
    assert out["pending_orders"][0]["hit_tps"] == [1]


def test_tv_and_smc_use_left_round_price_axes_and_clean_footer():
    from pathlib import Path

    tv = Path("src/tv_chart.py").read_text(encoding="utf-8")
    story = Path("src/market_story_chart.py").read_text(encoding="utf-8")
    smc = Path("src/smc_chart.py").read_text(encoding="utf-8")
    smc_renderer = Path("src/smc_chart_v2.py").read_text(encoding="utf-8")
    assert 'left=True' in tv and 'MultipleLocator(10.0)' in tv
    assert 'OI 1SD {_fmt(down_1sd, 1)} / {_fmt(up_1sd, 1)}' in tv
    assert 'left=True' in story and 'MultipleLocator(10.0)' in story
    assert 'left=True' in smc and 'MultipleLocator(10.0)' in smc
    assert 'left=True' in smc_renderer and 'MultipleLocator(10.0)' in smc_renderer
    assert 'clip_on=True' in smc_renderer
    assert 'ORB' not in smc_renderer
    assert 'ORDER BLOCK' in smc_renderer

def test_gamma_full_rows_are_sorted_after_distant_gex_merge():
    from src.gamma_chart import _trim_full_rows

    rows = [
        {"strike": 3650, "G1": 0.0},
        {"strike": 3800, "G1": 0.0},
        {"strike": 3750, "G1": 0.0},
        {"strike": 4100, "G1": 3_000_000.0},
        {"strike": 3500, "G1": -2_000_000.0},
    ]
    context = {"future_price": 3780.0, "cfd_price": 3780.0}
    out = _trim_full_rows(rows, [{"code": "G1"}], context)
    prices = [float(row["strike"]) for row in out]
    assert prices == sorted(prices, reverse=True)


def test_pending_overlay_keeps_plan_identity_expiry_and_five_targets():
    from src.trade_plan_engine import apply_active_trade_state

    execution = {"state": "WAIT", "pending_orders": [{"side": "LONG", "order_type": "BUY_STOP", "entry": 100, "stop": 95, "targets": [106, 112, 118, 124, 130]}]}
    active = {
        "plan_id": "plan-five", "status": "PENDING", "side": "LONG",
        "order_type": "BUY_STOP", "entry": 100, "original_stop": 95,
        "active_stop": 95, "targets": [106, 112, 118, 124, 130],
        "rr": [1.2, 2.4, 3.6, 4.8, 6.0],
        "origin_as_of": "2026-12-17T06:32:00+00:00",
        "expires_at_utc": "2026-12-17T07:15:00+00:00",
        "expires_at_ict": "17 Dec 2026 14:15",
    }
    result = apply_active_trade_state(execution, active)
    order = result["pending_orders"][0]
    assert result["state"] == "PENDING"
    assert order["plan_id"] == "plan-five"
    assert order["expires_at_ict"] == "17 Dec 2026 14:15"
    assert len(order["targets"]) == 5
