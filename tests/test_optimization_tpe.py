import pytest

optuna = pytest.importorskip("optuna")

from src.optimization_lab import optimize_tpe


def test_tpe_finds_reproducible_best_region():
    def objective(params):
        return -((params["x"] - 1.25) ** 2) - ((params["y"] + 0.2) ** 2)

    def suggest(trial):
        return {
            "x": trial.suggest_float("x", 0.0, 2.0),
            "y": trial.suggest_float("y", -1.0, 1.0),
        }

    first = optimize_tpe(objective, suggest, n_trials=24, seed=7)
    second = optimize_tpe(objective, suggest, n_trials=24, seed=7)

    assert first["trials"] == 24
    assert first["best_value"] == second["best_value"]
    assert first["best_params"] == second["best_params"]
    assert first["best_value"] > -0.5
