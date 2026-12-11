"""Numerical no-static-arbitrage diagnostics for raw SVI volatility slices.

The butterfly check samples the Gatheral-Jacquier g(k) condition on an
explicit finite log-forward-moneyness grid. It is a numerical diagnostic,
not a formal global proof. Calendar checks compare total variance at common
log-forward-moneyness points across synchronized expiry slices.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _params(value: Any) -> tuple[float, float, float, float, float] | None:
    if isinstance(value, dict):
        raw = [value.get(key) for key in ("a", "b", "rho", "m", "sigma")]
    elif isinstance(value, (tuple, list)) and len(value) == 5:
        raw = list(value)
    else:
        return None

    a = _num(raw[0])
    b = _num(raw[1])
    rho = _num(raw[2])
    m = _num(raw[3])
    sigma = _num(raw[4])
    if a is None or b is None or rho is None or m is None or sigma is None:
        return None
    return a, b, rho, m, sigma


def _total_variance(
    params: tuple[float, float, float, float, float], k: float
) -> float:
    a, b, rho, m, sigma = params
    x = k - m
    return a + b * (rho * x + math.sqrt(x * x + sigma * sigma))


def svi_static_arbitrage_check(
    params: Any,
    *,
    k_min: float = -1.0,
    k_max: float = 1.0,
    grid_points: int = 401,
    tolerance: float = 1e-8,
) -> dict[str, Any]:
    """Check raw-SVI variance positivity, Lee wing slopes and butterfly g(k).

    The butterfly inequality is evaluated on a finite grid. Passing means
    that all sampled points satisfy the condition within the given tolerance.
    """
    fitted = _params(params)
    low = _num(k_min)
    high = _num(k_max)
    tol = _num(tolerance)
    try:
        points = int(grid_points)
    except (TypeError, ValueError, OverflowError):
        return {"status": "INVALID_INPUT", "static_arbitrage_free": False}

    if (
        fitted is None
        or low is None
        or high is None
        or tol is None
        or points < 3
        or points > 10001
        or high <= low
        or tol < 0.0
    ):
        return {"status": "INVALID_INPUT", "static_arbitrage_free": False}

    a, b, rho, m, sigma = fitted
    if b < 0.0 or abs(rho) >= 1.0 or sigma <= 0.0:
        return {
            "status": "INVALID_PARAMETERS",
            "static_arbitrage_free": False,
            "parameter_constraints": {
                "b_nonnegative": b >= 0.0,
                "abs_rho_below_one": abs(rho) < 1.0,
                "sigma_positive": sigma > 0.0,
            },
        }

    minimum_total_variance = a + b * sigma * math.sqrt(1.0 - rho * rho)
    left_wing_slope = b * (1.0 - rho)
    right_wing_slope = b * (1.0 + rho)
    min_grid_variance = math.inf
    min_butterfly_g = math.inf
    violations = 0

    for index in range(points):
        k = low + (high - low) * index / (points - 1)
        x = k - m
        root = math.sqrt(x * x + sigma * sigma)
        variance = a + b * (rho * x + root)
        first = b * (rho + x / root)
        second = b * sigma * sigma / (root**3)
        min_grid_variance = min(min_grid_variance, variance)
        if variance <= 0.0:
            butterfly_g = -math.inf
        else:
            butterfly_g = (
                (1.0 - k * first / (2.0 * variance)) ** 2
                - 0.25 * first * first * (1.0 / variance + 0.25)
                + 0.5 * second
            )
        min_butterfly_g = min(min_butterfly_g, butterfly_g)
        if not math.isfinite(butterfly_g) or butterfly_g < -tol:
            violations += 1

    positive_variance = minimum_total_variance > 0.0 and min_grid_variance > 0.0
    left_lee_ok = left_wing_slope <= 2.0 + tol
    right_lee_ok = right_wing_slope <= 2.0 + tol
    butterfly_ok = violations == 0
    checks = {
        "positive_total_variance": positive_variance,
        "lee_left_wing": left_lee_ok,
        "lee_right_wing": right_lee_ok,
        "butterfly_on_grid": butterfly_ok,
    }
    return {
        "status": "OK",
        "static_arbitrage_free": all(checks.values()),
        "checks": checks,
        "minimum_total_variance_analytic": minimum_total_variance,
        "minimum_total_variance_on_grid": min_grid_variance,
        "minimum_butterfly_g": min_butterfly_g,
        "butterfly_violations": violations,
        "wing_slopes": {"left": left_wing_slope, "right": right_wing_slope},
        "checked_k_range": [low, high],
        "grid_points": points,
        "tolerance": tol,
        "method": "RAW_SVI_GATHERAL_JACQUIER_DISCRETE_GRID",
        "limitation": "finite-grid diagnostic; not a global proof or calendar check",
    }


def svi_calendar_arbitrage_check(
    slices: Iterable[dict[str, Any]],
    *,
    k_min: float = -1.0,
    k_max: float = 1.0,
    grid_points: int = 201,
    tolerance: float = 1e-8,
) -> dict[str, Any]:
    """Check non-decreasing total variance across ordered expiries.

    Each input slice must provide `dte_days` and raw-SVI `params`. Slices
    must refer to synchronized forwards and comparable expiry conventions.
    """
    low = _num(k_min)
    high = _num(k_max)
    tol = _num(tolerance)
    try:
        points = int(grid_points)
        raw_slices = list(slices)
    except (TypeError, ValueError, OverflowError):
        return {"status": "INVALID_INPUT", "calendar_arbitrage_free": False}
    if (
        low is None
        or high is None
        or tol is None
        or high <= low
        or points < 3
        or points > 10001
        or tol < 0.0
    ):
        return {"status": "INVALID_INPUT", "calendar_arbitrage_free": False}

    clean: list[tuple[float, tuple[float, float, float, float, float]]] = []
    for row in raw_slices:
        if not isinstance(row, dict):
            continue
        dte = _num(row.get("dte_days"))
        params = _params(row.get("params"))
        if dte is None or dte <= 0.0 or params is None:
            return {"status": "INVALID_SLICE", "calendar_arbitrage_free": False}
        a, b, rho, _m, sigma = params
        minimum_variance = a + b * sigma * math.sqrt(1.0 - rho * rho)
        if b < 0.0 or abs(rho) >= 1.0 or sigma <= 0.0 or minimum_variance <= 0.0:
            return {"status": "INVALID_SLICE", "calendar_arbitrage_free": False}
        clean.append((dte, params))

    clean.sort(key=lambda item: item[0])
    if len(clean) < 2:
        return {
            "status": "INSUFFICIENT_DATA",
            "calendar_arbitrage_free": False,
            "slices": len(clean),
        }
    if any(clean[index][0] == clean[index - 1][0] for index in range(1, len(clean))):
        return {"status": "DUPLICATE_MATURITY", "calendar_arbitrage_free": False}

    minimum_increment = math.inf
    violations = 0
    comparisons = 0
    for short_index in range(len(clean) - 1):
        short_params = clean[short_index][1]
        long_params = clean[short_index + 1][1]
        for index in range(points):
            k = low + (high - low) * index / (points - 1)
            increment = _total_variance(long_params, k) - _total_variance(
                short_params, k
            )
            minimum_increment = min(minimum_increment, increment)
            comparisons += 1
            if not math.isfinite(increment) or increment < -tol:
                violations += 1

    return {
        "status": "OK",
        "calendar_arbitrage_free": violations == 0,
        "slices": len(clean),
        "comparisons": comparisons,
        "violations": violations,
        "minimum_total_variance_increment": minimum_increment,
        "checked_k_range": [low, high],
        "grid_points": points,
        "tolerance": tol,
        "method": "TOTAL_VARIANCE_MONOTONICITY_ON_COMMON_K_GRID",
        "limitation": "finite-grid check; synchronized forwards and exact expiries are required",
    }


__all__ = ["svi_calendar_arbitrage_check", "svi_static_arbitrage_check"]
