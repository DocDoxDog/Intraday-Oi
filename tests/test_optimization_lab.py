from src.optimization_lab import (
    optimize_differential_evolution,
    optimize_random,
    perturbation_stability,
    robust_objective,
    score_returns,
    walk_forward_splits,
)
import pytest


def test_walk_forward_is_chronological_and_embargoed():
    rows = list(range(30))
    splits = walk_forward_splits(
        rows,
        train_size=10,
        validation_size=5,
        test_size=5,
        step_size=5,
        embargo=2,
    )
    first = splits[0]
    assert first.train == tuple(range(0, 8))
    assert first.validation == tuple(range(10, 15))
    assert first.test == tuple(range(15, 20))


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"embargo": -1}, "embargo"),
        ({"embargo": 10}, "embargo"),
        ({"step_size": 0}, "step_size"),
        ({"step_size": -1}, "step_size"),
    ],
)
def test_walk_forward_rejects_invalid_gap_or_step(kwargs, message):
    with pytest.raises(ValueError, match=message):
        walk_forward_splits(
            list(range(40)),
            train_size=10,
            validation_size=5,
            test_size=5,
            **kwargs,
        )


def test_metrics_and_objective_are_deterministic():
    metrics = score_returns([1, -0.5, 0.75, -0.25])
    assert metrics["trades"] == 4
    assert metrics["total_r"] == 1.0
    assert metrics["win_rate"] == 0.5
    assert metrics["profit_factor"] > 1
    assert robust_objective(metrics) > 0


def test_parameter_stability_penalizes_sharp_peak():
    def sharp(p):
        return 10.0 - 100.0 * (p["x"] - 1.0) ** 2

    result = perturbation_stability({"x": 1.0}, sharp)
    assert result["base_score"] == 10.0
    assert result["degradation_ratio"] > 0
    assert result["stability_score"] < result["base_score"]


def test_objective_rejects_non_finite_results():
    def bad(_):
        return float("nan")

    with pytest.raises(ValueError, match="finite numeric"):
        optimize_random(bad, lambda rng: {"x": rng.random()}, n_trials=1)


def test_random_and_de_are_reproducible():
    bounds = {"x": (0.0, 2.0), "y": (-1.0, 1.0)}

    def objective(p):
        return -(p["x"] - 1.25) ** 2 - (p["y"] + 0.2) ** 2

    def sampler(rng):
        return {k: rng.uniform(*v) for k, v in bounds.items()}

    a = optimize_random(objective, sampler, n_trials=40, seed=7)
    b = optimize_random(objective, sampler, n_trials=40, seed=7)
    assert a["best_value"] == b["best_value"]

    de = optimize_differential_evolution(
        objective, bounds, population_size=8, generations=8, seed=7
    )
    assert de["best_value"] > -0.5
    assert de["trials"] == 8 + (8 * 8)
