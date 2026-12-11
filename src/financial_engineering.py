"""Auditable financial-engineering primitives for futures options and risk.

Black-76 inputs use the futures forward (not a spot/CFD proxy), annualized
volatility as a decimal, DTE in calendar days, and continuously compounded
annual discount rate. Prices and Greeks are per underlying unit unless an
explicit contract multiplier is supplied.

Historical risk functions accept loss observations where positive values
represent losses. They are descriptive estimators, not forecasts or trade
recommendations.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from itertools import pairwise
from typing import Any


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _option_side(option_type: str) -> str | None:
    side = str(option_type or "").strip().lower()
    if side in {"call", "c"}:
        return "call"
    if side in {"put", "p"}:
        return "put"
    return None


def _normal_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _inputs(
    forward: Any,
    strike: Any,
    iv: Any,
    dte_days: Any,
    rate: Any,
    contract_multiplier: Any,
) -> tuple[float, float, float, float, float, float] | None:
    f = _finite(forward)
    k = _finite(strike)
    sigma = _finite(iv)
    dte = _finite(dte_days)
    r = _finite(rate)
    multiplier = _finite(contract_multiplier)
    if (
        f is None
        or k is None
        or sigma is None
        or dte is None
        or r is None
        or multiplier is None
    ):
        return None
    if f <= 0 or k <= 0 or sigma <= 0 or dte <= 0 or multiplier <= 0:
        return None
    if sigma > 10 or abs(r) > 5:
        return None
    return f, k, sigma, dte, r, multiplier


def _black76_terms(
    forward: float, strike: float, iv: float, dte_days: float, rate: float
) -> tuple[float, float, float, float, float] | None:
    if min(forward, strike, iv, dte_days) <= 0:
        return None
    t = dte_days / 365.0
    sqrt_t = math.sqrt(t)
    denominator = iv * sqrt_t
    d1 = (math.log(forward / strike) + 0.5 * iv * iv * t) / denominator
    d2 = d1 - denominator
    discount = math.exp(-rate * t)
    return t, d1, d2, discount, sqrt_t


def black76_price(
    forward: float,
    strike: float,
    iv: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    contract_multiplier: float = 1.0,
) -> float | None:
    """Price a European option on a futures contract using Black-76.

    IV is a decimal (0.25 = 25%). Output is quoted currency per contract
    after applying contract_multiplier; default output is per underlying unit.
    """
    params = _inputs(forward, strike, iv, dte_days, rate, contract_multiplier)
    side = _option_side(option_type)
    if params is None or side is None:
        return None
    f, k, sigma, dte, r, multiplier = params
    terms = _black76_terms(f, k, sigma, dte, r)
    if terms is None:
        return None
    _, d1, d2, discount, _ = terms
    if side == "call":
        value = discount * (f * _normal_cdf(d1) - k * _normal_cdf(d2))
    else:
        value = discount * (k * _normal_cdf(-d2) - f * _normal_cdf(-d1))
    result = value * multiplier
    return result if math.isfinite(result) else None


def black76_greeks(
    forward: float,
    strike: float,
    iv: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    contract_multiplier: float = 1.0,
) -> dict[str, float | None]:
    """Return Black-76 forward Greeks per contract.

    Delta is per one-unit change in futures price; gamma is per squared price
    unit; vega is per 1.00 absolute IV change (vega_per_1pct is per 1 vol point);
    theta_per_day is change per calendar day passing. Vanna is d(delta)/d(IV)
    and charm_per_day is the calendar-time derivative of forward delta.
    """
    empty: dict[str, float | None] = {
        "delta": None,
        "gamma": None,
        "vega": None,
        "vega_per_1pct": None,
        "theta_per_day": None,
        "vanna": None,
        "charm_per_day": None,
    }
    params = _inputs(forward, strike, iv, dte_days, rate, contract_multiplier)
    side = _option_side(option_type)
    if params is None or side is None:
        return empty
    f, k, sigma, dte, r, multiplier = params
    terms = _black76_terms(f, k, sigma, dte, r)
    if terms is None:
        return empty
    t, d1, d2, discount, sqrt_t = terms
    pdf = _normal_pdf(d1)
    call = side == "call"
    delta_unit = discount * (_normal_cdf(d1) if call else _normal_cdf(d1) - 1.0)
    gamma_unit = discount * pdf / (f * sigma * sqrt_t)
    vega_unit = discount * f * pdf * sqrt_t
    undiscounted_price = (
        f * _normal_cdf(d1) - k * _normal_cdf(d2)
        if call
        else k * _normal_cdf(-d2) - f * _normal_cdf(-d1)
    )
    theta_unit = (
        -discount * f * pdf * sigma / (2.0 * sqrt_t)
        + r * discount * undiscounted_price
    ) / 365.0
    vanna_unit = -discount * pdf * d2 / sigma

    # Calendar charm is evaluated as -d(delta)/d(remaining maturity).
    # A symmetric bump avoids fragile closed-form sign/unit conventions.
    h = min(max(t * 1e-4, 1e-8), t * 0.25)
    # Compute bumped deltas directly to avoid recursive Greek evaluation.
    def _delta_at(remaining_years: float) -> float:
        bumped = _black76_terms(f, k, sigma, remaining_years * 365.0, r)
        if bumped is None:
            return float("nan")
        _, bumped_d1, _, bumped_discount, _ = bumped
        return bumped_discount * (
            _normal_cdf(bumped_d1) if call else _normal_cdf(bumped_d1) - 1.0
        )

    charm_unit = -(_delta_at(t + h) - _delta_at(t - h)) / (2.0 * h * 365.0)

    values = {
        "delta": delta_unit * multiplier,
        "gamma": gamma_unit * multiplier,
        "vega": vega_unit * multiplier,
        "vega_per_1pct": vega_unit * multiplier * 0.01,
        "theta_per_day": theta_unit * multiplier,
        "vanna": vanna_unit * multiplier,
        "charm_per_day": charm_unit * multiplier,
    }
    return {
        key: value if math.isfinite(value) else None for key, value in values.items()
    }


def implied_vol_black76(
    market_price: float,
    forward: float,
    strike: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    contract_multiplier: float = 1.0,
    lo: float = 1e-4,
    hi: float = 5.0,
    tol: float = 1e-8,
    max_iter: int = 120,
) -> float | None:
    """Invert Black-76 price with a bracketed bisection solver."""
    target = _finite(market_price)
    lower = _finite(lo)
    upper = _finite(hi)
    tolerance = _finite(tol)
    iterations = _finite(max_iter)
    params = _inputs(forward, strike, 0.2, dte_days, rate, contract_multiplier)
    side = _option_side(option_type)
    if (
        target is None
        or lower is None
        or upper is None
        or tolerance is None
        or iterations is None
        or params is None
        or side is None
        or lower <= 0
        or upper <= lower
        or tolerance <= 0
        or iterations < 1
    ):
        return None
    f, k, _, dte, r, multiplier = params
    intrinsic = (
        math.exp(-r * dte / 365.0)
        * (max(f - k, 0.0) if side == "call" else max(k - f, 0.0))
        * multiplier
    )
    upper_bound = math.exp(-r * dte / 365.0) * (f if side == "call" else k) * multiplier
    if target < intrinsic - tolerance or target >= upper_bound + tolerance:
        return None
    low_price = black76_price(
        f,
        k,
        lower,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
    )
    high_price = black76_price(
        f,
        k,
        upper,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
    )
    if (
        low_price is None
        or high_price is None
        or target < low_price - tolerance
        or target > high_price + tolerance
    ):
        return None
    for _ in range(max(1, int(iterations))):
        mid = 0.5 * (lower + upper)
        price = black76_price(
            f,
            k,
            mid,
            dte,
            rate=r,
            option_type=side,
            contract_multiplier=multiplier,
        )
        if price is None:
            return None
        if abs(price - target) <= tolerance:
            return mid
        if price < target:
            lower = mid
        else:
            upper = mid
    return 0.5 * (lower + upper)



def american_futures_option_price(
    forward: float,
    strike: float,
    iv: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    contract_multiplier: float = 1.0,
    steps: int = 200,
) -> float | None:
    """CRR-style American option-on-futures price using a futures martingale.

    Under the assumed futures-measure lognormal process, up/down factors are
    reciprocal and the risk-neutral probability is chosen to keep the futures
    price a martingale. Continuation values are discounted at the supplied
    deterministic rate; early exercise
    is checked at every node. This is a transparent tree approximation, not a
    calibrated exchange/theoretical margin model.
    """
    params = _inputs(forward, strike, iv, dte_days, rate, contract_multiplier)
    side = _option_side(option_type)
    try:
        number_of_steps = int(steps)
    except (TypeError, ValueError, OverflowError):
        return None
    if params is None or side is None or number_of_steps < 2 or number_of_steps > 2000:
        return None
    f, k, sigma, dte, r, multiplier = params
    t = dte / 365.0
    dt = t / number_of_steps
    up = math.exp(sigma * math.sqrt(dt))
    if not math.isfinite(up) or up <= 1.0:
        return None
    down = 1.0 / up
    discount = math.exp(-r * dt)
    probability_up = (1.0 - down) / (up - down)
    if not 0.0 < probability_up < 1.0:
        return None
    sign = 1.0 if side == "call" else -1.0

    values = []
    for up_moves in range(number_of_steps + 1):
        node_forward = f * (up ** (2 * up_moves - number_of_steps))
        values.append(max(sign * (node_forward - k), 0.0))

    for level in range(number_of_steps - 1, -1, -1):
        for up_moves in range(level + 1):
            continuation = discount * (
                probability_up * values[up_moves + 1]
                + (1.0 - probability_up) * values[up_moves]
            )
            node_forward = f * (up ** (2 * up_moves - level))
            exercise = max(sign * (node_forward - k), 0.0)
            values[up_moves] = max(exercise, continuation)

    result = values[0] * multiplier
    return result if math.isfinite(result) else None


def implied_vol_american_futures(
    market_price: float,
    forward: float,
    strike: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    contract_multiplier: float = 1.0,
    steps: int = 200,
    lo: float = 1e-4,
    hi: float = 5.0,
    tol: float = 1e-6,
    max_iter: int = 80,
) -> float | None:
    """Invert the American futures-option tree price by bounded bisection."""
    target = _finite(market_price)
    lower, upper, tolerance = _finite(lo), _finite(hi), _finite(tol)
    try:
        iterations = int(max_iter)
    except (TypeError, ValueError, OverflowError):
        return None
    params = _inputs(forward, strike, 0.2, dte_days, rate, contract_multiplier)
    side = _option_side(option_type)
    if (
        target is None
        or lower is None
        or upper is None
        or tolerance is None
        or params is None
        or side is None
        or lower <= 0
        or upper <= lower
        or tolerance <= 0
        or iterations < 1
    ):
        return None
    f, k, _, dte, r, multiplier = params
    low_price = american_futures_option_price(
        f,
        k,
        lower,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    high_price = american_futures_option_price(
        f,
        k,
        upper,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    if (
        low_price is None
        or high_price is None
        or target < low_price - tolerance
        or target > high_price + tolerance
    ):
        return None
    for _ in range(iterations):
        mid = 0.5 * (lower + upper)
        price = american_futures_option_price(
            f,
            k,
            mid,
            dte,
            rate=r,
            option_type=side,
            contract_multiplier=multiplier,
            steps=steps,
        )
        if price is None:
            return None
        if abs(price - target) <= tolerance:
            return mid
        if price < target:
            lower = mid
        else:
            upper = mid
    return 0.5 * (lower + upper)


def american_futures_option_greeks(
    forward: float,
    strike: float,
    iv: float,
    dte_days: float,
    *,
    rate: float = 0.0,
    option_type: str = "call",
    contract_multiplier: float = 1.0,
    steps: int = 200,
) -> dict[str, float | None]:
    """Finite-difference Greeks from the American futures-option tree.

    Results are numerical sensitivities of this specific tree model. Bump
    sizes are explicit implementation defaults and should be stress-tested.
    """
    params = _inputs(forward, strike, iv, dte_days, rate, contract_multiplier)
    side = _option_side(option_type)
    empty: dict[str, float | None] = {
        "price": None, "delta": None, "gamma": None, "vega_per_1pct": None,
        "theta_per_day": None,
    }
    if params is None or side is None or params[3] <= 1.0:
        return empty
    f, k, sigma, dte, r, multiplier = params
    price = american_futures_option_price(
        f,
        k,
        sigma,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    if price is None:
        return empty
    price_bump = max(f * 1e-4, 0.01)
    upper_f = american_futures_option_price(
        f + price_bump,
        k,
        sigma,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    lower_f = american_futures_option_price(
        f - price_bump,
        k,
        sigma,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    iv_bump = 1e-4
    upper_iv = american_futures_option_price(
        f,
        k,
        sigma + iv_bump,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    lower_iv = american_futures_option_price(
        f,
        k,
        sigma - iv_bump,
        dte,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    shorter = american_futures_option_price(
        f,
        k,
        sigma,
        dte - 0.5,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    longer = american_futures_option_price(
        f,
        k,
        sigma,
        dte + 0.5,
        rate=r,
        option_type=side,
        contract_multiplier=multiplier,
        steps=steps,
    )
    if (
        upper_f is None
        or lower_f is None
        or upper_iv is None
        or lower_iv is None
        or shorter is None
        or longer is None
    ):
        return empty
    delta = (upper_f - lower_f) / (2.0 * price_bump)
    gamma = (upper_f - 2.0 * price + lower_f) / (price_bump**2)
    vega_per_1pct = (upper_iv - lower_iv) / (2.0 * iv_bump) * 0.01
    theta_per_day = shorter - longer
    results = {
        "price": price,
        "delta": delta,
        "gamma": gamma,
        "vega_per_1pct": vega_per_1pct,
        "theta_per_day": theta_per_day,
    }
    return {
        key: value if math.isfinite(value) else None
        for key, value in results.items()
    }

def historical_var_es(
    losses: Iterable[Any],
    *,
    confidence: float = 0.95,
    min_observations: int = 20,
) -> dict[str, Any]:
    """Estimate historical VaR and Expected Shortfall from loss observations.

    Positive numbers represent losses. VaR uses linear empirical quantiles;
    Expected Shortfall averages the worst (1-confidence) fraction of the
    empirical loss distribution, with fractional boundary weighting.
    """
    level = _finite(confidence)
    try:
        raw_losses = list(losses)
        minimum_value = _finite(min_observations)
    except TypeError:
        return {"status": "INVALID_INPUT"}
    if minimum_value is None or not minimum_value.is_integer() or minimum_value < 2:
        return {"status": "INVALID_INPUT"}
    minimum = int(minimum_value)
    clean = [_finite(value) for value in raw_losses]
    invalid_count = sum(value is None for value in clean)
    if level is None or not 0.5 < level < 1.0:
        return {"status": "INVALID_INPUT"}
    if invalid_count:
        return {
            "status": "INVALID_DATA",
            "observations": len(clean) - invalid_count,
            "invalid_observations": invalid_count,
        }
    clean = [value for value in clean if value is not None]
    if len(clean) < minimum:
        return {
            "status": "INSUFFICIENT_DATA",
            "observations": len(clean),
            "required_observations": minimum,
        }
    clean.sort()
    n = len(clean)
    position = (n - 1) * level
    lower_index = math.floor(position)
    upper_index = min(lower_index + 1, n - 1)
    fraction = position - lower_index
    var = clean[lower_index] * (1.0 - fraction) + clean[upper_index] * fraction

    tail_mass = n * (1.0 - level)
    start = n - tail_mass
    index = math.floor(start)
    fraction_at_start = start - index
    remaining = tail_mass
    weighted_total = 0.0
    while index < n and remaining > 1e-12:
        weight = min(1.0 - fraction_at_start, remaining)
        weighted_total += clean[index] * weight
        remaining -= weight
        index += 1
        fraction_at_start = 0.0
    expected_shortfall = weighted_total / tail_mass
    return {
        "status": "OK",
        "method": "HISTORICAL_EMPIRICAL",
        "confidence": level,
        "observations": n,
        "var_loss": var,
        "expected_shortfall_loss": expected_shortfall,
        "loss_sign_convention": "positive_values_are_losses",
    }


def realized_volatility(
    prices: Sequence[Any],
    *,
    periods_per_year: float,
    min_observations: int = 20,
) -> dict[str, Any]:
    """Compute sample standard deviation of log returns and annualize it."""
    annualization = _finite(periods_per_year)
    try:
        raw_prices = list(prices)
        minimum_value = _finite(min_observations)
    except TypeError:
        return {"status": "INVALID_INPUT"}
    if minimum_value is None or not minimum_value.is_integer() or minimum_value < 2:
        return {"status": "INVALID_INPUT"}
    minimum = int(minimum_value)
    clean = [_finite(value) for value in raw_prices]
    if annualization is None or annualization <= 0:
        return {"status": "INVALID_INPUT"}
    if any(value is None for value in clean):
        return {
            "status": "INVALID_DATA",
            "observations": len(clean),
            "invalid_observations": sum(value is None for value in clean),
        }
    clean = [value for value in clean if value is not None]
    if any(value <= 0 for value in clean):
        return {"status": "INVALID_PRICES", "observations": len(clean)}
    returns = [
        math.log(current / previous)
        for previous, current in pairwise(clean)
    ]
    if len(returns) < minimum:
        return {
            "status": "INSUFFICIENT_DATA",
            "observations": len(returns),
            "required_observations": minimum,
        }
    mean_return = sum(returns) / len(returns)
    variance = sum((value - mean_return) ** 2 for value in returns) / (len(returns) - 1)
    per_period = math.sqrt(max(variance, 0.0))
    annualized = per_period * math.sqrt(annualization)
    return {
        "status": "OK",
        "method": "SAMPLE_STD_LOG_RETURNS",
        "return_observations": len(returns),
        "periods_per_year": annualization,
        "volatility_per_period": per_period,
        "annualized_volatility": annualized,
    }


__all__ = [
    "american_futures_option_greeks",
    "american_futures_option_price",
    "black76_greeks",
    "black76_price",
    "historical_var_es",
    "implied_vol_american_futures",
    "implied_vol_black76",
    "realized_volatility",
]
