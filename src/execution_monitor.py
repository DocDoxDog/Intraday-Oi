"""Broker-confirmed execution event contract and deterministic projections.

This module is deliberately separate from the OHLC paper-path evaluator.
It never submits, modifies, or closes orders. A position is called broker
confirmed only when events carry broker order/deal/position identifiers.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
from typing import Any, Iterable


EVENT_TYPES = frozenset({
    "ORDER_SUBMITTED",
    "ORDER_ACCEPTED",
    "ORDER_REJECTED",
    "ORDER_CANCELLED",
    "ORDER_EXPIRED",
    "DEAL",
    "POSITION_SNAPSHOT",
    "SLTP_CHANGED",
})
DEAL_ENTRY_TYPES = frozenset({"IN", "OUT", "OUT_BY", "INOUT"})
ORDER_TERMINAL = frozenset({"ORDER_REJECTED", "ORDER_CANCELLED", "ORDER_EXPIRED"})
TP_REASONS = frozenset({"TP", "TAKE_PROFIT", "DEAL_REASON_TP"})
SL_REASONS = frozenset({"SL", "STOP_LOSS", "DEAL_REASON_SL"})
STOP_OUT_REASONS = frozenset({"STOP_OUT", "SO"})
MANUAL_EXIT_REASONS = frozenset({"CLIENT", "MOBILE", "WEB", "EXPERT", "MANUAL"})


class ExecutionEventError(ValueError):
    """Raised when an incoming broker event is incomplete or ambiguous."""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _number(value: Any, field: str, *, required: bool = False, positive: bool = False) -> float | None:
    if value in (None, ""):
        if required:
            raise ExecutionEventError(f"{field} is required")
        return None
    if isinstance(value, bool):
        raise ExecutionEventError(f"{field} must be numeric")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ExecutionEventError(f"{field} must be numeric") from None
    if not math.isfinite(result):
        raise ExecutionEventError(f"{field} must be finite")
    if positive and result <= 0:
        raise ExecutionEventError(f"{field} must be greater than zero")
    return result


def _utc(value: Any, field: str = "occurred_at") -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            raise ExecutionEventError(f"{field} must be ISO-8601 with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ExecutionEventError(f"{field} must include an explicit timezone offset")
    return parsed.astimezone(timezone.utc)


def _canonical_hash(payload: dict[str, Any]) -> str:
    stable = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def normalize_execution_event(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate one normalized broker event; raw credentials/account numbers are never copied."""
    if not isinstance(payload, dict):
        raise ExecutionEventError("event payload must be an object")

    broker = _text(payload.get("broker")).upper()
    account_alias = _text(payload.get("account_alias"))
    broker_event_id = _text(payload.get("broker_event_id") or payload.get("event_id"))
    event_type = _text(payload.get("event_type")).upper()
    instrument = _text(payload.get("instrument")).upper()
    if not broker:
        raise ExecutionEventError("broker is required")
    if not account_alias:
        raise ExecutionEventError("account_alias is required; use a non-sensitive alias")
    if not broker_event_id:
        raise ExecutionEventError("broker_event_id is required for idempotency")
    if event_type not in EVENT_TYPES:
        raise ExecutionEventError(f"unsupported event_type: {event_type or 'EMPTY'}")
    if not instrument:
        raise ExecutionEventError("instrument is required")

    occurred_at = _utc(payload.get("occurred_at"))
    side = _text(payload.get("side")).upper() or None
    if side not in {None, "LONG", "SHORT"}:
        raise ExecutionEventError("side must be LONG or SHORT")

    event = {
        "schema_version": "broker-execution-v1",
        "broker": broker,
        "account_alias": account_alias,
        "broker_event_id": broker_event_id,
        "event_type": event_type,
        "occurred_at": occurred_at.isoformat(),
        "plan_id": _text(payload.get("plan_id")) or None,
        "client_order_id": _text(payload.get("client_order_id")) or None,
        "broker_order_id": _text(payload.get("broker_order_id")) or None,
        "broker_position_id": _text(payload.get("broker_position_id")) or None,
        "broker_deal_id": _text(payload.get("broker_deal_id")) or None,
        "instrument": instrument,
        "side": side,
        "deal_side": _text(payload.get("deal_side")).upper() or None,
        "deal_entry": _text(payload.get("deal_entry")).upper() or None,
        "order_type": _text(payload.get("order_type")).upper() or None,
        "order_status": _text(payload.get("order_status")).upper() or None,
        "requested_volume": _number(payload.get("requested_volume"), "requested_volume"),
        "volume": _number(payload.get("volume"), "volume"),
        "position_volume": _number(payload.get("position_volume"), "position_volume"),
        "first_fill_at": _utc(payload.get("first_fill_at"), "first_fill_at").isoformat() if payload.get("first_fill_at") else None,
        "position_status": _text(payload.get("position_status")).upper() or None,
        "price": _number(payload.get("price"), "price"),
        "avg_entry_price": _number(payload.get("avg_entry_price"), "avg_entry_price"),
        "stop_loss": _number(payload.get("stop_loss"), "stop_loss"),
        "take_profit": _number(payload.get("take_profit"), "take_profit"),
        "floating_pnl": _number(payload.get("floating_pnl"), "floating_pnl"),
        "realized_profit": _number(payload.get("realized_profit"), "realized_profit") or 0.0,
        "commission": _number(payload.get("commission"), "commission") or 0.0,
        "swap": _number(payload.get("swap"), "swap") or 0.0,
        "fee": _number(payload.get("fee"), "fee") or 0.0,
        "currency": _text(payload.get("currency")).upper() or None,
        "reason": _text(payload.get("reason")).upper() or None,
        "source": _text(payload.get("source")).upper() or "BROKER_ADAPTER",
    }

    if event_type == "ORDER_SUBMITTED" and not (
        event["broker_order_id"] or event["client_order_id"]
    ):
        raise ExecutionEventError("ORDER_SUBMITTED requires broker_order_id or client_order_id")
    if event_type in {"ORDER_ACCEPTED", "ORDER_REJECTED", "ORDER_CANCELLED", "ORDER_EXPIRED"} and not event["broker_order_id"]:
        raise ExecutionEventError(f"{event_type} requires broker_order_id")
    if event_type == "DEAL":
        if not event["broker_deal_id"]:
            raise ExecutionEventError("DEAL requires broker_deal_id")
        if not event["broker_position_id"]:
            raise ExecutionEventError("DEAL requires broker_position_id")
        if not event["broker_order_id"]:
            raise ExecutionEventError("DEAL requires broker_order_id")
        if side not in {"LONG", "SHORT"}:
            raise ExecutionEventError("DEAL requires position side LONG or SHORT")
        if event["deal_entry"] not in DEAL_ENTRY_TYPES:
            raise ExecutionEventError("DEAL requires deal_entry IN, OUT, OUT_BY or INOUT")
        event["volume"] = _number(payload.get("volume"), "volume", required=True, positive=True)
        event["price"] = _number(payload.get("price"), "price", required=True, positive=True)
    elif event_type == "POSITION_SNAPSHOT":
        if not event["broker_position_id"]:
            raise ExecutionEventError("POSITION_SNAPSHOT requires broker_position_id")
        if side not in {"LONG", "SHORT"}:
            raise ExecutionEventError("POSITION_SNAPSHOT requires side LONG or SHORT")
        event["position_volume"] = _number(payload.get("position_volume"), "position_volume", required=True)
        if event["position_volume"] < 0:
            raise ExecutionEventError("position_volume cannot be negative")
        if event["position_volume"] > 0:
            event["avg_entry_price"] = _number(payload.get("avg_entry_price"), "avg_entry_price", required=True, positive=True)
    elif event_type == "SLTP_CHANGED":
        if not event["broker_position_id"]:
            raise ExecutionEventError("SLTP_CHANGED requires broker_position_id")

    # Do not persist arbitrary broker payloads. Keep an allow-listed evidence subset.
    if event.get("reason") in TP_REASONS:
        event["reason"] = "TP"
    elif event.get("reason") in SL_REASONS:
        event["reason"] = "SL"
    elif event.get("reason") in STOP_OUT_REASONS:
        event["reason"] = "STOP_OUT"
    elif event.get("reason") in MANUAL_EXIT_REASONS:
        event["reason"] = "MANUAL"
    event["event_key"] = f"{broker}:{account_alias}:{broker_event_id}"
    return event


def _target_index(
    price: float,
    side: str,
    targets: Iterable[float],
    *,
    tick_size: float | None,
    avg_entry: float | None = None,
) -> int | None:
    levels = [float(value) for value in targets if _number(value, "target") is not None]
    tolerance = max((tick_size or 0.01) * 1.5, abs(price) * 1e-7)
    matches = [
        (abs(price - level), index)
        for index, level in enumerate(levels, start=1)
        if abs(price - level) <= tolerance
        and (
            avg_entry is None
            or (side == "LONG" and level > avg_entry)
            or (side == "SHORT" and level < avg_entry)
        )
    ]
    return min(matches)[1] if matches else None


def aggregate_order_events(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Build one broker order projection from immutable order/deal events."""
    rows = sorted(
        (normalize_execution_event(row) for row in events),
        key=lambda row: row["occurred_at"],
    )
    if not rows:
        return {"status": "UNKNOWN", "execution_mode": "BROKER_CONFIRMED", "broker_confirmed": False}
    first = rows[0]
    key = (first["broker"], first["account_alias"], first["broker_order_id"])
    if any((row["broker"], row["account_alias"], row["broker_order_id"]) != key for row in rows):
        raise ExecutionEventError("order aggregation received mixed broker/account/order IDs")

    requested = None
    filled = 0.0
    fill_notional = 0.0
    first_fill_at = None
    last_fill_at = None
    status = "UNKNOWN"
    order_type = None
    submitted_at = None
    accepted_at = None
    terminal_at = None
    plan_id = first.get("plan_id")
    client_order_id = first.get("client_order_id")
    side = first.get("side")
    for row in rows:
        requested = row.get("requested_volume") if row.get("requested_volume") is not None else requested
        order_type = row.get("order_type") or order_type
        plan_id = row.get("plan_id") or plan_id
        client_order_id = row.get("client_order_id") or client_order_id
        side = row.get("side") or side
        if row["event_type"] == "ORDER_SUBMITTED":
            status = "SUBMITTED"
            submitted_at = submitted_at or row["occurred_at"]
        elif row["event_type"] == "ORDER_ACCEPTED":
            status = "WORKING"
            accepted_at = accepted_at or row["occurred_at"]
        elif row["event_type"] == "ORDER_REJECTED":
            status = "REJECTED"
            terminal_at = row["occurred_at"]
        elif row["event_type"] == "ORDER_CANCELLED":
            status = "CANCELLED"
            terminal_at = row["occurred_at"]
        elif row["event_type"] == "ORDER_EXPIRED":
            status = "EXPIRED"
            terminal_at = row["occurred_at"]
        elif row["event_type"] == "DEAL" and row["deal_entry"] == "IN":
            volume, price = float(row["volume"]), float(row["price"])
            filled += volume
            fill_notional += volume * price
            first_fill_at = first_fill_at or row["occurred_at"]
            last_fill_at = row["occurred_at"]

    average_fill = fill_notional / filled if filled > 0 else None
    if filled > 0 and requested is not None and filled + 1e-9 >= float(requested):
        status = "FILLED"
    elif filled > 0 and status == "CANCELLED":
        status = "PARTIALLY_FILLED_CANCELLED"
    elif filled > 0 and status == "EXPIRED":
        status = "PARTIALLY_FILLED_EXPIRED"
    elif filled > 0 and status == "REJECTED":
        status = "PARTIALLY_FILLED_REJECTED"
    elif filled > 0 and requested is None:
        status = "FILL_REPORTED_TOTAL_UNKNOWN"
    elif filled > 0:
        status = "PARTIALLY_FILLED"
    elif status == "UNKNOWN":
        status = "UNKNOWN"

    return {
        "broker": first["broker"],
        "account_alias": first["account_alias"],
        "broker_order_id": first["broker_order_id"],
        "client_order_id": client_order_id,
        "plan_id": plan_id,
        "instrument": first["instrument"],
        "side": side,
        "order_type": order_type,
        "requested_volume": requested,
        "filled_volume": round(filled, 8),
        "remaining_volume": round(max(0.0, float(requested) - filled), 8) if requested is not None else None,
        "avg_fill_price": round(average_fill, 8) if average_fill is not None else None,
        "first_fill_at": first_fill_at,
        "last_fill_at": last_fill_at,
        "submitted_at": submitted_at,
        "accepted_at": accepted_at,
        "terminal_at": terminal_at,
        "status": status,
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": filled > 0,
        "broker_order_reported": True,
        "last_event_at": rows[-1]["occurred_at"],
        "event_count": len(rows),
    }


def aggregate_position_events(
    events: Iterable[dict[str, Any]],
    *,
    targets: Iterable[float] = (),
    tick_size: float | None = None,
) -> dict[str, Any]:
    """Aggregate actual entry/exit deals and broker snapshots into one position view."""
    rows = sorted(
        (normalize_execution_event(row) for row in events),
        key=lambda row: row["occurred_at"],
    )
    if not rows:
        return {"status": "UNKNOWN", "execution_mode": "BROKER_CONFIRMED", "broker_confirmed": False}
    first = rows[0]
    key = (first["broker"], first["account_alias"], first["broker_position_id"])
    if not first["broker_position_id"] or any(
        (row["broker"], row["account_alias"], row["broker_position_id"]) != key
        for row in rows
    ):
        raise ExecutionEventError("position aggregation requires one broker/account/position ID")

    entry_volume = 0.0
    exit_volume = 0.0
    entry_notional = 0.0
    exit_notional = 0.0
    first_fill_at = None
    last_fill_at = None
    realized = commission = swap = fee = 0.0
    target_hits: dict[int, dict[str, Any]] = {}
    exit_reason_counts: dict[str, int] = {}
    reconciliation = []
    latest_snapshot = None
    side = first.get("side")
    plan_id = first.get("plan_id")
    currency = first.get("currency")

    for row in rows:
        plan_id = row.get("plan_id") or plan_id
        currency = row.get("currency") or currency
        side = row.get("side") or side
        if row["event_type"] == "POSITION_SNAPSHOT":
            latest_snapshot = row
        if row["event_type"] != "DEAL":
            continue

        volume = float(row["volume"])
        price = float(row["price"])
        realized += float(row.get("realized_profit") or 0.0)
        commission += float(row.get("commission") or 0.0)
        swap += float(row.get("swap") or 0.0)
        fee += float(row.get("fee") or 0.0)
        last_fill_at = row["occurred_at"]

        deal_entry = row["deal_entry"]
        if deal_entry == "IN":
            first_fill_at = first_fill_at or row["occurred_at"]
            entry_volume += volume
            entry_notional += volume * price
        elif deal_entry in {"OUT", "OUT_BY"}:
            exit_volume += volume
            exit_notional += volume * price
            reason = str(row.get("reason") or "UNKNOWN").upper()
            exit_reason_counts[reason] = exit_reason_counts.get(reason, 0) + 1
            if exit_volume > entry_volume + 1e-8:
                reconciliation.append("EXIT_VOLUME_EXCEEDS_RECORDED_ENTRY_VOLUME")
            if reason == "TP":
                target_index = _target_index(
                    price, side or "", targets, tick_size=tick_size, avg_entry=(
                        entry_notional / entry_volume if entry_volume > 0 else None
                    )
                )
                if target_index is not None:
                    item = target_hits.setdefault(target_index, {
                        "target_index": target_index,
                        "first_executed_at": row["occurred_at"],
                        "last_executed_at": row["occurred_at"],
                        "executed_volume": 0.0,
                        "executed_notional": 0.0,
                        "deal_count": 0,
                        "broker_deal_ids": [],
                    })
                    item["last_executed_at"] = row["occurred_at"]
                    item["executed_volume"] += volume
                    item["executed_notional"] += volume * price
                    item["deal_count"] += 1
                    item["broker_deal_ids"].append(row["broker_deal_id"])
                else:
                    reconciliation.append("BROKER_TP_REASON_DOES_NOT_MATCH_PLAN_TARGET")
        elif deal_entry == "INOUT":
            reconciliation.append("INOUT_REVERSAL_REQUIRES_SEPARATE_POSITION_RECONCILIATION")

    avg_entry = entry_notional / entry_volume if entry_volume > 0 else None
    avg_exit = exit_notional / exit_volume if exit_volume > 0 else None
    open_volume = max(0.0, entry_volume - exit_volume)
    initial_volume = entry_volume

    floating_pnl = None
    current_stop = current_target = None
    if latest_snapshot:
        snapshot_volume = float(latest_snapshot.get("position_volume") or 0.0)
        if entry_volume == 0 and snapshot_volume > 0:
            initial_volume = snapshot_volume
            entry_volume = snapshot_volume
            open_volume = snapshot_volume
            avg_entry = latest_snapshot.get("avg_entry_price")
            first_fill_at = latest_snapshot.get("first_fill_at")
        elif abs(snapshot_volume - open_volume) > 1e-6:
            reconciliation.append("BROKER_SNAPSHOT_VOLUME_DIFFERS_FROM_DEAL_LEDGER")
        floating_pnl = latest_snapshot.get("floating_pnl")
        current_stop = latest_snapshot.get("stop_loss")
        current_target = latest_snapshot.get("take_profit")
        side = latest_snapshot.get("side") or side

    if latest_snapshot and float(latest_snapshot.get("position_volume") or 0.0) <= 1e-9:
        open_volume = 0.0
    status = (
        "RECONCILIATION_REQUIRED"
        if reconciliation
        else "CLOSED" if open_volume <= 1e-9 and (entry_volume > 0)
        else "PARTIALLY_CLOSED" if exit_volume > 0 and open_volume > 0
        else "OPEN" if open_volume > 0
        else "UNKNOWN"
    )
    target_list = sorted(target_hits)
    return {
        "broker": first["broker"],
        "account_alias": first["account_alias"],
        "broker_position_id": first["broker_position_id"],
        "plan_id": plan_id,
        "instrument": first["instrument"],
        "side": side,
        "status": status,
        "initial_volume": round(initial_volume, 8),
        "open_volume": round(open_volume, 8),
        "closed_volume": round(min(exit_volume, initial_volume), 8),
        "avg_entry_price": round(avg_entry, 8) if avg_entry is not None else None,
        "avg_exit_price": round(avg_exit, 8) if avg_exit is not None else None,
        "first_fill_at": first_fill_at,
        "last_fill_at": last_fill_at,
        "floating_pnl": floating_pnl,
        "realized_profit": round(realized, 8),
        "commission": round(commission, 8),
        "swap": round(swap, 8),
        "fee": round(fee, 8),
        "realized_net_pnl": round(realized + commission + swap + fee, 8),
        "currency": currency,
        "current_stop_loss": current_stop,
        "current_take_profit": current_target,
        "executed_targets": [
            {
                **target_hits[index],
                "executed_volume": round(target_hits[index]["executed_volume"], 8),
                "avg_executed_price": round(
                    target_hits[index]["executed_notional"] / target_hits[index]["executed_volume"], 8
                ) if target_hits[index]["executed_volume"] else None,
                "executed_notional": round(target_hits[index]["executed_notional"], 8),
            }
            for index in target_list
        ],
        "exit_reason_counts": exit_reason_counts,
        "closed_by": (
            next(iter(exit_reason_counts))
            if len(exit_reason_counts) == 1 and open_volume <= 1e-9
            else "MIXED" if len(exit_reason_counts) > 1 and open_volume <= 1e-9 else None
        ),
        "reconciliation_flags": sorted(set(reconciliation)),
        "execution_mode": "BROKER_CONFIRMED",
        "fill_deal_confirmed": entry_volume > 0 and first_fill_at is not None,
        "snapshot_confirmed": bool(latest_snapshot and float(latest_snapshot.get("position_volume") or 0.0) > 0),
        "fill_time_status": (
            "BROKER_DEAL_TIME_CONFIRMED" if first_fill_at is not None
            else "POSITION_SNAPSHOT_ONLY" if latest_snapshot and float(latest_snapshot.get("position_volume") or 0.0) > 0
            else "UNKNOWN"
        ),
        "broker_confirmed": entry_volume > 0 or bool(latest_snapshot and float(latest_snapshot.get("position_volume") or 0.0) > 0),
        "last_event_at": rows[-1]["occurred_at"],
        "event_count": len(rows),
    }


def load_position_events(client: Any, broker: str, account_alias: str, position_id: str) -> list[dict[str, Any]]:
    result = (
        client.table("trade_execution_events")
        .select("*")
        .eq("broker", broker.upper())
        .eq("account_alias", account_alias)
        .eq("broker_position_id", position_id)
        .order("occurred_at", desc=False)
        .limit(2000)
        .execute()
    )
    return list(result.data or [])


def load_order_events(client: Any, broker: str, account_alias: str, order_id: str) -> list[dict[str, Any]]:
    result = (
        client.table("trade_execution_events")
        .select("*")
        .eq("broker", broker.upper())
        .eq("account_alias", account_alias)
        .eq("broker_order_id", order_id)
        .order("occurred_at", desc=False)
        .limit(2000)
        .execute()
    )
    return list(result.data or [])


def load_active_execution_positions(
    client: Any,
    *,
    instrument: str | None = None,
    broker: str | None = None,
    account_alias: str | None = None,
) -> list[dict[str, Any]]:
    """Read open broker-confirmed positions without mixing paper-path states."""
    query = (
        client.table("trade_execution_positions")
        .select("*")
        .in_("status", ["OPEN", "PARTIALLY_CLOSED", "RECONCILIATION_REQUIRED"])
        .order("updated_at", desc=True)
        .limit(200)
    )
    if instrument:
        query = query.eq("instrument", instrument.upper())
    if broker:
        query = query.eq("broker", broker.upper())
    if account_alias:
        query = query.eq("account_alias", account_alias)
    result = query.execute()
    return list(result.data or [])


def refresh_execution_projections(
    client: Any,
    event: dict[str, Any],
    *,
    tick_size: float | None = None,
) -> dict[str, Any]:
    """Rebuild order/position projections from the immutable event ledger."""
    updated: dict[str, Any] = {}
    broker, alias = event["broker"], event["account_alias"]
    order_id, position_id = event.get("broker_order_id"), event.get("broker_position_id")

    if order_id:
        rows = load_order_events(client, broker, alias, order_id)
        order = aggregate_order_events(rows)
        order["updated_at"] = datetime.now(timezone.utc).isoformat()
        client.table("trade_execution_orders").upsert(
            order,
            on_conflict="broker,account_alias,broker_order_id",
        ).execute()
        updated["order"] = order

    if position_id:
        rows = load_position_events(client, broker, alias, position_id)
        targets: list[float] = []
        linked_plan_id = event.get("plan_id") or next(
            (row.get("plan_id") for row in rows if row.get("plan_id")),
            None,
        )
        if linked_plan_id:
            try:
                plan_result = (
                    client.table("trade_plan_journal")
                    .select("targets")
                    .eq("plan_id", linked_plan_id)
                    .limit(1)
                    .execute()
                )
                plan_rows = plan_result.data or []
                if plan_rows:
                    raw_targets = plan_rows[0].get("targets") or []
                    if isinstance(raw_targets, list):
                        targets = [float(value) for value in raw_targets if _number(value, "target") is not None]
            except Exception:
                # Missing legacy journal schema must not discard broker events.
                targets = []
        position = aggregate_position_events(rows, targets=targets, tick_size=tick_size)
        position["closed_at"] = (
            position.get("last_event_at") if position.get("status") == "CLOSED" else None
        )
        position["updated_at"] = datetime.now(timezone.utc).isoformat()
        client.table("trade_execution_positions").upsert(
            position,
            on_conflict="broker,account_alias,broker_position_id",
        ).execute()
        updated["position"] = position
    return updated


def persist_execution_event(client: Any, payload: dict[str, Any]) -> bool:
    """Append one broker event, then rebuild projections; duplicate IDs are no-ops."""
    event = normalize_execution_event(payload)
    row = {key: value for key, value in event.items() if key != "event_key"}
    row["event_payload"] = {
        key: event.get(key)
        for key in (
            "schema_version", "event_type", "broker_order_id", "broker_position_id",
            "broker_deal_id", "deal_entry", "reason", "source",
        )
        if event.get(key) is not None
    }
    result = client.table("trade_execution_events").upsert(
        row,
        on_conflict="broker,account_alias,broker_event_id",
        ignore_duplicates=True,
    ).execute()
    inserted = bool(result.data)
    if inserted:
        refresh_execution_projections(client, event)
    return inserted


__all__ = [
    "EVENT_TYPES",
    "ExecutionEventError",
    "aggregate_order_events",
    "aggregate_position_events",
    "load_active_execution_positions",
    "load_order_events",
    "load_position_events",
    "normalize_execution_event",
    "refresh_execution_projections",
    "persist_execution_event",
]
