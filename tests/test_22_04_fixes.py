from src.customer_briefing import _normalize_news_number
from src.smc_chart import _crt_range
from src.trade_plan_engine import evaluate_active_trade_state
from src.tv_chart import _price_window


def _candles(span=20.0):
    return [
        {"low": 3770.0, "high": 3775.0, "open": 3771.0, "close": 3774.0},
        {"low": 3775.0, "high": 3790.0, "open": 3776.0, "close": 3785.0},
        {"low": 3778.0, "high": 3790.0, "open": 3784.0, "close": 3780.0},
    ]


def test_m15_viewport_does_not_expand_to_distant_sd():
    low, high = _price_window(
        _candles(),
        3780.0,
        140.0,
        [],
        timeframe="m15",
        direction="BULLISH",
        down_1sd=3500.0,
        up_1sd=4100.0,
    )
    assert high - low <= 85.0
    assert high - low >= 55.0
    assert low < 3780.0 < high


def test_live_entry_touch_locks_pending_geometry():
    plan = {
        "plan_id": "p1",
        "status": "PENDING",
        "side": "LONG",
        "order_type": "BUY_LIMIT",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [105.0, 110.0],
        "route": "BUY_SUPPORT_LIMIT",
    }
    state = evaluate_active_trade_state(
        plan,
        current_price=103.0,
        entry_touched=True,
    )
    assert state["status"] == "RUNNING"
    assert state["entry"] == 100.0
    assert state["original_stop"] == 95.0
    assert state["unrealized_r"] == 0.6


def test_tp1_secures_breakeven():
    plan = {
        "plan_id": "p2",
        "status": "RUNNING",
        "side": "LONG",
        "order_type": "BUY_LIMIT",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [105.0, 110.0],
        "outcome_snapshot": {
            "original_stop": 95.0,
            "active_stop": 95.0,
            "hit_tps": [],
            "order_type": "BUY_LIMIT",
        },
    }
    state = evaluate_active_trade_state(plan, current_price=106.0)
    assert state["status"] == "TP1_SECURED"
    assert state["active_stop"] == 100.0
    assert state["hit_tps"] == [1]


def test_crt_detects_higher_timeframe_sweep():
    rows = [
        {"datetime": "2026-12-09T10:00:00Z", "open": 3780, "high": 3790, "low": 3770, "close": 3785},
        {"datetime": "2026-12-09T11:00:00Z", "open": 3785, "high": 3795, "low": 3778, "close": 3788},
        {"datetime": "2026-12-09T12:00:00Z", "open": 3788, "high": 3800, "low": 3784, "close": 3792},
    ]
    parsed = {
        "technical_context": {"ohlcv": {"h1": rows}},
        "raw_series": {},
    }
    crt = _crt_range(parsed)
    assert crt is not None
    assert crt["direction"] == "HIGH_SWEEP"
    assert crt["high"] == 3800


def test_existing_home_sales_unit_is_millions():
    assert _normalize_news_number("3.65B", "Existing Home Sales") == "3.65M"
    assert _normalize_news_number("0.8%", "Final Wholesale Inventories m/m") == "0.8%"
