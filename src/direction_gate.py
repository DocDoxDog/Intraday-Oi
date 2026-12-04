"""Shared deterministic gate for structural bias vs current price location."""
from __future__ import annotations

from typing import Any


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def resolve_execution_bias(
    *,
    structural_bias: str,
    current_price: float | None,
    structural_support: float | None,
    structural_resistance: float | None,
) -> dict[str, Any]:
    """Return the execution-side context without rewriting H4/H1 structure.

    Structural bias remains the higher-timeframe thesis. A clean break through
    the opposite structural boundary creates a tactical breach so execution
    routes cannot advertise a setup that contradicts the current location.
    """
    structural = str(structural_bias or "MIXED").upper()
    current = _num(current_price)
    support = _num(structural_support)
    resistance = _num(structural_resistance)

    if structural == "BULLISH" and current is not None and support is not None and current < support:
        return {
            "execution_bias": "BEARISH_TACTICAL_BREACH",
            "location_state": "BELOW_STRUCTURAL_SUPPORT",
            "breach_side": "SHORT",
            "breach_level": support,
            "reason": "price_below_structural_support",
        }

    if structural == "BEARISH" and current is not None and resistance is not None and current > resistance:
        return {
            "execution_bias": "BULLISH_TACTICAL_BREACH",
            "location_state": "ABOVE_STRUCTURAL_RESISTANCE",
            "breach_side": "LONG",
            "breach_level": resistance,
            "reason": "price_above_structural_resistance",
        }

    return {
        "execution_bias": structural if structural in {"BULLISH", "BEARISH"} else "MIXED",
        "location_state": "ALIGNED_OR_NEUTRAL",
        "breach_side": None,
        "breach_level": None,
        "reason": None,
    }
