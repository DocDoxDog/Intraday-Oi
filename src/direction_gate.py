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


HARD_BLOCKS = {"DATA_FEED_SUSPECT", "HIGH_IMPACT_EVENT_WITHIN_30M"}


def _block(execution: dict[str, Any], reason: str) -> None:
    execution.update(status="WAIT", state="WAIT", trade_permission="BLOCKED_RED_TEAM",
                     red_team_block=reason, pending_orders=[])
    primary = execution.get("primary_setup")
    if isinstance(primary, dict):
        primary.update(execution_ready=False, state="WAIT", trade_permission="BLOCKED_RED_TEAM")


def enforce_red_team(
    ai_result: dict[str, Any] | None, objections: list[str], *, mode: str = "shadow"
) -> list[str]:
    """Apply red-team objections to the plan; return the actions.

    "shadow" reports what would happen and changes nothing; "enforce" applies it.
    """
    plan = (ai_result or {}).get("trade_plan")
    execution = plan.get("execution_plan") if isinstance(plan, dict) else None
    if mode not in {"shadow", "enforce"} or not isinstance(execution, dict):
        return []
    apply = mode == "enforce"
    actions: list[str] = []
    hard = next((o for o in objections if o in HARD_BLOCKS), None)
    if hard:
        actions.append(f"BLOCK_ALL:{hard}")
        if apply:
            _block(execution, hard)
            plan.update(status="WAIT", direction="WAIT", skip_reason=hard)
        return actions
    for objection in objections:
        if not objection.startswith("TP1_REWARD_BELOW_RISK:"):
            continue
        name = objection.split(":", 1)[1]
        actions.append(f"DROP_ROUTE:{name}")
        if not apply:
            continue
        execution.pop(name, None)
        execution["pending_orders"] = [
            x for x in execution.get("pending_orders") or []
            if str((x or {}).get("route") or "").lower() != name
        ]
        primary = execution.get("primary_setup")
        if isinstance(primary, dict) and str(primary.get("route") or "").lower() == name:
            _block(execution, objection)
            plan.update(status="WAIT", direction="WAIT", skip_reason=objection)
    return actions
