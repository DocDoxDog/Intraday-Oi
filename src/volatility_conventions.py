"""Shared realized-volatility conventions for the Gold research stack.

The default M15 annualization uses 252 trading sessions/year and 23 trading
hours/session, approximating a near-24h Gold futures/FX week with a daily
maintenance break. It is a declared convention, not an exchange calendar;
use a venue/feed-specific calendar when session timestamps are available.
"""
from __future__ import annotations

from math import isfinite, sqrt
from typing import Iterable, Any

GOLD_TRADING_SESSIONS_PER_YEAR = 252
GOLD_TRADING_HOURS_PER_SESSION = 23
GOLD_M15_BARS_PER_HOUR = 4
GOLD_M15_PERIODS_PER_YEAR = (
    GOLD_TRADING_SESSIONS_PER_YEAR
    * GOLD_TRADING_HOURS_PER_SESSION
    * GOLD_M15_BARS_PER_HOUR
)


def annualized_realized_vol_pct(
    log_returns: Iterable[Any],
    *,
    periods_per_year: int = GOLD_M15_PERIODS_PER_YEAR,
) -> float | None:
    """Return sample-standard-deviation realized volatility, annualized in %."""
    if isinstance(periods_per_year, bool) or not isinstance(periods_per_year, int) or periods_per_year < 1:
        raise ValueError("periods_per_year must be a positive integer")

    values: list[float] = []
    for value in log_returns:
        if isinstance(value, bool) or value in (None, ""):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if isfinite(number):
            values.append(number)

    if len(values) < 2:
        return None

    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return sqrt(max(variance, 0.0)) * sqrt(periods_per_year) * 100.0


__all__ = [
    "GOLD_TRADING_SESSIONS_PER_YEAR",
    "GOLD_TRADING_HOURS_PER_SESSION",
    "GOLD_M15_BARS_PER_HOUR",
    "GOLD_M15_PERIODS_PER_YEAR",
    "annualized_realized_vol_pct",
]
