from __future__ import annotations

# Master-design regression coverage: chart anchoring, SD regime, viewport and lifecycle.
from src.oi_sd_memory import _compute_levels
from src.tv_chart import _price_window, _sync_live_candle


def _parsed(bias: str, live: float = 3780.0) -> dict:
    return {
        "cfd_price": live,
        "basis_diff": 20.0,
        "raw_series": {
            "strike_rows": [
                {"strike": 3770.0, "oiCall": 100, "oiPut": 120},
                {"strike": 3780.0, "oiCall": 140, "oiPut": 110},
                {"strike": 3790.0, "oiCall": 110, "oiPut": 130},
                {"strike": 3800.0, "oiCall": 90, "oiPut": 100},
            ],
            "market_state": {"decision": {"structural_bias": bias}},
        },
    }


def test_live_candle_is_anchored_to_cfd():
    candles = [{"open": 3775.0, "high": 3784.0, "low": 3772.0, "close": 3783.5}]
    _sync_live_candle(candles, 3780.02)
    assert candles[-1]["close"] == 3780.02
    assert candles[-1]["high"] == 3784.0
    assert candles[-1]["low"] == 3772.0


def test_live_candle_expands_high_low_when_live_breaks_envelope():
    candles = [{"open": 3775.0, "high": 3778.0, "low": 3772.0, "close": 3777.0}]
    _sync_live_candle(candles, 3780.02)
    assert candles[-1]["close"] == 3780.02
    assert candles[-1]["high"] == 3780.02


def test_bullish_oi_1sd_is_wider_above_live(monkeypatch):
    monkeypatch.setenv("OI_SD_DIRECTIONAL_SKEW", "1")
    levels = _compute_levels(_parsed("BULLISH"))
    assert levels is not None
    assert levels["+1SD"] - 3780.0 > 3780.0 - levels["-1SD"]


def test_bearish_oi_1sd_is_wider_below_live(monkeypatch):
    monkeypatch.setenv("OI_SD_DIRECTIONAL_SKEW", "1")
    levels = _compute_levels(_parsed("BEARISH"))
    assert levels is not None
    assert 3780.0 - levels["-1SD"] > levels["+1SD"] - 3780.0


def test_sideways_oi_1sd_is_symmetric():
    levels = _compute_levels(_parsed("SIDEWAYS"))
    assert levels is not None
    assert abs((levels["+1SD"] - 3780.0) - (3780.0 - levels["-1SD"])) < 1e-9


def test_m15_viewport_is_at_least_155_and_bullish_is_top_heavy():
    low, high = _price_window(
        [{"low": 3778.0, "high": 3782.0}],
        3780.0,
        20.0,
        [],
        timeframe="m15",
        direction="BULLISH",
        down_1sd=3766.0,
        up_1sd=3794.0,
    )
    assert 55.0 <= high - low <= 85.0
    assert high - 3780.0 > 3780.0 - low



def test_default_1sd_is_symmetric_even_with_a_bullish_bias(monkeypatch):
    monkeypatch.delenv("OI_SD_DIRECTIONAL_SKEW", raising=False)
    levels = _compute_levels(_parsed("BULLISH"))
    assert round(3780.0 - levels["-1SD"], 4) == round(levels["+1SD"] - 3780.0, 4)


def test_bullish_oi_1sd_uses_implied_iv_as_base_and_65_35(monkeypatch):
    monkeypatch.setenv("OI_SD_DIRECTIONAL_SKEW", "1")
    parsed = _parsed("BULLISH")
    parsed["vol"] = 29.69
    parsed["dte"] = 0.19
    levels = _compute_levels(parsed)
    assert levels is not None
    base = 3780.0 * 0.2969 * ((0.19 / 365.0) ** 0.5)
    assert round(3780.0 - levels["-1SD"], 4) == round(2 * base * 0.35, 4)
    assert round(levels["+1SD"] - 3780.0, 4) == round(2 * base * 0.65, 4)


def test_active_trade_secures_tp1_at_breakeven():
    from src.trade_plan_engine import evaluate_active_trade_state

    plan = {
        "plan_id": "plan-1",
        "as_of": "2026-12-09T14:00:00+00:00",
        "status": "PENDING",
        "route": "BUY_BREAKOUT",
        "side": "LONG",
        "entry": 3786.12,
        "stop": 3773.62,
        "targets": [3791.12, 3796.12, 3801.12, 3806.12],
        "outcome_snapshot": {
            "order_type": "BUY_STOP",
            "original_stop": 3773.62,
            "active_stop": 3773.62,
            "side": "LONG",
            "targets": [3791.12, 3796.12, 3801.12, 3806.12],
            "hit_tps": [],
        },
    }
    state = evaluate_active_trade_state(plan, current_price=3792.0, raw_series={})
    assert state["status"] == "TP1_SECURED"
    assert state["active_stop"] == 3786.12
    assert state["hit_tps"] == [1]
    assert round(state["unrealized_r"], 2) == 0.47


def test_active_trade_closes_at_breakeven_after_tp1():
    from src.trade_plan_engine import evaluate_active_trade_state

    plan = {
        "plan_id": "plan-1",
        "as_of": "2026-12-09T14:00:00+00:00",
        "status": "TP1_SECURED",
        "route": "BUY_BREAKOUT",
        "side": "LONG",
        "entry": 3786.12,
        "stop": 3773.62,
        "targets": [3791.12, 3796.12, 3801.12, 3806.12],
        "outcome_snapshot": {
            "order_type": "BUY_STOP",
            "original_stop": 3773.62,
            "active_stop": 3786.12,
            "side": "LONG",
            "targets": [3791.12, 3796.12, 3801.12, 3806.12],
            "hit_tps": [1],
        },
    }
    state = evaluate_active_trade_state(plan, current_price=3785.5, raw_series={})
    assert state["status"] == "BREAKEVEN"
    assert state["r_multiple"] == 0.0


def test_parser_promotes_next_expiry_at_0dte():
    from src.parser import parse

    def snap(code, dte, future):
        return {
            "page_heading": f"GC ({dte:.2f} DTE) vs {future:.2f}",
            "expiration_selection": {"selected": code, "dte_hint": dte},
            "chart_data": {
                "charts": [{
                    "title": f"GC ({dte:.2f} DTE)",
                    "series": [
                        {"name": "Put", "data": [{"x": 3780, "y": 100}]},
                        {"name": "Call", "data": [{"x": 3780, "y": 100}]},
                    ],
                    "plotLines": [{"label": f"Future: {future}", "value": future}],
                }]
            },
        }

    parsed = parse({
        "expiration_snapshots": [
            snap("G1Z6", 0.10, 3780.0),
            snap("G2Z6", 1.20, 3781.0),
        ]
    })
    assert parsed["expiration_rollover"] is True
    assert parsed["front_expiration_code"] == "G1Z6"
    assert parsed["primary_expiration_code"] == "G2Z6"
    assert parsed["expiration_code"] == "G2Z6"
    assert parsed["dte"] == 1.20
