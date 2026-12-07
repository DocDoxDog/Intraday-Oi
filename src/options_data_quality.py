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


def assess_options_data(rows: list[dict[str, Any]] | None, *, min_rows: int = 3) -> dict[str, Any]:
    """Return coverage and metric gates for an option-chain snapshot.

    A zero is a valid observation. A missing field is UNKNOWN and is never
    converted to zero.
    """
    clean = [r for r in (rows or []) if isinstance(r, dict)]
    strike = _coverage(clean, lambda r: _field(r, "strike"))
    call_oi = _coverage(clean, lambda r: _field(r, "oiCall", "callOI", "callOpenInterest"))
    put_oi = _coverage(clean, lambda r: _field(r, "oiPut", "putOI", "putOpenInterest"))
    iv = _coverage(clean, lambda r: _field(r, "iv", "vol"))
    call_iv = _coverage(clean, lambda r: _field(r, "callIV", "callImpliedVol", "callVol"))
    put_iv = _coverage(clean, lambda r: _field(r, "putIV", "putImpliedVol", "putVol"))
    gamma = _coverage(clean, lambda r: _field(r, "gamma"))
    call_delta = _coverage(clean, lambda r: _field(r, "callDelta"))
    put_delta = _coverage(clean, lambda r: _field(r, "putDelta"))
    volume = _coverage(clean, lambda r: _field(r, "volume", "volumn", "totalVolume"))

    pair_oi = sum(
        1 for r in clean
        if _field(r, "oiCall", "callOI", "callOpenInterest") is not None
        and _field(r, "oiPut", "putOI", "putOpenInterest") is not None
    )
    pair_iv = sum(
        1 for r in clean
        if _field(r, "callIV", "callImpliedVol", "callVol") is not None
        and _field(r, "putIV", "putImpliedVol", "putVol") is not None
    )

    enough_rows = len(clean) >= min_rows
    gates = {
        "gex": enough_rows and pair_oi >= min_rows and gamma["valid"] >= min_rows,
        "max_pain": enough_rows and pair_oi >= min_rows and strike["valid"] >= min_rows,
        "oi_sd": enough_rows and pair_oi >= min_rows and strike["valid"] >= min_rows,
        "oi_walls": enough_rows and pair_oi >= min_rows and strike["valid"] >= min_rows,
        "delta_exposure": enough_rows and pair_oi >= min_rows and call_delta["valid"] >= min_rows and put_delta["valid"] >= min_rows,
        "iv_surface": enough_rows and strike["valid"] >= min_rows and iv["valid"] >= min_rows,
        "iv_skew": enough_rows and pair_iv >= min_rows,
        "expected_range": True,
    }
    return {
        "status": "AVAILABLE" if enough_rows else "INSUFFICIENT_DATA",
        "rows": len(clean),
        "coverage": {
            "strike": strike,
            "call_oi": call_oi,
            "put_oi": put_oi,
            "iv": iv,
            "call_iv": call_iv,
            "put_iv": put_iv,
            "gamma": gamma,
            "call_delta": call_delta,
            "put_delta": put_delta,
            "volume": volume,
            "paired_oi": {"valid": pair_oi, "ratio": pair_oi / len(clean) if clean else 0.0},
            "paired_iv": {"valid": pair_iv, "ratio": pair_iv / len(clean) if clean else 0.0},
        },
        "gates": gates,
        "provenance": {
            "oi": "OBSERVED_OR_UNKNOWN",
            "gex": "DERIVED_MODEL",
            "max_pain": "DERIVED_OI_PAYOFF",
            "oi_sd": "DERIVED_OI_DISTRIBUTION",
            "iv_surface": "DERIVED_FROM_IV",
            "expected_range": "DERIVED_FROM_ATM_IV_AND_DTE",
        },
        "policy": "missing_is_unknown_not_zero",
    }


__all__ = ["assess_options_data"]
