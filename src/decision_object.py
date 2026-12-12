"""Immutable execution-authority contract for the live analyst."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def _unique_prices(values: Iterable[Any]) -> tuple[Decimal, ...]:
    unique = {_decimal(value) for value in values}
    return tuple(sorted(value for value in unique if value is not None))


def _side(value: Any) -> str:
    label = str(value or "").strip().upper()
    if label in {"LONG", "BUY", "BULLISH"} or label.startswith("LONG"):
        return "LONG"
    if label in {"SHORT", "SELL", "BEARISH"} or label.startswith("SHORT"):
        return "SHORT"
    return "WAIT"


@dataclass(frozen=True, slots=True)
class ImmutableDecisionObject:
    """Frozen snapshot of deterministic execution geometry and risk authority."""

    direction: str
    order_type: str | None
    entry_price: Decimal | None
    stop_loss: Decimal | None
    tp1: Decimal | None
    tp2: Decimal | None
    tp3: Decimal | None
    tp4: Decimal | None
    rr_ratio: tuple[Decimal | None, ...]
    risk_gate_status: str
    allowed_price_levels: tuple[Decimal, ...]
    route: str | None = None
    version: str = "decision-authority.v1"

    @classmethod
    def from_execution_plan(
        cls,
        execution_plan: dict[str, Any] | None,
        *,
        allowed_price_levels: Iterable[Any] = (),
    ) -> "ImmutableDecisionObject":
        plan = execution_plan if isinstance(execution_plan, dict) else {}
        pending = plan.get("pending_orders")
        primary = plan.get("primary_setup")
        primary = primary if isinstance(primary, dict) else {}
        order: dict[str, Any] = {}
        if isinstance(pending, list):
            order = next((item for item in pending if isinstance(item, dict)), {})
        if not order:
            order = primary

        direction = _side(order.get("side") or primary.get("side"))
        route = str(order.get("route") or primary.get("route") or "").strip() or None
        order_type = str(order.get("order_type") or "").strip().upper() or None

        def first_number(*values: Any) -> Decimal | None:
            for value in values:
                number = _decimal(value)
                if number is not None:
                    return number
            return None

        entry = first_number(
            order.get("entry"), order.get("trigger"), order.get("entry_reference")
        )
        stop = first_number(
            order.get("stop"), order.get("stop_loss"), order.get("original_stop")
        )
        raw_targets = order.get("targets")
        if not isinstance(raw_targets, list):
            raw_targets = [order.get(f"tp{i}") for i in range(1, 5)]
        targets = [_decimal(value) for value in raw_targets[:4]]
        targets.extend([None] * (4 - len(targets)))

        raw_rr = order.get("rr")
        if not isinstance(raw_rr, list):
            raw_rr = order.get("rr_ratio")
        rr_values = tuple(
            _decimal(value) for value in raw_rr[:4]
        ) if isinstance(raw_rr, list) else ()

        risk = order.get("risk") if isinstance(order.get("risk"), dict) else {}
        gate_status = str(
            order.get("risk_status")
            or order.get("risk_plan_status")
            or risk.get("status")
            or ""
        ).strip().upper()
        blocked = (
            bool(order.get("risk_blocked"))
            or str(plan.get("trade_permission") or "").upper() == "WAIT_RISK"
            or gate_status in {
                "BLOCKED", "FAIL", "FAILED", "WARNING", "REJECTED", "WAIT_RISK"
            }
        )
        if direction == "WAIT" or entry is None or stop is None:
            gate_status = "BLOCKED" if blocked else "PENDING"
        elif blocked:
            gate_status = "BLOCKED"
        elif gate_status == "PASS":
            gate_status = "PASS"
        else:
            gate_status = "PENDING"

        allowed = list(allowed_price_levels)
        allowed.extend([entry, stop, *targets])
        return cls(
            direction=direction,
            order_type=order_type,
            entry_price=entry,
            stop_loss=stop,
            tp1=targets[0],
            tp2=targets[1],
            tp3=targets[2],
            tp4=targets[3],
            rr_ratio=rr_values,
            risk_gate_status=gate_status,
            allowed_price_levels=_unique_prices(allowed),
            route=route,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe value copy while keeping internal tuples frozen."""
        payload = asdict(self)
        for key in (
            "entry_price", "stop_loss", "tp1", "tp2", "tp3", "tp4",
        ):
            value = payload[key]
            payload[key] = str(value) if value is not None else None
        payload["rr_ratio"] = [
            str(value) if value is not None else None for value in self.rr_ratio
        ]
        payload["allowed_price_levels"] = [
            str(value) for value in self.allowed_price_levels
        ]
        return payload


__all__ = ["ImmutableDecisionObject"]
