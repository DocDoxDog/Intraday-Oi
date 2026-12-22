"""Risk-neutral level probabilities, straddle move and fresh-flow strikes (GC terms)."""
from __future__ import annotations

import math
from typing import Any


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _call(F: float, K: float, T: float, sigma: float) -> float:
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * T) / (sigma * math.sqrt(T))
    return F * _cdf(d1) - K * _cdf(d1 - sigma * math.sqrt(T))


def _smile(rows: list[dict[str, Any]]) -> list[tuple[float, float]]:
    points = {}
    for row in rows or []:
        strike, vol = _finite(row.get("strike")), _finite(row.get("vol"))
        if strike and vol and strike > 0 and 0.5 < vol < 500:
            points[strike] = vol / 100
    return sorted(points.items())


def _iv(smile: list[tuple[float, float]], K: float) -> float:
    for (k0, v0), (k1, v1) in zip(smile, smile[1:]):
        if k0 <= K <= k1:
            return v0 + (v1 - v0) * (K - k0) / (k1 - k0)
    return smile[0][1] if K < smile[0][0] else smile[-1][1]


def level_probability(rows: list[dict[str, Any]], future: float, dte_days: float, level: float) -> dict[str, float] | None:
    """P(finish beyond level) from the smile (Breeden-Litzenberger first derivative).

    Returns None outside the quoted strikes or when the smile is not arbitrage
    free there. p_touch is the reflection-principle approximation (2 x finish).
    Risk-neutral, so it is not a real-world win rate.
    """
    smile = _smile(rows)
    F, dte, K = _finite(future), _finite(dte_days), _finite(level)
    if len(smile) < 3 or not F or not dte or not K or F <= 0 or dte <= 0:
        return None
    if not smile[0][0] <= K <= smile[-1][0]:
        return None
    T, h = dte / 365, F * 1e-4
    above = -(_call(F, K + h, T, _iv(smile, K + h)) - _call(F, K - h, T, _iv(smile, K - h))) / (2 * h)
    if not -1e-6 <= above <= 1 + 1e-6:
        return None
    above = min(1.0, max(0.0, above))
    beyond = above if K >= F else 1 - above
    return {"p_finish_beyond": round(beyond, 4), "p_touch_approx": round(min(1.0, 2 * beyond), 4)}


def straddle_move(rows: list[dict[str, Any]], future: float, dte_days: float) -> float | None:
    """ATM straddle value in price points."""
    smile = _smile(rows)
    F, dte = _finite(future), _finite(dte_days)
    if not smile or not F or not dte or F <= 0 or dte <= 0:
        return None
    call = _call(F, F, dte / 365, _iv(smile, F))
    return round(2 * call, 2)


def fresh_flow(rows: list[dict[str, Any]], *, min_volume: float = 100, limit: int = 5) -> list[dict[str, Any]]:
    """Strikes whose intraday volume exceeds prior open interest.

    Volume/OI above 1 shows heavy activity; it does not prove new positions.
    """
    found = []
    for row in rows or []:
        for side, volume_key, oi_key in (("CALL", "ivolumeCall", "oiCall"), ("PUT", "ivolumePut", "oiPut")):
            volume, oi = _finite(row.get(volume_key)), _finite(row.get(oi_key))
            if volume is None or oi is None or oi <= 0 or volume < min_volume or volume <= oi:
                continue
            found.append({"strike": row.get("strike"), "side": side, "volume": volume,
                          "oi": oi, "volume_oi": round(volume / oi, 2)})
    return sorted(found, key=lambda x: x["volume"], reverse=True)[:limit]
