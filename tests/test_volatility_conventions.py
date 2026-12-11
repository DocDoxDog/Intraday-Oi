from math import sqrt

import pytest

from src.volatility_conventions import (
    GOLD_M15_PERIODS_PER_YEAR,
    annualized_realized_vol_pct,
)


def test_gold_m15_annualization_uses_declared_trading_sessions():
    assert GOLD_M15_PERIODS_PER_YEAR == 252 * 23 * 4
    returns = [0.01, -0.01, 0.02]
    mean = sum(returns) / len(returns)
    sample_variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    expected = sqrt(sample_variance) * sqrt(252 * 23 * 4) * 100
    assert annualized_realized_vol_pct(returns) == pytest.approx(expected)


def test_realized_volatility_requires_two_finite_observations():
    assert annualized_realized_vol_pct([]) is None
    assert annualized_realized_vol_pct([0.01]) is None
    assert annualized_realized_vol_pct([0.01, float("nan"), -0.01]) is not None


def test_realized_volatility_rejects_invalid_annualization_periods():
    with pytest.raises(ValueError, match="periods_per_year"):
        annualized_realized_vol_pct([0.01, -0.01], periods_per_year=0)
