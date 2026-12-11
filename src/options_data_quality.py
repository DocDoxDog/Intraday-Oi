"""Options data sufficiency and provenance gates.

The gate distinguishes missing observations from true zero values and tells
 downstream analytics which option-chain features have enough evidence to run.
It is intentionally descriptive: it never imputes missing OI, IV, Greeks, or
prices.
"""
from __future__ import annotations

from typing import Any


def _num(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def _field(row: dict[str, Any], *names: str) -> float | None:
    normalized = {
        "".join(ch for ch in str(k).lower() if ch.isalnum()): v
        for k, v in row.items()
    }
    for name in names:
        value = _num(normalized.get("".join(ch for ch in name.lower() if ch.isalnum())))
        if value is not None:
            return value
    return None


def _coverage(rows: list[dict[str, Any]], getter) -> dict[str, Any]:
    total = len(rows)
    valid = sum(1 for row in rows if getter(row) is not None)
    return {
        "rows": total,
        "valid": valid,
        "ratio": valid / total if total else 0.0,
    }


def assess_options_data(
    rows: list[dict[str, Any]] | None,
    *,
    min_rows: int = 3,
    underlying: Any = None,
    dte: Any = None,
    iv: Any = None,
) -> dict[str, Any]:
    """Return coverage and per-metric readiness for an option-chain snapshot.

    Pricing context is explicit because an option chain alone cannot establish
    an expected range: that calculation also needs a positive underlying,
    positive time-to-expiry and a valid positive implied volatility.

    A zero is a valid observation. A missing field is UNKNOWN and is never
    converted to zero.
    """
    if isinstance(min_rows, bool) or not isinstance(min_rows, int) or min_rows < 1:
        raise ValueError("min_rows must be a positive integer")

    clean = [r for r in (rows or []) if isinstance(r, dict)]
    strike = _coverage(clean, lambda r: _field(r, "strike"))
    call_oi = _coverage(clean, lambda r: _field(r, "oiCall", "callOI", "callOpenInterest"))
    put_oi = _coverage(clean, lambda r: _field(r, "oiPut", "putOI", "putOpenInterest"))
    iv_coverage = _coverage(clean, lambda r: _field(r, "iv", "vol"))
    call_iv = _coverage(clean, lambda r: _field(r, "callIV", "callImpliedVol", "callVol"))
    put_iv = _coverage(clean, lambda r: _field(r, "putIV", "putImpliedVol", "putVol"))
    gamma = _coverage(clean, lambda r: _field(r, "gamma"))
    call_delta = _coverage(clean, lambda r: _field(r, "callDelta"))
    put_delta = _coverage(clean, lambda r: _field(r, "putDelta"))
    volume = _coverage(clean, lambda r: _field(r, "volume", "volumn", "totalVolume"))

    paired_oi_rows = [
        r for r in clean
        if _field(r, "strike") is not None
        and _field(r, "oiCall", "callOI", "callOpenInterest") is not None
        and _field(r, "oiPut", "putOI", "putOpenInterest") is not None
    ]
    paired_iv_rows = [
        r for r in clean
        if _field(r, "callIV", "callImpliedVol", "callVol") is not None
        and _field(r, "putIV", "putImpliedVol", "putVol") is not None
    ]
    paired_gex_rows = [
        r for r in paired_oi_rows if _field(r, "gamma") is not None
    ]
    paired_delta_rows = [
        r for r in paired_oi_rows
        if _field(r, "callDelta") is not None and _field(r, "putDelta") is not None
    ]

    enough_rows = len(clean) >= min_rows
    complete_oi = len(paired_oi_rows) >= min_rows and len(paired_oi_rows) == strike["valid"]

    underlying_value = _num(underlying)
    dte_value = _num(dte)
    iv_value = _num(iv)
    expected_range_ready = (
        underlying_value is not None and underlying_value > 0
        and dte_value is not None and dte_value > 0
        and iv_value is not None and iv_value > 0
    )

    gates = {
        "gex": complete_oi and len(paired_gex_rows) >= min_rows,
        "max_pain": complete_oi,
        "oi_sd": complete_oi,
        "oi_walls": complete_oi,
        "delta_exposure": complete_oi and len(paired_delta_rows) >= min_rows,
        "iv_surface": enough_rows and strike["valid"] >= min_rows and iv_coverage["valid"] >= min_rows,
        "iv_skew": enough_rows and len(paired_iv_rows) >= min_rows,
        "expected_range": expected_range_ready,
    }
    return {
        "status": "AVAILABLE" if enough_rows else "INSUFFICIENT_DATA",
        "rows": len(clean),
        "coverage": {
            "strike": strike,
            "call_oi": call_oi,
            "put_oi": put_oi,
            "iv": iv_coverage,
            "call_iv": call_iv,
            "put_iv": put_iv,
            "gamma": gamma,
            "call_delta": call_delta,
            "put_delta": put_delta,
            "volume": volume,
            "paired_oi": {"valid": len(paired_oi_rows), "ratio": len(paired_oi_rows) / len(clean) if clean else 0.0},
            "paired_iv": {"valid": len(paired_iv_rows), "ratio": len(paired_iv_rows) / len(clean) if clean else 0.0},
            "paired_gex": {"valid": len(paired_gex_rows), "ratio": len(paired_gex_rows) / len(clean) if clean else 0.0},
            "paired_delta": {"valid": len(paired_delta_rows), "ratio": len(paired_delta_rows) / len(clean) if clean else 0.0},
        },
        "gates": gates,
        "provenance": {
            "oi": "OBSERVED_OR_UNKNOWN",
            "gex": "DERIVED_FROM_OI_AND_OBSERVED_GAMMA" if gates["gex"] else "UNKNOWN",
            "max_pain": "DERIVED_OI_PAYOFF",
            "oi_sd": "DERIVED_OI_DISTRIBUTION",
            "iv_surface": "DERIVED_FROM_IV" if gates["iv_surface"] else "UNKNOWN",
            "expected_range": "DERIVED_FROM_IV_UNDERLYING_DTE" if gates["expected_range"] else "UNKNOWN",
        },
        "policy": "missing_is_unknown_not_zero",
    }


__all__ = ["assess_options_data"]
