"""Research-only optimization harness for GOLD OI BOT.

This module is deliberately isolated from the live runtime. It provides:
- chronological walk-forward windowing with an explicit row gap;
- R-multiple scoring and a bounded robustness objective;
- local parameter-perturbation stability checks;
- deterministic TPE / random / differential-evolution search helpers.

The `embargo` argument is a structural gap measured in rows. It is NOT a
label-aware purged cross-validation implementation: true purging requires
label end-times or event horizons to remove overlapping observations.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from statistics import median
from typing import Any, Callable, Iterable, Sequence


@dataclass(frozen=True)
class TimeSplit:
    """Chronological train/validation/test split with a train/validation gap."""

    train: tuple[Any, ...]
    validation: tuple[Any, ...]
    test: tuple[Any, ...]


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _finite_score(value: Any) -> float:
    """Normalize an objective result and fail closed on NaN/inf."""
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("optimizer objective must return a finite numeric value") from exc
    if not isfinite(number):
        raise ValueError("optimizer objective must return a finite numeric value")
    return number


def walk_forward_splits(
    rows: Sequence[Any],
    *,
    train_size: int,
    validation_size: int,
    test_size: int,
    step_size: int | None = None,
    embargo: int = 0,
) -> list[TimeSplit]:
    """Build chronological rolling splits with a fixed row gap before validation.

    This protects against direct adjacency leakage, but it is not a
    label-aware purged-CV implementation.
    """
    if min(train_size, validation_size, test_size) <= 0:
        raise ValueError("window sizes must be positive")
    if embargo < 0:
        raise ValueError("embargo must be >= 0")
    if embargo >= train_size:
        raise ValueError("embargo must be smaller than train_size")
    step = test_size if step_size is None else step_size
    if step <= 0:
        raise ValueError("step_size must be > 0")

    out: list[TimeSplit] = []
    start = 0
    while start + train_size + validation_size + test_size <= len(rows):
        train_end = start + train_size
        val_end = train_end + validation_size
        test_end = val_end + test_size

        train_end_with_gap = train_end - embargo
        train = tuple(rows[start:train_end_with_gap])
        validation = tuple(rows[train_end:val_end])
        test = tuple(rows[val_end:test_end])

        if train and validation and test:
            out.append(TimeSplit(train=train, validation=validation, test=test))
        start += step
    return out


def _profit_factor(rs: Sequence[float]) -> float:
    wins = sum(x for x in rs if x > 0)
    losses = -sum(x for x in rs if x < 0)
    if losses <= 0:
        return float("inf") if wins > 0 else 0.0
    return wins / losses


def _max_drawdown(rs: Sequence[float]) -> float:
    equity = peak = 0.0
    max_dd = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    return max_dd


def score_returns(rs: Iterable[Any]) -> dict[str, float]:
    values = [x for x in (_num(value) for value in rs) if x is not None]
    if not values:
        return {
            "trades": 0.0,
            "expectancy": 0.0,
            "profit_factor": 0.0,
            "median_r": 0.0,
            "max_drawdown_r": 0.0,
            "win_rate": 0.0,
            "total_r": 0.0,
        }
    return {
        "trades": float(len(values)),
        "expectancy": sum(values) / len(values),
        "profit_factor": _profit_factor(values),
        "median_r": median(values),
        "max_drawdown_r": _max_drawdown(values),
        "win_rate": sum(x > 0 for x in values) / len(values),
        "total_r": sum(values),
    }


def robust_objective(metrics: dict[str, float]) -> float:
    """Score a metric bundle while capping profit-factor dominance."""
    pf = min(max(metrics.get("profit_factor", 0.0), 0.0), 4.0)
    return (
        2.0 * metrics.get("expectancy", 0.0)
        + metrics.get("median_r", 0.0)
        + 0.25 * pf
        - 0.75 * metrics.get("max_drawdown_r", 0.0)
    )


def perturbation_stability(
    params: dict[str, float],
    evaluator: Callable[[dict[str, float]], float],
    *,
    relative_steps: Sequence[float] = (-0.10, -0.05, 0.05, 0.10),
) -> dict[str, float]:
    """Evaluate local sensitivity around a candidate parameter set."""
    base = _finite_score(evaluator(dict(params)))
    nearby = [base]

    for key, value in params.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value == 0:
            continue
        for step in relative_steps:
            trial = dict(params)
            trial[key] = value * (1.0 + step)
            nearby.append(_finite_score(evaluator(trial)))

    med = median(nearby)
    worst = min(nearby)
    degradation = 0.0 if base == 0 else max(0.0, (base - worst) / abs(base))
    degradation = min(degradation, 1.0)

    # Keep the stability score in the same units as the objective rather than
    # subtracting a unitless ratio directly from the objective value.
    stability_penalty = 0.5 * abs(base) * degradation
    return {
        "base_score": base,
        "median_neighbor_score": med,
        "worst_neighbor_score": worst,
        "degradation_ratio": degradation,
        "stability_score": med - stability_penalty,
    }


def optimize_tpe(
    objective: Callable[[Any], float],
    suggest: Callable[[Any], dict[str, Any]],
    *,
    n_trials: int = 50,
    seed: int = 42,
) -> dict[str, Any]:
    try:
        import optuna
    except ImportError as exc:
        raise RuntimeError("Optuna is required for TPE research. Install optuna>=4,<5.") from exc

    sampler = optuna.samplers.TPESampler(seed=seed, multivariate=True)
    study = optuna.create_study(direction="maximize", sampler=sampler)

    def _objective(trial: Any) -> float:
        return _finite_score(objective(suggest(trial)))

    study.optimize(_objective, n_trials=max(1, int(n_trials)))
    best = study.best_trial
    return {
        "optimizer": "TPE",
        "sampler": "TPESampler",
        "seed": seed,
        "trials": len(study.trials),
        "best_value": float(best.value),
        "best_params": dict(best.params),
    }


def optimize_random(
    objective: Callable[[dict[str, float]], float],
    sampler: Callable[[Any], dict[str, float]],
    *,
    n_trials: int = 50,
    seed: int = 42,
) -> dict[str, Any]:
    import random

    trial_count = max(1, int(n_trials))
    rng = random.Random(seed)
    best_value = float("-inf")
    best_params: dict[str, float] = {}

    for _ in range(trial_count):
        params = sampler(rng)
        value = _finite_score(objective(params))
        if value > best_value:
            best_value, best_params = value, params

    return {
        "optimizer": "RANDOM",
        "seed": seed,
        "trials": trial_count,
        "best_value": best_value,
        "best_params": best_params,
    }


def optimize_differential_evolution(
    objective: Callable[[dict[str, float]], float],
    bounds: dict[str, tuple[float, float]],
    *,
    population_size: int = 10,
    generations: int = 10,
    seed: int = 42,
) -> dict[str, Any]:
    import random

    if not bounds:
        raise ValueError("bounds must contain at least one parameter")
    for key, (lower, upper) in bounds.items():
        if not (isfinite(float(lower)) and isfinite(float(upper))):
            raise ValueError(f"non-finite bounds for {key}")
        if float(lower) > float(upper):
            raise ValueError(f"lower bound exceeds upper bound for {key}")

    size = max(4, int(population_size))
    generation_count = max(1, int(generations))
    rng = random.Random(seed)
    keys = list(bounds)

    population = [
        {key: rng.uniform(*bounds[key]) for key in keys}
        for _ in range(size)
    ]
    scores = [_finite_score(objective(candidate)) for candidate in population]

    f, cr = 0.7, 0.8
    for _ in range(generation_count):
        for index, target in enumerate(population):
            candidates = [j for j in range(len(population)) if j != index]
            a, b, c = rng.sample(candidates, 3)
            mutant: dict[str, float] = {}

            for key in keys:
                lower, upper = bounds[key]
                value = population[a][key] + f * (population[b][key] - population[c][key])
                mutant[key] = min(upper, max(lower, value))

            trial: dict[str, float] = {}
            forced = rng.choice(keys)
            for key in keys:
                trial[key] = mutant[key] if (rng.random() < cr or key == forced) else target[key]

            value = _finite_score(objective(trial))
            if value >= scores[index]:
                population[index], scores[index] = trial, value

    best_i = max(range(len(population)), key=scores.__getitem__)
    return {
        "optimizer": "DE",
        "seed": seed,
        "population_size": size,
        "generations": generation_count,
        "trials": size + size * generation_count,
        "best_value": scores[best_i],
        "best_params": dict(population[best_i]),
    }


__all__ = [
    "TimeSplit",
    "walk_forward_splits",
    "score_returns",
    "robust_objective",
    "perturbation_stability",
    "optimize_tpe",
    "optimize_random",
    "optimize_differential_evolution",
]
