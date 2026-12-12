from src.evidence_audit import (
    benjamini_hochberg,
    bootstrap_mean_ci,
    cscv_pbo,
    deflated_sharpe_ratio,
    evaluate_promotion,
    mean_ci,
    probabilistic_sharpe_ratio,
    profit_factor,
    wilson_interval,
)


def test_wilson_and_fdr():
    lo, hi = wilson_interval(8, 10)
    assert 0 <= lo < hi <= 1
    q = benjamini_hochberg([0.01, 0.04, 0.2])
    assert q[0] <= q[1] <= q[2]


def test_bootstrap_is_deterministic():
    values = [1, 2, 3, 4, 5]
    assert bootstrap_mean_ci(values, iterations=500, seed=123) == bootstrap_mean_ci(
        values, iterations=500, seed=123
    )
    assert mean_ci(values)[0] < 3 < mean_ci(values)[1]


def test_effect_metrics():
    returns = [0.5, -0.25, 0.8, -0.1, 0.3, 0.2]
    assert profit_factor(returns) > 1
    assert probabilistic_sharpe_ratio(returns) is not None
    assert deflated_sharpe_ratio(returns, trials=10) is not None


def test_dsr_penalizes_more_strategy_trials_not_more_trade_count():
    returns = [0.18, -0.07, 0.11, -0.04, 0.13, -0.02] * 20
    one_trial = deflated_sharpe_ratio(returns, trials=1)
    many_trials = deflated_sharpe_ratio(returns, trials=100)

    assert one_trial is not None
    assert many_trials is not None
    assert many_trials < one_trial


def test_cscv_pbo_uses_average_rank_for_ties():
    matrix = [
        [0.2, 0.2, 0.2, 0.2],
        [0.1, 0.1, 0.1, 0.1],
        [-0.1, -0.1, -0.1, -0.1],
    ]
    out = cscv_pbo(matrix)
    assert out["pbo"] == 0.0


def test_promotion_requires_declared_strategy_trials_and_zero_pit_failure():
    returns = [0.2, -0.08, 0.17, -0.03, 0.14, -0.06] * 25
    missing_trials = evaluate_promotion(
        oos_returns_r=returns,
        oos_months=6,
        pbo=0.1,
        max_drawdown_r=-2.0,
        cost_degradation_r=0.05,
        pit_failure_rate=0.0,
    )
    missing_pit = evaluate_promotion(
        oos_returns_r=returns,
        oos_months=6,
        pbo=0.1,
        max_drawdown_r=-2.0,
        cost_degradation_r=0.05,
        strategy_trials=10,
        pit_failure_rate=None,
    )
    assert missing_trials["checks"]["strategy_trial_count"] is False
    assert missing_pit["checks"]["point_in_time"] is False
    assert missing_trials["stage"] == "RESEARCH_ONLY"
    assert missing_pit["stage"] == "RESEARCH_ONLY"


def test_promotion_never_jumps_to_live_without_live_evidence():
    out = evaluate_promotion(
        oos_returns_r=[0.4, -0.1, 0.5, -0.15] * 30,
        oos_months=6,
        pbo=0.1,
        max_drawdown_r=-2.0,
        cost_degradation_r=0.05,
        live_trades=0,
        live_days=0,
        live_mode=True,
        strategy_trials=5,
        pit_failure_rate=0.0,
    )
    assert out["stage"] != "LIVE_ELIGIBLE"
