import math
import random
from datetime import datetime, UTC

import pytest

from src.data_hygiene import is_frozen, mad_outliers
from src.edge_shadow import build_shadow_context
from src.market_memory import find_analogs, resolve_continuity
from src.options_probability import fresh_flow, level_probability, straddle_move
from src.performance_metrics import (apply_isotonic, brier_score, deflated_sharpe, expectancy_stats,
                                     fit_isotonic, log_loss, position_size_r, reliability_bins)
from src.plan_outcome_engine import evaluate_plan, summarize_paper_outcomes
from src.session_windows import session_context


def test_expectancy_and_calibration():
    stats = expectancy_stats([2.0, -1.0, -1.0, 2.0])
    assert (stats["expectancy_r"], stats["profit_factor"]) == (0.5, 2.0)
    assert brier_score([0.5, 0.5], [0, 1]) == 0.25
    assert log_loss([0.5], [1]) == pytest.approx(math.log(2))
    assert reliability_bins([0.71, 0.79], [1, 0])[0]["observed"] == 0.5
    model = fit_isotonic([1, 2, 3, 4], [0, 1, 0, 1])
    values = [apply_isotonic(model, x) for x in (1, 2, 3, 4)]
    assert values == sorted(values) == [0, 0.5, 0.5, 1]


def test_sizing_never_bets_without_edge_or_calibration():
    assert position_size_r(0.3, 1.0, 500) == 0
    assert position_size_r(0.7, 2.0, 20) == 0
    assert position_size_r(float("nan"), 2.0, 500) == 0
    assert position_size_r(0.7, 2.0, 500) == 1.0


def test_deflated_sharpe_penalises_more_trials():
    rng = random.Random(1)
    returns = [rng.gauss(0.2, 1) for _ in range(200)]
    spread = [-0.2, -0.1, 0, 0.1, 0.2]
    assert deflated_sharpe(returns, spread * 20) < deflated_sharpe(returns, spread)


def test_hygiene():
    assert is_frozen([{"p": 1}] * 4) and not is_frozen([{"p": 1}] * 3)
    series = [100 + (i % 3) * 0.1 for i in range(30)] + [150]
    assert mad_outliers(series) == [30]


@pytest.mark.parametrize("when", ["2026-12-22T15:00:00+00:00", "2026-07-21T14:00:00+00:00"])
def test_lbma_pm_follows_london_dst(when):
    assert "LBMA_PM" in session_context(datetime.fromisoformat(when))["active"]


ROWS = [{"strike": k, "vol": 16, "oiCall": 100, "oiPut": 100, "ivolumeCall": 500 if k == 4100 else 10,
         "ivolumePut": 0} for k in range(3800, 4201, 50)]


def test_probability_is_monotonic_and_bounded():
    p = [level_probability(ROWS, 4000, 5, k)["p_finish_beyond"] for k in (4000, 4050, 4100)]
    assert 0.45 < p[0] < 0.55 and p[0] > p[1] > p[2] > 0
    assert level_probability(ROWS, 4000, 5, 5000) is None
    assert straddle_move(ROWS, 4000, 5) == pytest.approx(0.8 * 4000 * 0.16 * math.sqrt(5 / 365), rel=0.01)
    assert [(x["strike"], x["side"]) for x in fresh_flow(ROWS)] == [(4100, "CALL")]


def test_shadow_context_handles_full_and_empty_input():
    now = datetime(2026, 12, 22, 3, tzinfo=UTC)
    full = build_shadow_context({"future_price": 4000, "raw_series": {
        "strike_rows": ROWS, "dte": 5, "gex": {"call_wall": 4100, "put_wall": 3900}}},
        {"text": "รอความชัดเจน"}, now=now)
    assert full["wall_probability"]["call_wall"]["p_touch_approx"] > 0
    assert full["hedging_phrases"] == ["รอความชัดเจน"]
    assert build_shadow_context({}, now=now)["straddle_move_points"] is None


def test_analogs_exclude_unknown_future_outcomes():
    row = lambda day, z: {"features": {"z": z}, "outcome_known_at": day, "forward_return": z}
    history = [row("2026-01-01T00:00:00+00:00", i / 10) for i in range(20)]
    history.append(row("2027-01-01T00:00:00+00:00", 99))
    result = find_analogs({"z": 1.0}, history, as_of="2026-12-01T00:00:00+00:00", k=50)
    assert result["n"] == 20


def test_hysteresis():
    assert resolve_continuity("BULL", 100, 1, -0.9, 101)[0] == "BULL"
    assert resolve_continuity("BULL", 100, 8, -0.9, 101) == ("BEAR", "INVALIDATED_FLIP")
    assert resolve_continuity("BEAR", 100, 0, -0.9, 101)[1] == "INVALIDATED_FLIP"


def test_stop_out_is_classified_and_costed():
    plan = {"as_of_ts_utc": "2026-12-01T00:00:00+00:00", "direction": "LONG", "order_type": "BUY_LIMIT",
            "entry_price": 100, "stop_loss": 95, "tp1": 110, "spread_at_signal": 0.5}
    bars = [{"bar_time": f"2026-12-01T00:{m:02d}:00+00:00", "high": h, "low": low, "close": low}
            for m, h, low in ((0, 101, 99), (5, 101, 94), (10, 112, 96))]
    result = evaluate_plan(plan, bars, now=datetime(2026, 12, 2, tzinfo=UTC))
    snap = result["outcome_snapshot"]
    assert (result["status"], snap["failure_tag"], snap["net_r"]) == ("SL", "EARLY_SL_THEN_HIT_TP", -1.1)
    summary = summarize_paper_outcomes([{"status": "SL", "entry_hit_at": "x", "gross_r": -1.0,
                                         "net_r": -1.1, "failure_tag": "EARLY_SL_THEN_HIT_TP"}])
    assert summary["net"]["expectancy_r"] == -1.1 and summary["failure_counts"] == {"EARLY_SL_THEN_HIT_TP": 1}


def test_confluence_score_counts_independent_families_only():
    from src.technique_engine import _confluence
    results = {name: {} for name in ("SMC", "ICT", "CRT", "WYCKOFF", "MSNR", "AMDX", "TURTLE", "LIQUIDITY")}
    results["MSNR"] = {"levels": [{"price": 100.0, "kind": "V"}]}
    results["TURTLE"] = {"level": 100.0}
    results["LIQUIDITY"] = {"items": [{"level": 100.0, "side": "SSL", "swept": False}]}
    zone = _confluence(results, 2.0, 101.0)[0]
    assert len(zone["techniques"]) == 3 and zone["score"] == 1
