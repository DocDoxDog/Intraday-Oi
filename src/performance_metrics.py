"""Outcome statistics, calibration and anti-overfitting maths (pure functions)."""
from __future__ import annotations

import math
from statistics import NormalDist, fmean, pstdev
from typing import Any

MIN_CALIBRATION_SAMPLE = 100


def expectancy_stats(r_values: list[float]) -> dict[str, Any]:
    r = [float(x) for x in r_values if x is not None and math.isfinite(float(x))]
    if not r:
        return {"n": 0, "expectancy_r": None, "profit_factor": None, "sortino": None}
    gain = sum(x for x in r if x > 0)
    loss = -sum(x for x in r if x < 0)
    downside = math.sqrt(sum(min(x, 0.0) ** 2 for x in r) / len(r))
    return {
        "n": len(r),
        "expectancy_r": round(fmean(r), 4),
        "profit_factor": round(gain / loss, 4) if loss else None,
        "sortino": round(fmean(r) / downside, 4) if downside else None,
    }


def brier_score(probabilities: list[float], outcomes: list[int]) -> float:
    if not probabilities or len(probabilities) != len(outcomes):
        raise ValueError("PROBABILITY_OUTCOME_LENGTH")
    return fmean((p - y) ** 2 for p, y in zip(probabilities, outcomes))


def log_loss(probabilities: list[float], outcomes: list[int]) -> float:
    if not probabilities or len(probabilities) != len(outcomes):
        raise ValueError("PROBABILITY_OUTCOME_LENGTH")
    total = 0.0
    for p, y in zip(probabilities, outcomes):
        p = min(1 - 1e-12, max(1e-12, p))
        total -= y * math.log(p) + (1 - y) * math.log(1 - p)
    return total / len(probabilities)


def reliability_bins(probabilities: list[float], outcomes: list[int], width: float = 0.1) -> list[dict[str, Any]]:
    bins: dict[int, list[tuple[float, int]]] = {}
    top = int(round(1 / width)) - 1
    for p, y in zip(probabilities, outcomes):
        bins.setdefault(min(top, int(p / width + 1e-9)), []).append((p, y))
    return [
        {"lower": round(k * width, 4), "n": len(v),
         "predicted": fmean(p for p, _ in v), "observed": fmean(y for _, y in v)}
        for k, v in sorted(bins.items())
    ]


def fit_isotonic(scores: list[float], outcomes: list[int]) -> list[tuple[float, float]]:
    """Pool-adjacent-violators. Returns (upper_score, probability) steps.

    Fit on past data only; never on the sample being evaluated.
    """
    blocks: list[list[float]] = []  # [upper_score, wins, count]
    for score, y in sorted(zip(scores, outcomes)):
        if blocks and blocks[-1][0] == score:
            blocks[-1][1] += y
            blocks[-1][2] += 1
        else:
            blocks.append([score, y, 1])
        while len(blocks) > 1 and blocks[-2][1] / blocks[-2][2] >= blocks[-1][1] / blocks[-1][2]:
            upper, wins, count = blocks.pop()
            blocks[-1] = [upper, blocks[-1][1] + wins, blocks[-1][2] + count]
    return [(upper, wins / count) for upper, wins, count in blocks]


def apply_isotonic(model: list[tuple[float, float]], score: float) -> float:
    if not model:
        raise ValueError("EMPTY_CALIBRATION_MODEL")
    return next((p for upper, p in model if score <= upper), model[-1][1])


def position_size_r(probability: float, payoff: float, calibration_sample: int,
                    *, base_risk_fraction: float = 0.01, kelly_fraction: float = 0.25) -> float:
    """Quarter-Kelly in R units, capped at 1R.

    Returns 0 for an uncalibrated model or a non-positive edge. There is no
    minimum size floor, because a floor would bet on negative expectancy.
    """
    values = (probability, payoff, base_risk_fraction, kelly_fraction)
    if not all(math.isfinite(v) for v in values) or not 0 <= probability <= 1 or payoff <= 0:
        return 0.0
    if calibration_sample < MIN_CALIBRATION_SAMPLE or base_risk_fraction <= 0:
        return 0.0
    edge = probability - (1 - probability) / payoff
    if edge <= 0:
        return 0.0
    return round(min(1.0, kelly_fraction * edge / base_risk_fraction), 4)


def deflated_sharpe(returns: list[float], trial_sharpes: list[float]) -> float | None:
    """Probability the winner's Sharpe beats the best expected from luck."""
    n, trials = len(returns), len(trial_sharpes)
    if n < 3 or trials < 2 or pstdev(returns) == 0:
        return None
    mean, sd = fmean(returns), pstdev(returns)
    sharpe = mean / sd
    skew = fmean(((x - mean) / sd) ** 3 for x in returns)
    kurt = fmean(((x - mean) / sd) ** 4 for x in returns)
    norm, gamma = NormalDist(), 0.5772156649015329
    luck = pstdev(trial_sharpes) * (
        (1 - gamma) * norm.inv_cdf(1 - 1 / trials)
        + gamma * norm.inv_cdf(1 - 1 / (trials * math.e))
    )
    variance = 1 - skew * sharpe + (kurt - 1) / 4 * sharpe**2
    if variance <= 0:
        return None
    return norm.cdf((sharpe - luck) * math.sqrt(n - 1) / math.sqrt(variance))
