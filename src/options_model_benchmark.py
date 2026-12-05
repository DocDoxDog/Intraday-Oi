"""Research-only model comparison for options-derived market features.

The benchmark treats options as a feature set, not as a magical directional
oracle. It compares price-only, gamma-conditioned, volatility, OI, and full
feature families using chronological out-of-sample splits.

No production parameter is changed by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any

from src.optimization_lab import TimeSplit, walk_forward_splits


@dataclass(frozen=True)
class ModelSpec:
    name: str
    features: tuple[str, ...]


MODEL_SPECS = (
    ModelSpec("PRICE_ONLY", ("momentum",)),
    ModelSpec("GEX_CONDITIONED", ("momentum", "gamma_regime", "momentum_x_gamma")),
    ModelSpec("WALLS", ("momentum", "wall_position", "wall_distance")),
    ModelSpec("VOLATILITY", ("momentum", "iv_impulse", "dte_stress", "term_slope")),
    ModelSpec("OI_FLOW", ("momentum", "oi_imbalance", "oi_activity")),
    ModelSpec(
        "OPTIONS_CORE",
        ("momentum", "gamma_regime", "momentum_x_gamma", "wall_position",
         "iv_impulse", "oi_imbalance"),
    ),
    ModelSpec(
        "OPTIONS_FULL",
        ("momentum", "gamma_regime", "momentum_x_gamma", "wall_position",
         "wall_distance", "iv_impulse", "dte_stress", "term_slope",
         "oi_imbalance", "oi_activity", "basis_state"),
    ),
)


def _n(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if isfinite(x) else None


def _clip(x: float, lo: float = -3.0, hi: float = 3.0) -> float:
    return max(lo, min(hi, x))


def _tanh_like(x: float) -> float:
    # Avoid a scipy dependency for feature normalization.
    return x / (1.0 + abs(x))


def _state_feature(row: dict[str, Any], key: str) -> float | None:
    state = row.get("market_state") or {}
    if not isinstance(state, dict):
        return None
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    levels = state.get("levels") or {}
    current = _n(row.get("cfd_price"))
    if key == "momentum":
        change = _n(row.get("future_chg"))
        if change is None:
            change = _n(((state.get("history") or {}).get("1h") or {}).get("price"))
        return _tanh_like((change or 0.0) / max(abs(current or 1.0), 1.0) * 100.0) if change is not None else None
    if key == "gamma_regime":
        gex = _n(gamma.get("net_gex"))
        return 1.0 if gex is not None and gex > 0 else -1.0 if gex is not None and gex < 0 else 0.0
    if key == "momentum_x_gamma":
        momentum = _state_feature(row, "momentum")
        gamma = _state_feature(row, "gamma_regime")
        return momentum * gamma if momentum is not None and gamma is not None else None
    if key == "wall_position":
        put_wall = _n(gamma.get("put_wall")) or _n(levels.get("support_current"))
        call_wall = _n(gamma.get("call_wall")) or _n(levels.get("resistance_current"))
        if current is None or put_wall is None or call_wall is None or call_wall <= put_wall:
            return None
        position = (current - put_wall) / (call_wall - put_wall)
        return _clip(position * 2.0 - 1.0, -2.0, 2.0)
    if key == "wall_distance":
        put_wall = _n(gamma.get("put_wall"))
        call_wall = _n(gamma.get("call_wall"))
        if current is None or put_wall is None or call_wall is None:
            return None
        distance = min(abs(current - put_wall), abs(call_wall - current))
        expected = max(_n(vol.get("iv")) or 1.0, 1.0)
        return _tanh_like(distance / expected)
    if key == "iv_impulse":
        change = _n(vol.get("iv_change_1h"))
        return _tanh_like(change) if change is not None else None
    if key == "dte_stress":
        dte = _n(row.get("dte"))
        return _clip(1.0 / max(dte or 999.0, 0.05), 0.0, 20.0) if dte is not None else None
    if key == "term_slope":
        term = vol.get("iv_term_structure") or []
        pts = [(_n(x.get("dte")), _n(x.get("iv"))) for x in term if isinstance(x, dict)]
        pts = [(d, iv) for d, iv in pts if d is not None and iv is not None]
        if len(pts) < 2:
            return None
        pts.sort()
        d1, v1 = pts[0]
        d2, v2 = pts[-1]
        return _tanh_like((v2 - v1) / max(d2 - d1, 1e-6)) if d2 != d1 else 0.0
    if key == "oi_imbalance":
        pc = _n(flow.get("oi_change_put"))
        cc = _n(flow.get("oi_change_call"))
        if pc is None or cc is None:
            return None
        return _clip((cc - pc) / (abs(cc) + abs(pc) + 1.0))
    if key == "oi_activity":
        pc = _n(flow.get("oi_change_put"))
        cc = _n(flow.get("oi_change_call"))
        if pc is None or cc is None:
            return None
        return _tanh_like(abs(pc) + abs(cc))
    if key == "basis_state":
        basis = _n(row.get("basis_diff"))
        return _tanh_like((basis or 0.0) / 10.0) if basis is not None else None
    return None


def build_feature_row(row: dict[str, Any]) -> dict[str, float]:
    market_state = row.get("market_state")
    if market_state is None and isinstance((row.get("raw_series") or {}).get("market_state"), dict):
        row = dict(row)
        row["market_state"] = (row.get("raw_series") or {}).get("market_state")
    out: dict[str, float] = {}
    for key in {feature for spec in MODEL_SPECS for feature in spec.features}:
        value = _state_feature(row, key)
        if value is not None and isfinite(value):
            out[key] = float(value)
    return out


def _prepare_xy(rows: list[dict[str, Any]], target: str, threshold: float) -> tuple[list[dict[str, float]], list[int], list[float]]:
    features: list[dict[str, float]] = []
    labels: list[int] = []
    returns: list[float] = []
    for row in rows:
        future_return = _n(row.get(target))
        if future_return is None or not isfinite(future_return):
            continue
        features.append(build_feature_row(row))
        labels.append(1 if future_return > threshold else 0 if future_return < -threshold else -1)
        returns.append(future_return)
    keep = [i for i, y in enumerate(labels) if y != -1]
    return [features[i] for i in keep], [labels[i] for i in keep], [returns[i] for i in keep]


def _fit_predict(
    train_x: list[dict[str, float]],
    train_y: list[int],
    test_x: list[dict[str, float]],
    feature_names: tuple[str, ...],
    seed: int,
) -> tuple[list[float], Any]:
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    def _feature_dict(row: Any) -> dict[str, float]:
        if isinstance(row, dict):
            return row
        if isinstance(row, (tuple, list)) and row and isinstance(row[0], dict):
            return row[0]
        raise TypeError(f"expected feature mapping, got {type(row).__name__}")

    train_x = [_feature_dict(row) for row in train_x]
    test_x = [_feature_dict(row) for row in test_x]
    matrix = [[row.get(name, float("nan")) for name in feature_names] for row in train_x]
    test_matrix = [[row.get(name, float("nan")) for name in feature_names] for row in test_x]

    pipe = Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scale", StandardScaler()),
        ("model", LogisticRegression(
            C=1.0, class_weight="balanced", max_iter=1000, random_state=seed,
        )),
    ])
    pipe.fit(matrix, train_y)
    probability = pipe.predict_proba(test_matrix)[:, 1].tolist()
    return probability, pipe


def _metric(y: list[int], p: list[float], returns: list[float]) -> dict[str, float]:
    from sklearn.metrics import accuracy_score, brier_score_loss, roc_auc_score

    if not y:
        return {
            "n": 0.0, "auc": 0.5, "brier": 1.0, "accuracy": 0.0,
            "top_decile_return": 0.0, "bottom_decile_return": 0.0,
            "spread": 0.0,
        }
    auc = roc_auc_score(y, p) if len(set(y)) == 2 else 0.5
    predicted = [1 if x >= 0.5 else 0 for x in p]
    ranked = sorted(range(len(p)), key=p.__getitem__, reverse=True)
    k = max(1, len(ranked) // 10)
    top = sum(returns[i] for i in ranked[:k]) / k
    bottom = sum(returns[i] for i in ranked[-k:]) / k
    return {
        "n": float(len(y)),
        "auc": float(auc),
        "brier": float(brier_score_loss(y, p)),
        "accuracy": float(accuracy_score(y, predicted)),
        "top_decile_return": float(top),
        "bottom_decile_return": float(bottom),
        "spread": float(top - bottom),
    }


def evaluate_models(
    rows: list[dict[str, Any]],
    *,
    target: str = "future_return_60m",
    threshold: float = 0.0005,
    train_size: int = 250,
    validation_size: int = 100,
    test_size: int = 100,
    step_size: int = 100,
    embargo: int = 12,
    seeds: tuple[int, ...] = (7, 19, 42),
) -> dict[str, Any]:
    """Chronological model comparison with explicit OOS reporting."""
    prepared, labels, returns = _prepare_xy(rows, target, threshold)
    if len(prepared) < train_size + validation_size + test_size:
        return {
            "status": "INSUFFICIENT_DATA",
            "usable_rows": len(prepared),
            "minimum_rows": train_size + validation_size + test_size,
        }

    indexed = list(zip(prepared, labels, returns))
    # Split on integer positions, then map back to observations. This keeps
    # the CV splitter independent from tuple/dict observation representations.
    index_splits = walk_forward_splits(
        list(range(len(indexed))),
        train_size=train_size,
        validation_size=validation_size,
        test_size=test_size,
        step_size=step_size,
        embargo=embargo,
    )
    splits = [
        type(split)(
            train=tuple(indexed[i] for i in split.train),
            validation=tuple(indexed[i] for i in split.validation),
            test=tuple(indexed[i] for i in split.test),
        )
        for split in index_splits
    ]
    if not splits:
        return {"status": "NO_TIME_SPLITS", "usable_rows": len(prepared)}

    report: dict[str, Any] = {
        "status": "OK",
        "target": target,
        "threshold": threshold,
        "usable_rows": len(prepared),
        "splits": len(splits),
        "models": {},
    }
    for spec in MODEL_SPECS:
        seed_metrics = []
        for seed in seeds:
            fold_metrics = []
            for split in splits:
                train = list(split.train)
                test = list(split.test)
                tx = [x[0] for x in train]
                ty = [x[1] for x in train]
                vx = [x[0] for x in test]
                vy = [x[1] for x in test]
                rr = [x[2] for x in test]
                # Skip folds without both directions in train/test.
                if len(set(ty)) < 2 or len(set(vy)) < 2:
                    continue
                p, _ = _fit_predict(tx, ty, vx, spec.features, seed)
                fold_metrics.append(_metric(vy, p, rr))
            if fold_metrics:
                seed_metrics.append({
                    "seed": seed,
                    "auc": sum(x["auc"] for x in fold_metrics) / len(fold_metrics),
                    "brier": sum(x["brier"] for x in fold_metrics) / len(fold_metrics),
                    "accuracy": sum(x["accuracy"] for x in fold_metrics) / len(fold_metrics),
                    "spread": sum(x["spread"] for x in fold_metrics) / len(fold_metrics),
                    "folds": len(fold_metrics),
                })
        if not seed_metrics:
            report["models"][spec.name] = {"status": "NO_VALID_FOLDS"}
            continue
        aucs = [x["auc"] for x in seed_metrics]
        spreads = [x["spread"] for x in seed_metrics]
        report["models"][spec.name] = {
            "status": "OK",
            "features": list(spec.features),
            "mean_auc": sum(aucs) / len(aucs),
            "auc_dispersion": max(aucs) - min(aucs),
            "mean_oos_spread": sum(spreads) / len(spreads),
            "seed_results": seed_metrics,
        }

    ranked = [
        (name, metrics)
        for name, metrics in report["models"].items()
        if metrics.get("status") == "OK"
    ]
    ranked.sort(key=lambda item: (item[1]["mean_auc"], item[1]["mean_oos_spread"]), reverse=True)
    report["ranking"] = [name for name, _ in ranked]
    report["best_oos_model"] = ranked[0][0] if ranked else None
    return report


__all__ = ["ModelSpec", "MODEL_SPECS", "build_feature_row", "evaluate_models"]
