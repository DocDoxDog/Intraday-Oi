from datetime import datetime, UTC

import pytest

from src.dex import calculate_dex
from src.gex import calculate_gex
from src.llm_gateway import LLMGatewayError, _require_availability
from src.plan_outcome_engine import evaluate_plan, summarize_paper_outcomes

NOW = datetime(2026, 12, 2, tzinfo=UTC)


def _bar(minute, high, low, close):
    return {"bar_time": f"2026-12-01T00:{minute:02d}:00+00:00", "high": high, "low": low, "close": close}


def _plan(side, order_type):
    long = side == "LONG"
    return {"as_of_ts_utc": "2026-12-01T00:00:00+00:00", "entry_price": 100, "direction": side,
            "order_type": order_type, "stop_loss": 95 if long else 105, "tp1": 110 if long else 90}


@pytest.mark.parametrize("order_type", ["LIMIT", "explicit"])
@pytest.mark.parametrize("side,entry_bar,later", [
    ("LONG", _bar(0, 101, 94, 99), _bar(5, 111, 99, 110)),
    ("SHORT", _bar(0, 106, 99, 101), _bar(5, 101, 89, 90)),
])
def test_stop_on_fill_bar_is_a_loss(side, entry_bar, later, order_type):
    if order_type == "explicit":
        order_type = "BUY_LIMIT" if side == "LONG" else "SELL_LIMIT"
    result = evaluate_plan(_plan(side, order_type), [entry_bar, later], now=NOW)
    assert (result["status"], result["r_multiple"]) == ("SL", -1.0)


def test_missing_bars_are_flagged_and_excluded_from_win_rate():
    bars = [_bar(0, 101, 99, 100), _bar(20, 111, 99, 110)]
    result = evaluate_plan(_plan("LONG", "BUY_LIMIT"), bars, now=NOW)
    snap = result["outcome_snapshot"]
    assert snap["data_gap_flag"] is True
    assert (snap["observed_bars"], snap["expected_bars"], snap["max_gap_sec"]) == (2, 5, 900)
    summary = summarize_paper_outcomes([
        {"status": "TP1", "entry_hit_at": "x", "data_gap_flag": True},
        {"status": "SL", "entry_hit_at": "x", "data_gap_flag": False},
    ])
    assert (summary["wins"], summary["losses"], summary["gap_affected_excluded"]) == (0, 1, 1)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "-inf"])
def test_non_finite_inputs_never_reach_exposure(bad):
    assert calculate_gex([], bad)["status"] == "unavailable"
    assert calculate_dex([], bad)["status"] == "unavailable"
    rows = [{"strike": 100, "gamma": bad, "vol": bad, "oiCall": 1, "oiPut": 1, "callDelta": bad}]
    assert calculate_gex(rows, 100, 5)["net_gex"] is None
    assert calculate_dex(rows, 100)["aggregate_oi_dex_units"] is None


def test_evidence_without_availability_time_is_rejected():
    with pytest.raises(LLMGatewayError, match="MISSING_AVAILABILITY_TIME"):
        _require_availability({"as_of": "2026-12-01T00:00:00+00:00", "evidence": {"e1": {"value": 1}}})
