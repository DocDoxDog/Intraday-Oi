"""Canonical Futures -> CFD price anchoring for customer charts.

Rules:
- OI strikes come from Futures. Convert them with the basis observed at the same
  snapshot, so every level in one image shares one coordinate system.
- Do not globally freeze basis forever. Re-anchor each live snapshot/session or
  use the historical snapshot's own basis for replay.
- SD/mean derived from CFD candles are already in CFD space and must not receive
  an additional basis shift.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_cfd_price_anchor(parsed: dict[str, Any]) -> dict[str, Any]:
    future = _n(parsed.get("future_price"))
    spot = _n(parsed.get("cfd_price") or parsed.get("spot_price"))
    basis = _n(parsed.get("basis_diff"))
    if basis is None and future is not None and spot is not None:
        basis = future - spot
    observed_at = parsed.get("observed_at") or parsed.get("retrieved_at")

    status = "VALID" if future is not None and spot is not None and basis is not None else "UNKNOWN"
    return {
        "version": "cfd-anchor-v1",
        "status": status,
        "observed_at": observed_at,
        "basis_futures_minus_cfd": basis,
        "anchor_basis": basis,
        "formula": "CFD level = Futures level - anchor_basis",
        "future_price": future,
        "cfd_price": spot,
        "lock_scope": "SAME_SNAPSHOT",
        "note": (
            "Anchor is fixed inside one rendered snapshot. A later live run may "
            "re-anchor to the new observed basis; historical replay uses the "
            "historical snapshot basis."
        ),
    }


def futures_to_cfd(level: Any, anchor: dict[str, Any]) -> float | None:
    value = _n(level)
    basis = _n(anchor.get("anchor_basis"))
    if value is None or basis is None:
        return None
    return round(value - basis, 5)


__all__ = ["build_cfd_price_anchor", "futures_to_cfd"]
