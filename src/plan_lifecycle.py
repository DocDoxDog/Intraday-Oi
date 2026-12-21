"""Deterministic trade-plan lifecycle primitives.

This module is deliberately independent of Supabase and channel delivery.  It
provides the state machine and stable event identities used by persistence and
Telegram/Discord adapters.  It does not place orders and does not infer broker
fills from a notification.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Mapping


TERMINAL_STATES = frozenset({
    "INVALIDATED",
    "EXPIRED",
    "SL_HIT",
    "CLOSED",
    "SUPERSEDED",
})

ACTIVE_STATES = frozenset({
    "CREATED",
    "PENDING",
    "TRIGGERED",
    "CONFIRMED",
    "RUNNING",
    "TP1_HIT",
    "TP2_HIT",
    "TP3_HIT",
    "TP4_HIT",
    "TP5_HIT",
    "BREAKEVEN",
})

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"PENDING", "INVALIDATED", "EXPIRED", "SUPERSEDED"}),
    # The OHLC reconciliation path can observe a pending trigger and confirmed
    # entry in one closed-bar replay. Keep the direct edge auditable instead of
    # inventing a second heartbeat solely to manufacture intermediate states.
    "PENDING": frozenset({"TRIGGERED", "RUNNING", "INVALIDATED", "EXPIRED", "SUPERSEDED"}),
    "TRIGGERED": frozenset({"CONFIRMED", "RUNNING", "INVALIDATED", "EXPIRED", "SUPERSEDED"}),
    "CONFIRMED": frozenset({"RUNNING", "INVALIDATED", "EXPIRED", "SUPERSEDED"}),
    "RUNNING": frozenset({"TP1_HIT", "TP2_HIT", "TP3_HIT", "TP4_HIT", "TP5_HIT", "BREAKEVEN", "SL_HIT", "CLOSED", "INVALIDATED"}),
    "TP1_HIT": frozenset({"TP2_HIT", "TP3_HIT", "TP4_HIT", "TP5_HIT", "BREAKEVEN", "SL_HIT", "CLOSED", "INVALIDATED"}),
    "TP2_HIT": frozenset({"TP3_HIT", "TP4_HIT", "TP5_HIT", "BREAKEVEN", "SL_HIT", "CLOSED", "INVALIDATED"}),
    "TP3_HIT": frozenset({"TP4_HIT", "TP5_HIT", "BREAKEVEN", "SL_HIT", "CLOSED", "INVALIDATED"}),
    "TP4_HIT": frozenset({"TP5_HIT", "BREAKEVEN", "SL_HIT", "CLOSED", "INVALIDATED"}),
    "TP5_HIT": frozenset({"BREAKEVEN", "SL_HIT", "CLOSED", "INVALIDATED"}),
    "BREAKEVEN": frozenset({"TP1_HIT", "TP2_HIT", "TP3_HIT", "TP4_HIT", "TP5_HIT", "SL_HIT", "CLOSED"}),
}


@dataclass(frozen=True)
class PlanTransition:
    """One validated state transition ready for append-only persistence."""

    plan_id: str
    event_key: str
    event_type: str
    previous_status: str
    new_status: str
    event_time: str
    price: float | None
    evidence: dict[str, Any]
    outcome_snapshot: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "event_key": self.event_key,
            "event_type": self.event_type,
            "previous_status": self.previous_status,
            "new_status": self.new_status,
            "event_time": self.event_time,
            "price": self.price,
            "evidence": self.evidence,
            "outcome_snapshot": self.outcome_snapshot,
        }


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _utc_iso(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def event_key(
    plan_id: str,
    event_type: str,
    event_time: Any,
    *,
    bar_time: Any | None = None,
    price: float | None = None,
) -> str:
    """Return a stable idempotency key for one observed lifecycle event."""
    payload = {
        "version": "plan-event-v1",
        "plan_id": str(plan_id),
        "event_type": str(event_type).upper(),
        "event_time": _utc_iso(event_time),
        "bar_time": _utc_iso(bar_time) if bar_time is not None else None,
        "price": price,
    }
    digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    return f"{payload['event_type']}:{digest[:32]}"


def can_transition(previous_status: str, new_status: str) -> bool:
    previous = str(previous_status or "").upper()
    new = str(new_status or "").upper()
    if previous == new:
        return False
    if previous in TERMINAL_STATES:
        return False
    return new in _ALLOWED_TRANSITIONS.get(previous, frozenset())


def make_transition(
    plan: Mapping[str, Any],
    new_status: str,
    event_type: str,
    event_time: Any,
    *,
    price: float | None = None,
    evidence: Mapping[str, Any] | None = None,
    outcome_snapshot: Mapping[str, Any] | None = None,
    bar_time: Any | None = None,
) -> PlanTransition:
    """Validate and build a transition without mutating the input plan."""
    plan_id = str(plan.get("plan_id") or "").strip()
    if not plan_id:
        raise ValueError("plan_id is required")
    previous = str(plan.get("status") or "CREATED").upper()
    target = str(new_status or "").upper()
    if not can_transition(previous, target):
        raise ValueError(f"invalid plan transition: {previous} -> {target}")
    event = str(event_type or target).upper()
    return PlanTransition(
        plan_id=plan_id,
        event_key=event_key(plan_id, event, event_time, bar_time=bar_time, price=price),
        event_type=event,
        previous_status=previous,
        new_status=target,
        event_time=_utc_iso(event_time),
        price=price,
        evidence=dict(evidence or {}),
        outcome_snapshot=dict(outcome_snapshot or {}),
    )


def apply_transition(plan: Mapping[str, Any], transition: PlanTransition) -> dict[str, Any]:
    """Return the current projection after applying a validated transition."""
    if str(plan.get("plan_id") or "") != transition.plan_id:
        raise ValueError("transition plan_id does not match plan")
    if str(plan.get("status") or "CREATED").upper() != transition.previous_status:
        raise ValueError("transition is stale relative to current plan status")
    updated = dict(plan)
    updated["status"] = transition.new_status
    updated["last_event_key"] = transition.event_key
    updated["last_event_type"] = transition.event_type
    updated["last_event_time"] = transition.event_time
    updated["updated_at"] = transition.event_time
    updated["lifecycle_version"] = int(plan.get("lifecycle_version") or 1) + 1
    if transition.price is not None:
        updated["current_price"] = transition.price
    if transition.outcome_snapshot:
        merged = dict(plan.get("outcome_snapshot") or {})
        merged.update(transition.outcome_snapshot)
        updated["outcome_snapshot"] = merged
    return updated


def material_plan_change(
    current: Mapping[str, Any], candidate: Mapping[str, Any], *, price_tolerance: float = 0.01
) -> bool:
    """Whether a candidate setup deserves a new version/event, not a new plan."""
    for key in ("side", "route", "order_type"):
        if str(current.get(key) or "").upper() != str(candidate.get(key) or "").upper():
            return True
    for key in ("entry", "stop"):
        try:
            if abs(float(current.get(key)) - float(candidate.get(key))) > price_tolerance:
                return True
        except (TypeError, ValueError):
            if current.get(key) != candidate.get(key):
                return True
    old_targets = list(current.get("targets") or [])
    new_targets = list(candidate.get("targets") or [])
    if len(old_targets) != len(new_targets):
        return True
    try:
        if any(abs(float(a) - float(b)) > price_tolerance for a, b in zip(old_targets, new_targets)):
            return True
    except (TypeError, ValueError):
        return old_targets != new_targets
    return False


def outcome_bucket(status: str, *, entry_hit: bool = False) -> str:
    """Map lifecycle status to research semantics without calling it PnL."""
    state = str(status or "").upper()
    if state in {"INVALIDATED", "SUPERSEDED"} and not entry_hit:
        return "NO_TRADE"
    if state == "EXPIRED":
        return "NO_TRADE"
    if state == "SL_HIT":
        return "LOSS"
    if state in {"TP1_HIT", "TP2_HIT", "TP3_HIT", "TP4_HIT", "TP5_HIT"}:
        return "TARGET_REACHED"
    if state == "BREAKEVEN":
        return "BREAKEVEN"
    if state == "CLOSED":
        return "CLOSED"
    return "OPEN"


__all__ = [
    "ACTIVE_STATES",
    "TERMINAL_STATES",
    "PlanTransition",
    "apply_transition",
    "can_transition",
    "event_key",
    "make_transition",
    "material_plan_change",
    "outcome_bucket",
]
