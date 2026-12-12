"""Deterministic paper-execution and fill-quality simulator.

The simulator requires a quote available after order submission plus modeled
latency. Non-marketable limit orders remain unfilled; they are never assumed to
fill at their own limit price from a static quote.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any


def _parse_utc(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} must be a valid ISO-8601 timestamp") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _positive(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be numeric") from exc
    if not isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be finite and > 0")
    return number


@dataclass(frozen=True)
class Quote:
    timestamp: str
    bid: float
    ask: float

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float:
        return max(0.0, self.ask - self.bid)


@dataclass(frozen=True)
class PaperOrder:
    order_id: str
    symbol: str
    side: str
    quantity: float
    submitted_at: str
    entry_reference: float
    stop: float | None = None
    target: float | None = None
    limit_price: float | None = None
    order_type: str = "MARKET"


@dataclass(frozen=True)
class PaperFill:
    order_id: str
    filled_at: str
    requested_price: float
    fill_price: float
    quantity: float
    spread_cost: float
    slippage_cost: float
    latency_ms: int


def simulate_fill(
    order: PaperOrder,
    quote: Quote,
    *,
    latency_ms: int = 150,
    extra_slippage_ticks: float = 0.0,
    tick_size: float = 0.01,
) -> PaperFill | None:
    """Simulate an executable fill using a quote observed after arrival.

    Returns None for an unmarketable limit order. Costs are per unit: spread
    cost is the half-spread paid to reach the BBO; slippage cost is only the
    adverse movement beyond that executable BBO, preventing double-counting.
    """
    side = str(order.side).upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL")
    order_type = str(
        order.order_type or ("LIMIT" if order.limit_price is not None else "MARKET")
    ).upper()
    if order_type not in {"MARKET", "LIMIT", "BUY_LIMIT", "SELL_LIMIT"}:
        raise ValueError("unsupported paper order type")
    if order_type == "BUY_LIMIT" and side != "BUY":
        raise ValueError("BUY_LIMIT requires BUY side")
    if order_type == "SELL_LIMIT" and side != "SELL":
        raise ValueError("SELL_LIMIT requires SELL side")
    is_limit = order_type in {"LIMIT", "BUY_LIMIT", "SELL_LIMIT"}
    if is_limit and order.limit_price is None:
        raise ValueError("limit order requires limit_price")
    if not is_limit and order.limit_price is not None:
        raise ValueError("market order cannot carry limit_price")

    bid = _positive(quote.bid, "quote.bid")
    ask = _positive(quote.ask, "quote.ask")
    if ask < bid:
        raise ValueError("quote.ask must be >= quote.bid")

    quantity = _positive(order.quantity, "order.quantity")
    requested = _positive(
        order.limit_price if is_limit else order.entry_reference,
        "order price",
    )
    tick = _positive(tick_size, "tick_size")
    if isinstance(latency_ms, bool) or int(latency_ms) < 0:
        raise ValueError("latency_ms must be an integer >= 0")
    try:
        extra_ticks = float(extra_slippage_ticks)
    except (TypeError, ValueError) as exc:
        raise ValueError("extra_slippage_ticks must be numeric") from exc
    if not isfinite(extra_ticks) or extra_ticks < 0:
        raise ValueError("extra_slippage_ticks must be finite and >= 0")

    submitted = _parse_utc(order.submitted_at, "order.submitted_at")
    quote_time = _parse_utc(quote.timestamp, "quote.timestamp")
    arrival = submitted + timedelta(milliseconds=int(latency_ms))
    if quote_time < arrival:
        raise ValueError("quote predates order arrival after modeled latency")

    marketable = (
        not is_limit
        or (side == "BUY" and requested >= ask)
        or (side == "SELL" and requested <= bid)
    )
    if not marketable:
        return None

    base_executable = ask if side == "BUY" else bid
    spread_cost = abs(base_executable - quote.mid)
    adverse_slippage = extra_ticks * tick
    raw_fill = (
        base_executable + adverse_slippage
        if side == "BUY"
        else base_executable - adverse_slippage
    )

    if is_limit:
        # A limit caps the worst price. If modeled impact breaches it, the
        # order does not cross beyond its limit and incurs no such extra cost.
        fill_price = (
            min(raw_fill, requested) if side == "BUY" else max(raw_fill, requested)
        )
    else:
        fill_price = raw_fill

    adverse_from_reference = (
        max(0.0, fill_price - order.entry_reference)
        if side == "BUY"
        else max(0.0, order.entry_reference - fill_price)
    )
    # The reference-to-fill adverse movement already contains the half-spread
    # when the reference is the mid. Subtract it so total cost is not doubled.
    slippage_cost = max(0.0, adverse_from_reference - spread_cost)
    if not isfinite(fill_price) or fill_price <= 0:
        raise ValueError("simulated fill price is invalid")

    return PaperFill(
        order_id=order.order_id,
        filled_at=quote_time.isoformat(),
        requested_price=requested,
        fill_price=fill_price,
        quantity=quantity,
        spread_cost=round(spread_cost, 8),
        slippage_cost=round(slippage_cost, 8),
        latency_ms=int((quote_time - submitted).total_seconds() * 1000),
    )


def evaluate_fill_quality(
    fill: PaperFill, *, tick_size: float = 0.01
) -> dict[str, Any]:
    tick = _positive(tick_size, "tick_size")
    total_cost = fill.spread_cost + fill.slippage_cost
    ticks = total_cost / tick
    return {
        **asdict(fill),
        "cost_basis": "PER_UNIT",
        "total_execution_cost": total_cost,
        "total_cost_ticks": ticks,
        "quality": (
            "GOOD"
            if total_cost <= tick * 2
            else "WATCH"
            if total_cost <= tick * 5
            else "POOR"
        ),
    }


__all__ = [
    "PaperFill",
    "PaperOrder",
    "Quote",
    "evaluate_fill_quality",
    "simulate_fill",
]
