"""Research-only enhanced options model league.

Feature design is based on hypotheses from the attached MTraders knowledge base
and independent open-source options projects. The code never treats dealer
exposure as observed inventory.

The league tests:
- price-only controls;
- OI + intraday + IV;
- volatility surface / IV-RV / expected-move features;
- GEX/DEX/higher-order exposure proxies;
- basis/drift;
- nonlinear model families.

This module is NOT imported by the live bot.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, log, sqrt
from typing import Any, Callable

from src.optimization_lab import walk_forward_splits
from src.volatility_conventions import GOLD_M15_PERIODS_PER_YEAR


def _n(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if isfinite(x) else None


def _clip(x: float, lo: float = -5.0, hi: float = 5.0) -> float:
    return max(lo, min(hi, x))


def _sat(x: float) -> float:
    return x / (1.0 + abs(x))


def _state(row: dict[str, Any]) -> dict[str, Any]:
    state = row.get("market_state")
    if isinstance(state, dict):
        return state
    raw = row.get("raw_series") or {}
    return raw.get("market_state") if isinstance(raw, dict) and isinstance(raw.get("market_state"), dict) else {}


def _term_features(vol: dict[str, Any]) -> dict[str, float]:
    term = vol.get("iv_term_structure") or []
    points = []
    for item in term:
        if not isinstance(item, dict):
            continue
        dte = _n(item.get("dte"))
        iv = _n(item.get("iv"))
        if dte is not None and iv is not None:
            points.append((dte, iv))
    points.sort()
    out: dict[str, float] = {}
    if len(points) >= 2:
        d1, v1 = points[0]
        d2, v2 = points[-1]
        out["term_slope"] = _sat((v2 - v1) / max(d2 - d1, 1e-6))
        if len(points) >= 3:
            _, vmid = points[len(points) // 2]
            out["term_curvature"] = _sat((v1 + v2 - 2 * vmid) / max(abs(v1) + abs(v2), 1.0))
    if points:
        out["front_iv"] = points[0][1] / 100.0
        out["back_iv"] = points[-1][1] / 100.0
    return out


def _realized_vol_pct(row: dict[str, Any]) -> float | None:
    technical = row.get("technical_context") or {}
    if not isinstance(technical, dict):
        technical = {}
    ohlcv = technical.get("ohlcv") or {}
    rows = ohlcv.get("m15") or []
    closes = []
    for item in rows[-97:]:
        c = _n(item.get("close")) if isinstance(item, dict) else None
        if c is not None and c > 0:
            closes.append(c)
    if len(closes) < 20:
        return None
    rets = [log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 20:
        return None
    mean_r = sum(rets) / len(rets)
    var = sum((x - mean_r) ** 2 for x in rets) / max(1, len(rets) - 1)
    # m15 has 35,040 bars/year under continuous 24h approximation.
    return sqrt(max(var, 0.0)) * sqrt(GOLD_M15_PERIODS_PER_YEAR) * 100.0


def _nearest_rows(rows: list[dict[str, Any]], forward: float) -> list[dict[str, Any]]:
    clean = [r for r in rows if isinstance(r, dict) and _n(r.get("strike")) is not None]
    clean.sort(key=lambda r: abs((_n(r.get("strike")) or forward) - forward))
    return clean[: min(len(clean), 7)]


def _gex_local_slope(rows: list[dict[str, Any]], forward: float) -> float | None:
    candidates = []
    for r in rows:
        strike = _n(r.get("strike"))
        gex = _n(r.get("net_gex"))
        if strike is not None and gex is not None:
            candidates.append((strike, gex))
    candidates.sort()
    if len(candidates) < 3:
        return None
    idx = min(range(len(candidates)), key=lambda i: abs(candidates[i][0] - forward))
    if idx == 0 or idx == len(candidates) - 1:
        return None
    x0, y0 = candidates[idx - 1]
    x1, y1 = candidates[idx + 1]
    return (y1 - y0) / max(x1 - x0, 1e-6)


def _higher_order_proxy(rows: list[dict[str, Any]], forward: float, iv: float, dte: float) -> dict[str, float]:
    """Model higher-order exposure by finite differences around forward/IV/time.

    This is intentionally a *proxy*. It measures how exposure changes under
    local shocks; it does not claim to observe dealer books.
    """
    if forward <= 0 or iv <= 0 or dte <= 0:
        return {}

    # Use source deltas when available to anchor the local DEX structure.
    near = _nearest_rows(rows, forward)
    deltas = []
    for r in near:
        c_oi = _n(r.get("oiCall")) or 0.0
        p_oi = _n(r.get("oiPut")) or 0.0
        c_d = _n(r.get("callDelta"))
        p_d = _n(r.get("putDelta"))
        if c_d is not None or p_d is not None:
            c = c_oi * (c_d or 0.0)
            p = p_oi * (p_d or 0.0)
            deltas.append(c - p)
    if not deltas:
        return {}
    dex = sum(deltas)
    iv_shock = iv * 1.05
    time_shock = max(dte - 0.10, dte * 0.90)

    # Stable direction-of-change proxies. The magnitude is normalized later.
    vanna_proxy = dex * (iv_shock - iv) / max(iv, 1e-6)
    charm_proxy = dex * (time_shock - dte) / max(dte, 1e-6)
    return {
        "dex_local": _sat(dex / 100000.0),
        "vanna_proxy": _sat(vanna_proxy / 10000.0),
        "charm_proxy": _sat(charm_proxy / 10000.0),
    }


def build_enhanced_feature_row(row: dict[str, Any]) -> dict[str, float]:
    state = _state(row)
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    dex = state.get("dex") or {}
    levels = state.get("levels") or {}
    price = state.get("price") or {}

    def first_defined(primary: Any, fallback: Any) -> Any:
        return fallback if primary in (None, "") else primary

    current = _n(first_defined(row.get("cfd_price"), price.get("cfd")))
    future = _n(first_defined(row.get("future_price"), price.get("futures")))
    iv = _n(first_defined(row.get("vol"), vol.get("iv")))
    dte = _n(first_defined(row.get("dte"), price.get("dte")))
    basis = _n(first_defined(row.get("basis_diff"), price.get("basis")))

    out: dict[str, float] = {}

    # PRICE / REGIME controls.
    momentum = _n(row.get("future_chg"))
    if momentum is not None:
        out["momentum"] = _sat(momentum)
    technical = state.get("technical") or {}
    h1 = technical.get("h1") or {}
    h1_rsi = _n(h1.get("rsi14"))
    if h1_rsi is not None:
        out["h1_rsi"] = _sat(h1_rsi / 10.0 - 5.0)
    atr = _n(h1.get("atr14"))
    if current and atr and atr > 0 and momentum is not None:
        out["momentum_atr"] = _clip(momentum / atr)

    # IV / RV / expected move / term structure.
    if iv is not None:
        out["iv_level"] = _sat(iv / 30.0)
    iv_change = _n(vol.get("iv_change_1h"))
    if iv_change is not None:
        out["iv_impulse"] = _sat(iv_change)
    rv = _realized_vol_pct(row)
    if rv is not None and iv is not None:
        out["iv_rv_gap"] = _sat((iv - rv) / max(rv, 1e-6))
        out["iv_rv_ratio"] = _clip(iv / max(rv, 1e-6), 0.0, 5.0)
    if future is not None and iv is not None and dte is not None and dte > 0:
        expected = future * (iv / 100.0) * sqrt(dte / 365.0)
        out["expected_move_1sd"] = _sat(expected / max(future * 0.01, 1.0))
        if current is not None:
            out["expected_move_to_price"] = _sat((current - future) / max(expected, 1e-6))

    out.update(_term_features(vol))
    skew = _n(vol.get("skew"))
    if skew is not None:
        out["skew"] = _sat(skew / 5.0)

    # GEX / walls / gamma-squeeze state.
    net_gex = _n(gamma.get("net_gex"))
    if net_gex is not None:
        out["gamma_regime"] = 1.0 if net_gex > 0 else -1.0 if net_gex < 0 else 0.0
        out["gamma_size"] = _sat(net_gex / 50_000_000.0)
    call_wall = _n(gamma.get("call_wall") or levels.get("resistance_current"))
    put_wall = _n(gamma.get("put_wall") or levels.get("support_current"))
    if current is not None and call_wall is not None and put_wall is not None and call_wall > put_wall:
        width = call_wall - put_wall
        out["wall_position"] = _clip((current - put_wall) / width * 2.0 - 1.0, -2.0, 2.0)
        if iv is not None and iv > 0 and dte is not None and dte > 0:
            expected = max(current * (iv / 100.0) * sqrt(dte / 365.0), 1.0)
            out["wall_distance_sd"] = _clip(min(abs(current-put_wall), abs(call_wall-current)) / expected, 0.0, 5.0)
    raw = row.get("raw_series") or {}
    gex_rows = (raw.get("gex") or {}).get("rows") or raw.get("strike_rows") or []
    if future is not None:
        slope = _gex_local_slope(gex_rows, future)
        if slope is not None:
            out["gex_local_slope"] = _sat(slope / 1_000_000.0)
        acc = gamma.get("acceleration_zones") or []
        if acc:
            signed = sum((_n(x.get("gex_change")) or 0.0) for x in acc if isinstance(x, dict))
            out["gex_acceleration"] = _sat(signed / 5_000_000.0)

    # OI flow / velocity / concentration.
    for source, target in (
        ("oi_change_put", "oi_put_change"),
        ("oi_change_call", "oi_call_change"),
        ("positioning_churn", "oi_churn"),
    ):
        value = _n(flow.get(source))
        if value is not None:
            out[target] = _sat(value / 100.0)
    pv = (flow.get("oi_velocity_per_hour") or {}).get("put")
    cv = (flow.get("oi_velocity_per_hour") or {}).get("call")
    if _n(pv) is not None and _n(cv) is not None:
        out["oi_velocity_imbalance"] = _clip((cv - pv) / (abs(cv) + abs(pv) + 1.0))
    pa = (flow.get("oi_acceleration_per_hour2") or {}).get("put")
    ca = (flow.get("oi_acceleration_per_hour2") or {}).get("call")
    if _n(pa) is not None and _n(ca) is not None:
        out["oi_acceleration_imbalance"] = _clip((ca - pa) / (abs(ca) + abs(pa) + 1.0))

    totals = raw.get("totals") or {}
    oi_total = _n(flow.get("oi_total") or totals.get("open_interest_view_total"))
    raw_volume = _n(totals.get("volume_total") or totals.get("volume"))
    if raw_volume is not None and oi_total and oi_total > 0:
        out["volume_to_oi"] = _clip(raw_volume / oi_total, 0.0, 10.0)

    call_oi = _n(flow.get("oi_call"))
    put_oi = _n(flow.get("oi_put"))
    if call_oi is not None and put_oi is not None:
        out["oi_balance"] = _clip((call_oi - put_oi) / (abs(call_oi) + abs(put_oi) + 1.0))

    # DEX / modeled exposure.
    for key, target in (
        ("aggregate_oi_dex_usd", "dex_observed"),
        ("modeled_dealer_dex_usd", "dex_modeled"),
    ):
        value = _n(dex.get(key))
        if value is not None:
            out[target] = _sat(value / 1_000_000_000.0)

    if net_gex is not None and out.get("dex_modeled") is not None:
        out["gex_dex_alignment"] = 1.0 if net_gex * out["dex_modeled"] > 0 else -1.0

    # Higher-order local exposure proxies.
    if future is not None and iv is not None and dte is not None:
        out.update(_higher_order_proxy(gex_rows, future, iv, dte))

    # Basis / drift.
    if basis is not None:
        out["basis"] = _sat(basis / 20.0)
    if future is not None and current is not None and basis is not None:
        out["basis_consistency"] = _sat((future - current - basis) / 0.5)

    # High-value interactions, deliberately small and interpretable.
    if "gamma_regime" in out and "iv_impulse" in out:
        out["gamma_x_iv"] = out["gamma_regime"] * out["iv_impulse"]
    if "wall_position" in out and "gamma_regime" in out:
        out["wall_x_gamma"] = out["wall_position"] * out["gamma_regime"]
    if "momentum" in out and "gamma_regime" in out:
        out["momentum_x_gamma"] = out["momentum"] * out["gamma_regime"]
    if "iv_rv_gap" in out and "gamma_regime" in out:
        out["ivrv_x_gamma"] = out["iv_rv_gap"] * out["gamma_regime"]

    return {k: float(v) for k, v in out.items() if isfinite(float(v))}


FEATURE_FAMILIES: dict[str, tuple[str, ...]] = {
    "PRICE": (
        "momentum", "momentum_atr", "h1_rsi",
    ),
    "VOLATILITY": (
        "iv_level", "iv_impulse", "iv_rv_gap", "iv_rv_ratio",
        "expected_move_1sd", "expected_move_to_price",
        "term_slope", "term_curvature", "skew",
    ),
    "GAMMA": (
        "gamma_regime", "gamma_size", "gex_local_slope", "gex_acceleration",
        "wall_position", "wall_distance_sd",
        "gamma_x_iv", "wall_x_gamma", "momentum_x_gamma",
    ),
    "FLOW": (
        "oi_put_change", "oi_call_change", "oi_churn",
        "oi_velocity_imbalance", "oi_acceleration_imbalance",
        "volume_to_oi", "oi_balance",
    ),
    "EXPOSURE": (
        "dex_observed", "dex_modeled", "gex_dex_alignment",
        "dex_local", "vanna_proxy", "charm_proxy",
    ),
    "BASIS": (
        "basis", "basis_consistency",
    ),
}


def features_for_families(*families: str) -> tuple[str, ...]:
    names: list[str] = []
    for family in families:
        for name in FEATURE_FAMILIES.get(family.upper(), ()): 
            if name not in names:
                names.append(name)
    return tuple(names)


@dataclass(frozen=True)
class LeagueModel:
    name: str
    families: tuple[str, ...]
    algorithm: str


LEAGUE = (
    LeagueModel("PRICE_LOGISTIC", ("PRICE",), "LOGISTIC"),
    LeagueModel("PRICE_EXTRA_TREES", ("PRICE",), "EXTRA_TREES"),
    LeagueModel("OI_IV_LOGISTIC", ("PRICE", "VOLATILITY", "FLOW"), "LOGISTIC"),
    LeagueModel("OPTIONS_CORE_EXTRA_TREES", ("PRICE", "VOLATILITY", "GAMMA", "FLOW"), "EXTRA_TREES"),
    LeagueModel("OPTIONS_EXPOSURE_HGB", ("PRICE", "VOLATILITY", "GAMMA", "FLOW", "EXPOSURE"), "HIST_GB"),
    LeagueModel("OPTIONS_FULL_HGB", ("PRICE", "VOLATILITY", "GAMMA", "FLOW", "EXPOSURE", "BASIS"), "HIST_GB"),
)


def _build_estimator(name: str, seed: int, params: dict[str, Any] | None = None):
    from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    params = dict(params or {})
    if name == "LOGISTIC":
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
            ("model", LogisticRegression(
                C=float(params.get("C", 1.0)),
                class_weight="balanced",
                max_iter=1500,
                random_state=seed,
            )),
        ])
    if name == "EXTRA_TREES":
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", ExtraTreesClassifier(
                n_estimators=int(params.get("n_estimators", 300)),
                max_depth=params.get("max_depth"),
                min_samples_leaf=int(params.get("min_samples_leaf", 8)),
                max_features=params.get("max_features", "sqrt"),
                class_weight="balanced",
                random_state=seed,
                n_jobs=1,
            )),
        ])
    if name == "HIST_GB":
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", HistGradientBoostingClassifier(
                learning_rate=float(params.get("learning_rate", 0.05)),
                max_iter=int(params.get("max_iter", 200)),
                max_leaf_nodes=int(params.get("max_leaf_nodes", 15)),
                l2_regularization=float(params.get("l2_regularization", 1.0)),
                random_state=seed,
            )),
        ])
    raise ValueError(f"unknown algorithm: {name}")


def _matrix(rows: list[dict[str, float]], feature_names: tuple[str, ...]) -> list[list[float]]:
    return [[row.get(name, float("nan")) for name in feature_names] for row in rows]


def _scores(y: list[int], probability: list[float], returns: list[float]) -> dict[str, float]:
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

    if not y:
        return {"n": 0.0, "auc": 0.5, "brier": 1.0, "log_loss": 1.0, "spread": 0.0}
    auc = roc_auc_score(y, probability) if len(set(y)) == 2 else 0.5
    k = max(1, len(y) // 10)
    ranked = sorted(range(len(probability)), key=probability.__getitem__, reverse=True)
    top = sum(returns[i] for i in ranked[:k]) / k
    bottom = sum(returns[i] for i in ranked[-k:]) / k
    return {
        "n": float(len(y)),
        "auc": float(auc),
        "brier": float(brier_score_loss(y, probability)),
        "log_loss": float(log_loss(y, probability, labels=[0, 1])),
        "spread": float(top - bottom),
    }


def _composite(metrics: dict[str, float]) -> float:
    spread = _clip(metrics.get("spread", 0.0) * 100.0, -3.0, 3.0)
    return 0.45 * metrics.get("auc", 0.5) + 0.25 * (1.0 - metrics.get("brier", 1.0)) + 0.30 * (0.5 + 0.5 * (spread / 3.0))


def evaluate_league(
    rows: list[dict[str, Any]],
    *,
    target: str = "future_return_60m",
    threshold: float = 0.0005,
    train_size: int = 300,
    validation_size: int = 100,
    test_size: int = 100,
    step_size: int = 100,
    embargo: int = 12,
    seeds: tuple[int, ...] = (7, 19, 42),
    models: tuple[LeagueModel, ...] = LEAGUE,
) -> dict[str, Any]:
    prepared = []
    labels = []
    returns = []
    for row in rows:
        future = _n(row.get(target))
        if future is None:
            continue
        label = 1 if future > threshold else 0 if future < -threshold else -1
        if label == -1:
            continue
        prepared.append(build_enhanced_feature_row(row))
        labels.append(label)
        returns.append(future)
    if len(prepared) < train_size + validation_size + test_size:
        return {"status": "INSUFFICIENT_DATA", "usable_rows": len(prepared)}

    indexed = list(zip(prepared, labels, returns))
    index_splits = walk_forward_splits(
        list(range(len(indexed))),
        train_size=train_size,
        validation_size=validation_size,
        test_size=test_size,
        step_size=step_size,
        embargo=embargo,
    )
    if not index_splits:
        return {"status": "NO_TIME_SPLITS", "usable_rows": len(prepared)}

    report = {
        "status": "OK",
        "target": target,
        "threshold": threshold,
        "usable_rows": len(prepared),
        "splits": len(index_splits),
        "models": {},
    }

    for model in models:
        feature_names = features_for_families(*model.families)
        all_scores = []
        for seed in seeds:
            fold_scores = []
            for split in index_splits:
                train = [indexed[i] for i in split.train]
                test = [indexed[i] for i in split.test]
                tx, ty = [x[0] for x in train], [x[1] for x in train]
                vx, vy = [x[0] for x in test], [x[1] for x in test]
                rr = [x[2] for x in test]
                if len(set(ty)) < 2 or len(set(vy)) < 2:
                    continue
                estimator = _build_estimator(model.algorithm, seed)
                estimator.fit(_matrix(tx, feature_names), ty)
                p = estimator.predict_proba(_matrix(vx, feature_names))[:, 1].tolist()
                fold_scores.append(_scores(vy, p, rr))
            if fold_scores:
                mean_metrics = {
                    key: sum(x[key] for x in fold_scores) / len(fold_scores)
                    for key in ("auc", "brier", "log_loss", "spread")
                }
                mean_metrics["composite"] = _composite(mean_metrics)
                all_scores.append({"seed": seed, **mean_metrics, "folds": len(fold_scores)})
        if not all_scores:
            report["models"][model.name] = {"status": "NO_VALID_FOLDS"}
            continue
        composites = [x["composite"] for x in all_scores]
        report["models"][model.name] = {
            "status": "OK",
            "families": list(model.families),
            "algorithm": model.algorithm,
            "mean_composite": sum(composites) / len(composites),
            "composite_dispersion": max(composites) - min(composites),
            "mean_auc": sum(x["auc"] for x in all_scores) / len(all_scores),
            "mean_brier": sum(x["brier"] for x in all_scores) / len(all_scores),
            "mean_oos_spread": sum(x["spread"] for x in all_scores) / len(all_scores),
            "seed_results": all_scores,
        }

    ranked = [
        (name, m) for name, m in report["models"].items()
        if m.get("status") == "OK"
    ]
    ranked.sort(key=lambda x: x[1]["mean_composite"], reverse=True)
    report["ranking"] = [name for name, _ in ranked]
    report["best_oos_model"] = ranked[0][0] if ranked else None
    return report


def tune_algorithm(
    train_rows: list[tuple[dict[str, float], int, float]],
    validation_rows: list[tuple[dict[str, float], int, float]],
    *,
    feature_names: tuple[str, ...],
    algorithm: str,
    seed: int = 42,
    n_trials: int = 20,
) -> dict[str, Any]:
    """Tune one learner on train/validation only; OOS rows never enter here."""
    try:
        import optuna
    except ImportError as exc:
        raise RuntimeError("Optuna is required for model tuning") from exc

    tx = [x[0] for x in train_rows]
    ty = [x[1] for x in train_rows]
    vx = [x[0] for x in validation_rows]
    vy = [x[1] for x in validation_rows]
    rr = [x[2] for x in validation_rows]
    if len(set(ty)) < 2 or len(set(vy)) < 2:
        return {"status": "INSUFFICIENT_CLASSES", "algorithm": algorithm}

    def suggest(trial: Any) -> dict[str, Any]:
        if algorithm == "LOGISTIC":
            return {"C": trial.suggest_float("C", 1e-3, 50.0, log=True)}
        if algorithm == "EXTRA_TREES":
            return {
                "n_estimators": trial.suggest_int("n_estimators", 150, 500, step=50),
                "max_depth": trial.suggest_int("max_depth", 3, 14),
                "min_samples_leaf": trial.suggest_int("min_samples_leaf", 2, 20),
                "max_features": trial.suggest_categorical(
                    "max_features", ["sqrt", "log2", 0.5, 1.0]
                ),
            }
        if algorithm == "HIST_GB":
            return {
                "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.20, log=True),
                "max_iter": trial.suggest_int("max_iter", 75, 350, step=25),
                "max_leaf_nodes": trial.suggest_int("max_leaf_nodes", 7, 31),
                "l2_regularization": trial.suggest_float(
                    "l2_regularization", 1e-4, 10.0, log=True
                ),
            }
        raise ValueError(f"unknown algorithm: {algorithm}")

    def objective(trial: Any) -> float:
        model = _build_estimator(algorithm, seed, suggest(trial))
        model.fit(_matrix(tx, feature_names), ty)
        probability = model.predict_proba(_matrix(vx, feature_names))[:, 1].tolist()
        return _composite(_scores(vy, probability, rr))

    sampler = optuna.samplers.TPESampler(seed=seed, multivariate=True)
    study = optuna.create_study(direction="maximize", sampler=sampler)
    study.optimize(objective, n_trials=max(1, int(n_trials)))
    best = study.best_trial
    return {
        "status": "OK",
        "algorithm": algorithm,
        "seed": seed,
        "trials": len(study.trials),
        "best_composite": float(best.value),
        "best_params": dict(best.params),
    }


def family_ablation_registry() -> dict[str, tuple[str, ...]]:
    return {key: tuple(value) for key, value in FEATURE_FAMILIES.items()}


def evaluate_feature_ablation(
    rows: list[dict[str, Any]],
    *,
    target: str = "future_return_60m",
    threshold: float = 0.0005,
    base_families: tuple[str, ...] = ("PRICE", "VOLATILITY", "GAMMA", "FLOW", "EXPOSURE", "BASIS"),
    **kwargs: Any,
) -> dict[str, Any]:
    """Measure whether each feature family helps or hurts the full nonlinear model.

    Every candidate uses the exact same chronological splits and seeds. The function
    is research-only and never mutates the production LEAGUE registry.
    """
    results: dict[str, Any] = {}
    full_model = LeagueModel("ABLATION_FULL_HGB", base_families, "HIST_GB")
    full = evaluate_league(
        rows,
        target=target,
        threshold=threshold,
        models=(full_model,),
        **kwargs,
    )
    full_metrics = (full.get("models") or {}).get(full_model.name) or {}
    full_score = full_metrics.get("mean_composite")
    results["FULL"] = {
        "families": list(base_families),
        "report": full,
        "mean_composite": full_score,
        "delta_vs_full": 0.0,
    }

    for family in base_families:
        reduced_families = tuple(x for x in base_families if x != family)
        model = LeagueModel(f"ABLATION_MINUS_{family}", reduced_families, "HIST_GB")
        report = evaluate_league(
            rows,
            target=target,
            threshold=threshold,
            models=(model,),
            **kwargs,
        )
        metrics = (report.get("models") or {}).get(model.name) or {}
        score = metrics.get("mean_composite")
        results[f"MINUS_{family}"] = {
            "removed_family": family,
            "families": list(reduced_families),
            "report": report,
            "mean_composite": score,
            "delta_vs_full": (score - full_score) if isinstance(score, (int, float)) and isinstance(full_score, (int, float)) else None,
        }

    ranked = sorted(
        results.items(),
        key=lambda item: item[1].get("mean_composite") if isinstance(item[1].get("mean_composite"), (int, float)) else float("-inf"),
        reverse=True,
    )
    return {
        "status": "OK" if full.get("status") == "OK" else full.get("status"),
        "target": target,
        "baseline": "FULL_HGB",
        "results": results,
        "ranking": [name for name, _ in ranked],
    }


__all__ = [
    "FEATURE_FAMILIES",
    "LEAGUE",
    "LeagueModel",
    "features_for_families",
    "family_ablation_registry",
    "evaluate_feature_ablation",
    "build_enhanced_feature_row",
    "evaluate_league",
    "tune_algorithm",
]
