"""Safe paper-only trade lifecycle around execution and risk gates.

This module has no broker credentials or live-order adapter. It honours an
explicit trade_permission and keeps non-marketable limits unfilled.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Any

from src.paper_execution import (
    PaperFill,
    PaperOrder,
    Quote,
    evaluate_fill_quality,
    simulate_fill,
)


@dataclass(frozen=True)
class ExecutionDecision:
    status: str
    reason: str
    order: PaperOrder | None = None


_ALLOWED_PAPER_PERMISSIONS = {
    "ENTER_CONDITION_SATISFIED",
    "ENTER",
    "EXECUTE_ALLOWED",
    "PLACE_PENDING_ORDERS",
}


def _as_float(value: Any) -> float:
    if value is None:
        raise ValueError("numeric value is required")
    return float(value)


def arm_paper_order(
    route: dict[str, Any],
    *,
    symbol: str,
    order_id: str,
    quantity: float,
    submitted_at: str,
) -> ExecutionDecision:
    if not isinstance(route, dict):
        return ExecutionDecision("REJECTED", "INVALID_ROUTE")
    if not bool(route.get("execution_ready")):
        return ExecutionDecision("REJECTED", "EXECUTION_GATE_NOT_READY")

    permission = route.get("trade_permission")
    if (
        permission not in (None, "")
        and str(permission).upper() not in _ALLOWED_PAPER_PERMISSIONS
    ):
        return ExecutionDecision("REJECTED", "TRADE_PERMISSION_NOT_ALLOWED")

    risk = route.get("risk") or {}
    if not isinstance(risk, dict) or str(risk.get("status") or "").upper() != "PASS":
        return ExecutionDecision("REJECTED", "RISK_GATE_NOT_PASS")

    side_text = str(route.get("side") or "").upper()
    if side_text.startswith("LONG"):
        side = "BUY"
    elif side_text.startswith("SHORT"):
        side = "SELL"
    else:
        return ExecutionDecision("REJECTED", "INVALID_OR_MISSING_SIDE")

    order_type = str(route.get("order_type") or "").upper()
    if order_type in {"MARKET", "MARKET_ORDER"}:
        normalized_order_type = "MARKET"
    elif order_type in {"LIMIT", "BUY_LIMIT", "SELL_LIMIT"}:
        normalized_order_type = "LIMIT"
        if order_type == "BUY_LIMIT" and side != "BUY":
            return ExecutionDecision("REJECTED", "ORDER_TYPE_SIDE_MISMATCH")
        if order_type == "SELL_LIMIT" and side != "SELL":
            return ExecutionDecision("REJECTED", "ORDER_TYPE_SIDE_MISMATCH")
    else:
        return ExecutionDecision("REJECTED", "UNSUPPORTED_OR_MISSING_ORDER_TYPE")

    try:
        qty = float(quantity)
        entry = _as_float(route.get("entry_reference", route.get("trigger")))
        stop = _as_float(route.get("stop"))
    except (TypeError, ValueError):
        return ExecutionDecision("REJECTED", "MISSING_OR_INVALID_ENTRY_STOP")
    if not all(isfinite(x) and x > 0 for x in (qty, entry, stop)):
        return ExecutionDecision("REJECTED", "NON_POSITIVE_OR_NON_FINITE_ORDER_FIELD")

    targets = route.get("targets") or []
    target = None
    if targets:
        try:
            target = _as_float(targets[0])
        except (TypeError, ValueError):
            return ExecutionDecision("REJECTED", "INVALID_TARGET")
        if not isfinite(target) or target <= 0:
            return ExecutionDecision("REJECTED", "INVALID_TARGET")

    if target is not None:
        geometry_valid = (
            stop < entry < target if side == "BUY" else target < entry < stop
        )
        if not geometry_valid:
            return ExecutionDecision("REJECTED", "INVALID_ENTRY_STOP_TARGET_GEOMETRY")

    limit_price = route.get("limit_price")
    if normalized_order_type == "LIMIT" and limit_price is None:
        limit_price = route.get("entry_reference", route.get("trigger"))
    if normalized_order_type == "MARKET":
        limit_price = None
    try:
        normalized_limit = _as_float(limit_price) if limit_price is not None else None
    except (TypeError, ValueError):
        return ExecutionDecision("REJECTED", "INVALID_LIMIT_PRICE")
    if normalized_limit is not None and (
        not isfinite(normalized_limit) or normalized_limit <= 0
    ):
        return ExecutionDecision("REJECTED", "INVALID_LIMIT_PRICE")

    return ExecutionDecision(
        "ARMED",
        "PAPER_ORDER_CREATED",
        PaperOrder(
            order_id=order_id,
            symbol=symbol,
            side=side,
            quantity=qty,
            submitted_at=submitted_at,
            entry_reference=entry,
            stop=stop,
            target=target,
            limit_price=normalized_limit,
            order_type=normalized_order_type,
        ),
    )


def fill_paper_order(
    order: PaperOrder,
    quote: Quote,
    *,
    latency_ms: int = 150,
    extra_slippage_ticks: float = 0.0,
    tick_size: float = 0.01,
) -> dict[str, Any]:
    fill: PaperFill | None = simulate_fill(
        order,
        quote,
        latency_ms=latency_ms,
        extra_slippage_ticks=extra_slippage_ticks,
        tick_size=tick_size,
    )
    if fill is None:
        return {
            "status": "NO_FILL",
            "reason": "LIMIT_NOT_MARKETABLE",
            "order_id": order.order_id,
            "quote_timestamp": quote.timestamp,
        }
    return {
        "status": "FILLED",
        **evaluate_fill_quality(fill, tick_size=tick_size),
    }


def journal_event_payload(
    run_id: str,
    event_type: str,
    *,
    order: PaperOrder | None = None,
    fill: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"run_id": run_id, "event_type": event_type}
    if order:
        payload["order"] = asdict(order)
    if fill:
        payload["fill"] = dict(fill)
    return payload


__all__ = [
    "ExecutionDecision",
    "arm_paper_order",
    "fill_paper_order",
    "journal_event_payload",
]
