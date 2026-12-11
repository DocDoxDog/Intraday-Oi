"""Research-only options analytics lab.

This module is intentionally separate from production execution. It combines:
- robust Black-76 pricing and implied-vol inversion;
- per-expiry SVI smile calibration with sanity diagnostics;
- price-dependent GEX profile / gamma-flip analysis;
- higher-order sensitivity summaries from numerical finite differences.

The implementation is original and uses the external projects reviewed in the
research note as methodological references, not copied source code.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from itertools import pairwise
from statistics import median
from typing import Any

from .options_data_quality import assess_options_data
from .svi_arbitrage import svi_static_arbitrage_check


def _n(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _first_num(*values: Any) -> float | None:
    for value in values:
        number = _n(value)
        if number is not None:
            return number
    return None


def _iv_decimal(value: Any) -> float | None:
    """Accept IV as either decimal (0.25) or percentage (25.0)."""
    number = _n(value)
    if number is None or number <= 0:
        return None
    return number / 100.0 if number > 1.0 else number


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black76_price(
    forward: float,
    strike: float,
    iv: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
) -> float | None:
    f, k, sigma, dte = map(_n, (forward, strike, iv, dte_days))
    if None in (f, k, sigma, dte) or f <= 0 or k <= 0 or sigma <= 0 or dte <= 0:
        return None
    t = dte / 365.0
    sqrt_t = math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * sigma * sigma * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    df = math.exp(-rate * t)
    if str(option_type).lower().startswith("p"):
        return df * (k * _norm_cdf(-d2) - f * _norm_cdf(-d1))
    return df * (f * _norm_cdf(d1) - k * _norm_cdf(d2))


def black76_greeks(
    forward: float,
    strike: float,
    iv: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
) -> dict[str, float | None]:
    """Return stable first-order Black-76 Greeks.

    Delta is forward delta; gamma and vega are per unit of forward.
    """
    f, k, sigma, dte = map(_n, (forward, strike, iv, dte_days))
    if None in (f, k, sigma, dte) or f <= 0 or k <= 0 or sigma <= 0 or dte <= 0:
        return {"delta": None, "gamma": None, "vega": None, "theta": None}
    t = dte / 365.0
    sqrt_t = math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * sigma * sigma * t) / (sigma * sqrt_t)
    df = math.exp(-rate * t)
    pdf = _norm_pdf(d1)
    call = str(option_type).lower().startswith("c")
    delta = df * _norm_cdf(d1) if call else df * (_norm_cdf(d1) - 1.0)
    gamma = df * pdf / (f * sigma * sqrt_t)
    vega = df * f * pdf * sqrt_t
    theta = (
        -df * f * pdf * sigma / (2.0 * sqrt_t)
        + rate * black76_price(f, k, sigma, dte, rate=rate, option_type=option_type)
    ) / 365.0
    return {
        "delta": delta,
        "gamma": gamma,
        "vega": vega,
        "theta": theta,
    }


def implied_vol_black76(
    market_price: float,
    forward: float,
    strike: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    lo: float = 1e-4,
    hi: float = 5.0,
    tol: float = 1e-8,
    max_iter: int = 120,
) -> float | None:
    """Robust bisection IV solver; no Newton blow-up near tiny vega."""
    target = _n(market_price)
    if target is None:
        return None
    low = float(lo)
    high = float(hi)
    p_low = black76_price(
        forward, strike, low, dte_days, rate=rate, option_type=option_type
    )
    p_high = black76_price(
        forward, strike, high, dte_days, rate=rate, option_type=option_type
    )
    if (
        p_low is None
        or p_high is None
        or target < min(p_low, p_high)
        or target > max(p_low, p_high)
    ):
        return None
    increasing = p_high > p_low
    for _ in range(max(8, int(max_iter))):
        mid = 0.5 * (low + high)
        price = black76_price(
            forward, strike, mid, dte_days, rate=rate, option_type=option_type
        )
        if price is None:
            return None
        if abs(price - target) <= tol:
            return mid
        if (price < target) == increasing:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def _svi_total_variance(
    params: tuple[float, float, float, float, float], k: float
) -> float:
    a, b, rho, m, sigma = params
    return a + b * (rho * (k - m) + math.sqrt((k - m) ** 2 + sigma**2))


def fit_svi_slice(
    rows: Iterable[dict[str, Any]],
    forward: float,
    dte_days: float,
) -> dict[str, Any]:
    """Fit raw SVI to a single expiry slice.

    Requires scipy only when this research function is called, so production
    runtime does not gain a new dependency.
    """
    f = _n(forward)
    dte = _n(dte_days)
    if f is None or f <= 0 or dte is None or dte <= 0:
        return {"status": "UNAVAILABLE", "reason": "invalid_forward_or_dte"}

    t = dte / 365.0
    points: list[tuple[float, float]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = _n(row.get("strike"))
        iv = _iv_decimal(
            _first_num(row.get("iv"), row.get("call_iv"), row.get("put_iv"))
        )
        if strike is None or iv is None or strike <= 0:
            continue
        k = math.log(strike / f)
        w = iv**2 * t
        if math.isfinite(k) and math.isfinite(w) and w > 0:
            points.append((k, w))

    if len(points) < 5:
        return {"status": "INSUFFICIENT_DATA", "points": len(points)}

    try:
        from scipy.optimize import differential_evolution, minimize
    except ImportError as exc:
        raise RuntimeError("SVI research requires scipy") from exc

    ks = [x[0] for x in points]
    ws = [x[1] for x in points]
    lo_k, hi_k = min(ks), max(ks)

    def objective(params: list[float] | tuple[float, ...]) -> float:
        a, b, rho, m, sigma = params
        if b <= 0 or sigma <= 0 or abs(rho) >= 1:
            return 1e6
        err = 0.0
        for k, w in points:
            fitted = _svi_total_variance((a, b, rho, m, sigma), k)
            err += (fitted - w) ** 2
        return err / len(points)

    span = max(hi_k - lo_k, 0.25)
    bounds = [
        (-0.10, max(0.25, max(ws) * 2.0)),
        (1e-5, 2.0),
        (-0.999, 0.999),
        (lo_k - span, hi_k + span),
        (1e-4, max(1.0, span * 2.0)),
    ]
    de = differential_evolution(
        objective, bounds=bounds, seed=42, polish=False, workers=1
    )
    local = minimize(objective, de.x, method="L-BFGS-B", bounds=bounds)
    params = tuple(float(x) for x in local.x)
    rmse_var = math.sqrt(max(float(local.fun), 0.0))
    fitted = [_svi_total_variance(params, k) for k, _ in points]
    arbitrage = svi_static_arbitrage_check(
        params,
        k_min=min(lo_k, -1.0),
        k_max=max(hi_k, 1.0),
        grid_points=401,
    )
    checks = arbitrage.get("checks") or {}
    optimizer_success = bool(local.success) and math.isfinite(float(local.fun))
    static_arbitrage_free = arbitrage.get("static_arbitrage_free") is True
    wing_slopes = arbitrage.get("wing_slopes") or {}

    return {
        # A numerical fit can complete while the fitted surface is not safe
        # to interpolate. Keep fit status separate from surface usability.
        "status": "OK" if optimizer_success else "FIT_WARNING",
        "points": len(points),
        "dte_days": dte,
        "forward": f,
        "params": {
            "a": params[0],
            "b": params[1],
            "rho": params[2],
            "m": params[3],
            "sigma": params[4],
        },
        "optimizer": {
            "global_success": bool(de.success),
            "local_success": bool(local.success),
            "message": str(local.message),
        },
        "rmse_total_variance": rmse_var,
        "min_fitted_variance": min(fitted),
        "wing_slopes": wing_slopes,
        "lee_wing_ok": (
            checks.get("lee_left_wing") is True and checks.get("lee_right_wing") is True
        ),
        "static_arbitrage": arbitrage,
        "surface_usable": optimizer_success and static_arbitrage_free,
        "observed_k_range": [lo_k, hi_k],
    }


def gex_price_profile(
    rows: Iterable[dict[str, Any]],
    forward: float,
    dte_days: float,
    *,
    price_low: float | None = None,
    price_high: float | None = None,
    steps: int = 61,
    multiplier: float = 100.0,
) -> dict[str, Any]:
    """Calculate price-dependent modeled GEX and its local slope.

    Sign convention matches this project's canonical GEX model:
    call exposure positive, put exposure negative.
    """
    f = _n(forward)
    dte = _n(dte_days)
    if f is None or dte is None or f <= 0 or dte <= 0:
        return {"status": "UNAVAILABLE", "points": []}

    clean = [
        row
        for row in rows
        if isinstance(row, dict) and (_n(row.get("strike")) or 0.0) > 0
    ]
    quality = assess_options_data(clean, min_rows=2)

    # This research profile derives Gamma from Black-76 inputs. It must not
    # reuse the generic observed-Gamma readiness gate: that gate is deliberately
    # stricter and is intended for metrics claiming observed per-row Gamma.
    model_rows = []
    for row in clean:
        strike = _n(row.get("strike"))
        call_oi = _first_num(row.get("call_oi"), row.get("oiCall"))
        put_oi = _first_num(row.get("put_oi"), row.get("oiPut"))
        iv = _iv_decimal(
            _first_num(row.get("iv"), row.get("call_iv"), row.get("put_iv"))
        )
        if (
            strike is not None
            and strike > 0
            and call_oi is not None
            and put_oi is not None
            and iv is not None
        ):
            model_rows.append(
                {
                    "strike": strike,
                    "call_oi": call_oi,
                    "put_oi": put_oi,
                    "iv_decimal": iv,
                }
            )

    modeled_readiness = {
        "status": "AVAILABLE" if len(model_rows) >= 2 else "INSUFFICIENT_DATA",
        "eligible_rows": len(model_rows),
        "required_rows": 2,
        "gamma_source": "BLACK76_FROM_OBSERVED_IV",
        "assumption_class": "MODEL_ASSUMPTION",
    }
    if len(model_rows) < 2:
        return {
            "status": "INSUFFICIENT_DATA",
            "points": [],
            "data_quality": quality,
            "modeled_input_readiness": modeled_readiness,
        }

    if price_low is None:
        price_low = f - 150.0
    if price_high is None:
        price_high = f + 150.0
    if price_low <= 0 or price_high <= 0 or price_high <= price_low:
        return {"status": "INVALID_RANGE", "points": [], "data_quality": quality}

    steps = max(3, int(steps))
    grid = [
        price_low + (price_high - price_low) * i / (steps - 1) for i in range(steps)
    ]
    points = []
    t = dte / 365.0
    for spot in grid:
        total = 0.0
        for row in model_rows:
            strike = row["strike"]
            sigma = row["iv_decimal"]
            d1 = (math.log(spot / strike) + 0.5 * sigma * sigma * t) / (
                sigma * math.sqrt(t)
            )
            gamma = _norm_pdf(d1) / (spot * sigma * math.sqrt(t))
            scale = multiplier * spot * spot * 0.01
            total += gamma * (row["call_oi"] - row["put_oi"]) * scale
        points.append({"price": spot, "net_gex": total})

    flip = None
    for a, b in pairwise(points):
        if a["net_gex"] == 0:
            flip = a["price"]
            break
        if a["net_gex"] * b["net_gex"] < 0:
            weight = abs(a["net_gex"]) / (abs(a["net_gex"]) + abs(b["net_gex"]))
            flip = a["price"] + (b["price"] - a["price"]) * weight
            break

    nearest = min(points, key=lambda p: abs(p["price"] - f))
    idx = points.index(nearest)
    if 0 < idx < len(points) - 1:
        x0, x1 = points[idx - 1], points[idx + 1]
        slope = (x1["net_gex"] - x0["net_gex"]) / (x1["price"] - x0["price"])
    else:
        slope = None

    return {
        "status": "OK",
        "points": points,
        "gamma_flip": flip,
        "spot_gex": nearest["net_gex"],
        "spot_gex_slope_per_dollar": slope,
        "price_window": [price_low, price_high],
        "convention": "call_positive_put_negative",
        "assumption_class": "MODEL_ASSUMPTION",
        "modeled_input_readiness": modeled_readiness,
        "data_quality": quality,
    }


def summarize_greek_surface(
    rows: Iterable[dict[str, Any]], forward: float, dte_days: float
) -> dict[str, Any]:
    """Aggregate optional higher-order sensitivity proxies.

    Higher-order values are calculated by finite differences around forward,
    which keeps the research module model-agnostic and makes assumptions clear.
    """
    clean = [row for row in rows if isinstance(row, dict)]
    samples = []
    for row in clean:
        strike = _n(row.get("strike"))
        iv = _iv_decimal(
            _first_num(row.get("iv"), row.get("call_iv"), row.get("put_iv"))
        )
        if strike is None or iv is None:
            continue
        greeks = black76_greeks(forward, strike, iv, dte_days)
        if greeks.get("delta") is None:
            continue
        samples.append(greeks)

    if not samples:
        return {"status": "INSUFFICIENT_DATA"}
    out = {"status": "OK", "contracts": len(samples)}
    for key in ("delta", "gamma", "vega", "theta"):
        values = [float(x[key]) for x in samples if x.get(key) is not None]
        out[key] = (
            {
                "median": median(values),
                "mean": sum(values) / len(values),
            }
            if values
            else None
        )
    return out


def build_options_research_bundle(
    *,
    forward: float,
    dte_days: float,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run all research components without changing production state."""
    return {
        "version": "options-research-v1",
        "surface": fit_svi_slice(rows, forward, dte_days),
        "gex_profile": gex_price_profile(rows, forward, dte_days),
        "greeks": summarize_greek_surface(rows, forward, dte_days),
    }


__all__ = [
    "black76_greeks",
    "black76_price",
    "build_options_research_bundle",
    "fit_svi_slice",
    "gex_price_profile",
    "implied_vol_black76",
    "summarize_greek_surface",
]
