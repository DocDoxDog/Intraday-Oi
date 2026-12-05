"""Research-only optimization harness for GOLD OI BOT.

No live execution or customer delivery is touched here. Production input must
come from the trade-plan journal. Synthetic data belongs only in smoke tests.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite
from statistics import median
from typing import Any, Callable, Iterable, Sequence

@dataclass(frozen=True)
class TimeSplit:
    train: tuple[Any, ...]
    validation: tuple[Any, ...]
    test: tuple[Any, ...]

def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if isfinite(x) else None

def walk_forward_splits(rows: Sequence[Any], *, train_size: int,
                        validation_size: int, test_size: int,
                        step_size: int | None = None,
                        embargo: int = 0) -> list[TimeSplit]:
    if min(train_size, validation_size, test_size) <= 0:
        raise ValueError("window sizes must be positive")
    step = step_size or test_size
    out: list[TimeSplit] = []
    start = 0
    while start + train_size + validation_size + test_size <= len(rows):
        train_end = start + train_size
        val_end = train_end + validation_size
        test_end = val_end + test_size
        embargo_start = max(start, train_end - embargo)
        train = tuple(rows[start:embargo_start])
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
    values = [x for x in (_num(v) for v in rs) if x is not None]
    if not values:
        return {"trades":0.0,"expectancy":0.0,"profit_factor":0.0,
                "median_r":0.0,"max_drawdown_r":0.0,"win_rate":0.0,"total_r":0.0}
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
    pf = min(max(metrics.get("profit_factor", 0.0), 0.0), 4.0)
    return (2.0 * metrics.get("expectancy", 0.0)
            + metrics.get("median_r", 0.0)
            + 0.25 * pf
            - 0.75 * metrics.get("max_drawdown_r", 0.0))

def perturbation_stability(params: dict[str, float],
                           evaluator: Callable[[dict[str, float]], float],
                           *, relative_steps: Sequence[float]=(-0.10,-0.05,0.05,0.10)
                           ) -> dict[str,float]:
    base = float(evaluator(dict(params)))
    nearby = [base]
    for key, value in params.items():
        if not isinstance(value, (int,float)) or value == 0:
            continue
        for step in relative_steps:
            trial = dict(params)
            trial[key] = value * (1.0 + step)
            nearby.append(float(evaluator(trial)))
    med = median(nearby)
    worst = min(nearby)
    degradation = 0.0 if base == 0 else max(0.0, (base-worst)/abs(base))
    return {"base_score":base,"median_neighbor_score":med,
            "worst_neighbor_score":worst,"degradation_ratio":degradation,
            "stability_score":med-0.5*degradation}

def optimize_tpe(objective: Callable[[Any], float],
                 suggest: Callable[[Any], dict[str, Any]], *,
                 n_trials:int=50, seed:int=42) -> dict[str,Any]:
    try:
        import optuna
    except ImportError as exc:
        raise RuntimeError("Optuna is required for TPE research. Install optuna>=4,<5.") from exc
    sampler = optuna.samplers.TPESampler(seed=seed, multivariate=True)
    study = optuna.create_study(direction="maximize", sampler=sampler)
    study.optimize(lambda trial: float(objective(suggest(trial))), n_trials=max(1,int(n_trials)))
    best = study.best_trial
    return {"optimizer":"TPE","sampler":"TPESampler","seed":seed,
            "trials":len(study.trials),"best_value":float(best.value),
            "best_params":dict(best.params)}

def optimize_random(objective: Callable[[dict[str,float]], float],
                    sampler: Callable[[Any], dict[str,float]], *,
                    n_trials:int=50, seed:int=42) -> dict[str,Any]:
    import random
    rng=random.Random(seed)
    best_value=float("-inf"); best_params={}
    for _ in range(max(1,int(n_trials))):
        params=sampler(rng); value=float(objective(params))
        if value > best_value: best_value,best_params=value,params
    return {"optimizer":"RANDOM","seed":seed,"trials":max(1,int(n_trials)),
            "best_value":best_value,"best_params":best_params}

def optimize_differential_evolution(objective: Callable[[dict[str,float]], float],
                                     bounds: dict[str,tuple[float,float]], *,
                                     population_size:int=10, generations:int=10,
                                     seed:int=42) -> dict[str,Any]:
    import random
    rng=random.Random(seed); keys=list(bounds)
    size=max(4,population_size)
    pop=[{k:rng.uniform(*bounds[k]) for k in keys} for _ in range(size)]
    scores=[float(objective(x)) for x in pop]
    f,cr=0.7,0.8
    for _ in range(max(1,generations)):
        for i,target in enumerate(pop):
            candidates=[j for j in range(len(pop)) if j!=i]
            a,b,c=rng.sample(candidates,3); mutant={}
            for k in keys:
                lo,hi=bounds[k]
                mutant[k]=min(hi,max(lo,pop[a][k]+f*(pop[b][k]-pop[c][k])))
            trial={}; forced=rng.choice(keys)
            for k in keys:
                trial[k]=mutant[k] if (rng.random()<cr or k==forced) else target[k]
            value=float(objective(trial))
            if value >= scores[i]: pop[i],scores[i]=trial,value
    best_i=max(range(len(pop)),key=scores.__getitem__)
    return {"optimizer":"DE","seed":seed,"population_size":size,
            "generations":max(1,generations),"trials":size*max(1,generations),
            "best_value":scores[best_i],"best_params":dict(pop[best_i])}

__all__=["TimeSplit","walk_forward_splits","score_returns","robust_objective",
         "perturbation_stability","optimize_tpe","optimize_random",
         "optimize_differential_evolution"]
