"""Immutable trade-plan journal helpers."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from src.trade_plan_engine import evaluate_active_trade_state


def _num(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _route_rows(ai: dict[str, Any]) -> list[dict[str, Any]]:
    ex = ((ai.get("trade_plan") or {}).get("execution_plan") or {})
    if not isinstance(ex, dict):
        return []
    # Journal only the routes actually published by the canonical execution
    # contract. This prevents the old four-route research surface from creating
    # multiple live PENDING plans when the execution engine publishes one.
    routes = ex.get("pending_orders")
    if not isinstance(routes, list) or not routes:
        routes = ex.get("routes")
    if not isinstance(routes, list):
        routes = [
            ex.get(k)
            for k in ("long_reclaim", "long_support", "short_rejection", "short_breakdown")
        ]
    out = []
    for r in routes:
        if not isinstance(r, dict):
            continue
        entry = _num(r.get("entry", r.get("trigger")))
        stop = _num(r.get("stop"))
        targets = [_num(x) for x in (r.get("targets") or [])]
        targets = [x for x in targets if x is not None]
        state = str(r.get("state") or "").upper()
        if entry is None or stop is None or not targets or state in {
            "NO_TRADE",
            "WAIT",
            "DATA_INSUFFICIENT",
            "INVALIDATED",
        }:
            continue
        out.append(
            {
                "route": r.get("route") or r.get("title") or r.get("strategy"),
                "side": r.get("side"),
                "state": state,
                "entry": entry,
                "stop": stop,
                "targets": targets,
                "order_type": r.get("order_type"),
                "confidence": r.get("confidence"),
                "risk": r.get("risk") or {},
                "evidence_refs": r.get("evidence_refs") or [],
            }
        )
    return out


def build_plan_journal_rows(
    parsed: dict[str, Any],
    ai: dict[str, Any],
    snapshot_id: int | None = None,
) -> list[dict[str, Any]]:
    run_id = (
        ai.get("llm_run_id")
        or (ai.get("_llm_telemetry") or {}).get("run_id")
        or str(uuid.uuid4())
    )
    state = (parsed.get("raw_series") or {}).get("market_state") or {}
    decision = state.get("decision") or {}
    base = {
        "snapshot_id": snapshot_id,
        "run_id": str(run_id),
        "instrument": (
            ((parsed.get("technical_context") or {}).get("symbol"))
            or parsed.get("symbol")
            or "XAU/USD"
        ),
        "as_of": parsed.get("observed_at") or parsed.get("retrieved_at"),
        "cfd_price": parsed.get("cfd_price"),
        "futures_price": parsed.get("future_price"),
        "market_bias": decision.get("structural_bias") or ai.get("bias"),
        "market_regime": decision.get("decision_state") or state.get("regime"),
        "analysis_status": ai.get("analysis_status"),
        "evidence_snapshot": {
            "decision": decision,
            "market_state": state,
            "gex": (parsed.get("raw_series") or {}).get("gex") or {},
            "totals": (parsed.get("raw_series") or {}).get("totals") or {},
            "technical": parsed.get("technical_context") or {},
            "macro": (parsed.get("raw_series") or {}).get("macro_state") or {},
            "historical_memory": (parsed.get("raw_series") or {}).get("historical_memory") or {},
        },
    }
    return [
        {
            **base,
            "plan_id": str(uuid.uuid4()),
            **r,
            "status": "PENDING",
            "evidence_snapshot": {
                **base["evidence_snapshot"],
                "active_order": {
                    "order_type": r.get("order_type"),
                    "original_stop": r.get("stop"),
                },
            },
            "outcome_snapshot": {
                "active_order_state": "PENDING",
                "origin_as_of": base.get("as_of"),
                "order_type": r.get("order_type"),
                "original_stop": r.get("stop"),
                "active_stop": r.get("stop"),
                "side": r.get("side"),
                "targets": r.get("targets"),
                "hit_tps": [],
            },
        }
        for r in _route_rows(ai)
    ]


def persist_trade_plan_journal(
    client: Any,
    parsed: dict[str, Any],
    ai: dict[str, Any],
    snapshot_id: int | None = None,
) -> int:
    instrument = _instrument(parsed)
    # Never duplicate the live plan after sync_active_trade_plan has already
    # created/advanced it for the same heartbeat.
    if load_active_trade_plan(client, instrument):
        return 0
    rows = build_plan_journal_rows(parsed, ai, snapshot_id)
    if not rows:
        return 0
    result = client.table("trade_plan_journal").insert(rows).execute()
    return len(result.data or rows)


ACTIVE_STATUSES = ("OPEN", "PENDING", "RUNNING", "TP1_SECURED", "TRAILING")


def _instrument(parsed: dict[str, Any]) -> str:
    return (
        ((parsed.get("technical_context") or {}).get("symbol"))
        or parsed.get("symbol")
        or "XAU/USD"
    )


def load_active_trade_plan(client: Any, instrument: str) -> dict[str, Any] | None:
    result = (
        client.table("trade_plan_journal")
        .select(
            "plan_id,instrument,as_of,route,side,state_at_creation,entry,stop,targets,"
            "status,entry_hit_at,sl_hit_at,tp1_hit_at,tp2_hit_at,tp3_hit_at,"
            "outcome_snapshot,r_multiple,exit_price"
        )
        .eq("instrument", instrument)
        .in_("status", list(ACTIVE_STATUSES))
        .order("as_of", desc=True)
        .limit(1)
        .execute()
    )
    rows = result.data or []
    return rows[0] if rows else None


def load_trade_statistics(client: Any, instrument: str = "XAU/USD") -> dict[str, Any]:
    """Return verified closed-trade performance from the journal ledger."""
    try:
        result = (
            client.table("trade_plan_journal")
            .select("status,r_multiple,outcome_state")
            .eq("instrument", instrument)
            .in_("status", ["TP1", "TP2", "TP3", "TP4", "SL", "BREAKEVEN", "CLOSED", "WIN", "LOSS", "BE"])
            .execute()
        )
        rows = result.data or []
    except Exception:
        return {"total": 0, "wins": 0, "losses": 0, "breakeven": 0, "win_rate": 0.0, "net_r": 0.0, "expectancy": 0.0}

    realized: list[float] = []
    wins = losses = breakeven = 0
    for row in rows:
        status = str(row.get("status") or row.get("outcome_state") or "").upper()
        r_value = _num(row.get("r_multiple"))
        if r_value is not None:
            realized.append(r_value)
        if status in {"TP1", "TP2", "TP3", "TP4", "WIN"}:
            wins += 1
        elif status in {"SL", "LOSS"}:
            losses += 1
        elif status in {"BREAKEVEN", "BE"}:
            breakeven += 1
    total = wins + losses + breakeven
    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "breakeven": breakeven,
        "win_rate": round((wins / total) * 100.0, 1) if total else 0.0,
        "net_r": round(sum(realized), 2),
        "expectancy": round(sum(realized) / total, 3) if total else 0.0,
    }

def _entry_touched_intrabar(parsed: dict[str, Any], entry: float | None) -> bool:
    if entry is None:
        return False
    technical = parsed.get("technical_context") or {}
    ohlcv = technical.get("ohlcv") or (parsed.get("raw_series") or {}).get("ohlcv") or {}
    rows = ohlcv.get("m15") or ohlcv.get("M15") or []
    if not rows:
        return False
    row = rows[-1] if isinstance(rows[-1], dict) else {}
    low, high = _num(row.get("low")), _num(row.get("high"))
    return low is not None and high is not None and low <= entry <= high


def _now(parsed: dict[str, Any]) -> datetime:
    raw = parsed.get("observed_at") or parsed.get("retrieved_at")
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _pending_payload(order: dict[str, Any]) -> dict[str, Any]:
    return {
        "route": order.get("route"),
        "side": order.get("side"),
        "state": "PENDING",
        "entry": _num(order.get("entry")),
        "stop": _num(order.get("stop")),
        "targets": [
            _num(x) for x in (order.get("targets") or [])
            if _num(x) is not None
        ][:4],
        "order_type": order.get("order_type"),
        "risk": {
            "rr": list(order.get("rr") or [])[:4],
            "status": order.get("risk_status"),
            "warning": order.get("risk_warning"),
        },
    }


def _insert_pending_plan(
    client: Any,
    parsed: dict[str, Any],
    execution_plan: dict[str, Any],
    *,
    snapshot_id: int | None = None,
) -> dict[str, Any] | None:
    pending_orders = [
        x for x in (execution_plan.get("pending_orders") or [])
        if isinstance(x, dict)
    ]
    if not pending_orders:
        return None
    order = pending_orders[0]
    entry = _num(order.get("entry"))
    stop = _num(order.get("stop"))
    targets = [x for x in (_num(v) for v in (order.get("targets") or [])) if x is not None]
    if entry is None or stop is None or not targets:
        return None

    state = (parsed.get("raw_series") or {}).get("market_state") or {}
    decision = state.get("decision") or {}
    instrument = _instrument(parsed)
    as_of = parsed.get("observed_at") or parsed.get("retrieved_at")
    plan_id = str(uuid.uuid4())
    outcome_snapshot = {
        "active_order_state": "PENDING",
        "origin_as_of": as_of,
        "order_type": order.get("order_type"),
        "original_stop": stop,
        "active_stop": stop,
        "side": order.get("side"),
        "targets": targets[:4],
        "hit_tps": [],
        "updated_at": _now(parsed).isoformat(),
    }
    row = {
        "plan_id": plan_id,
        "snapshot_id": snapshot_id,
        "run_id": str(uuid.uuid4()),
        "instrument": instrument,
        "as_of": as_of,
        "cfd_price": parsed.get("cfd_price"),
        "futures_price": parsed.get("future_price"),
        "market_bias": decision.get("structural_bias"),
        "market_regime": decision.get("decision_state") or state.get("regime"),
        "analysis_status": None,
        "route": order.get("route"),
        "side": order.get("side"),
        "state_at_creation": "PENDING",
        "entry": entry,
        "stop": stop,
        "targets": targets[:4],
        "confidence": order.get("confidence"),
        "risk_snapshot": order.get("risk") or {},
        "evidence_refs": order.get("evidence_refs") or [],
        "evidence_snapshot": {
            "market_state": state,
            "active_order": _pending_payload(order),
        },
        "status": "PENDING",
        "outcome_snapshot": outcome_snapshot,
    }
    client.table("trade_plan_journal").insert([row]).execute()
    return {
        **row,
        "outcome_snapshot": outcome_snapshot,
    }


def _update_plan(client: Any, plan_id: str, state: dict[str, Any]) -> None:
    payload = {
        "status": state.get("status", "PENDING"),
        "entry_hit_at": state.get("entry_hit_at"),
        "sl_hit_at": state.get("sl_hit_at"),
        "tp1_hit_at": (state.get("tp_hit_times") or {}).get("1"),
        "tp2_hit_at": (state.get("tp_hit_times") or {}).get("2"),
        "tp3_hit_at": (state.get("tp_hit_times") or {}).get("3"),
        "mfe": _num(state.get("max_favorable_r")),
        "mae": _num(state.get("max_adverse_r")),
        "exit_price": _num(state.get("exit_price")),
        "r_multiple": _num(state.get("r_multiple")),
        "outcome_state": state.get("lifecycle_state"),
        "outcome_snapshot": state,
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
    }
    client.table("trade_plan_journal").update(payload).eq("plan_id", plan_id).execute()


def _infer_order_type(active: dict[str, Any]) -> str:
    snapshot = active.get("outcome_snapshot") or {}
    stored = str(snapshot.get("order_type") or "").upper()
    if stored:
        return stored
    route = str(active.get("route") or "").upper()
    side = str(active.get("side") or "").upper()
    if route in {"BUY_BREAKOUT", "LONG_RECLAIM", "BUY_STOP"}:
        return "BUY_STOP"
    if route in {"BUY_SUPPORT", "LONG_SUPPORT", "BUY_LIMIT"}:
        return "BUY_LIMIT"
    if route in {"SELL_REJECTION", "SHORT_REJECTION", "SELL_LIMIT"}:
        return "SELL_LIMIT"
    if route in {"SELL_BREAKDOWN", "SHORT_BREAKDOWN", "SELL_STOP"}:
        return "SELL_STOP"
    return "BUY_STOP" if side.startswith("LONG") else "SELL_STOP"


def sync_active_trade_plan(
    client: Any,
    parsed: dict[str, Any],
    execution_plan: dict[str, Any],
    *,
    snapshot_id: int | None = None,
) -> dict[str, Any] | None:
    """Persist/advance one canonical live plan and return its renderer state.

    The function is fail-closed for state mutation but fail-open for delivery:
    callers should catch DB failures and continue with the normal pending plan.
    """
    instrument = _instrument(parsed)
    current = _num(parsed.get("cfd_price"))
    now = _now(parsed)
    active = load_active_trade_plan(client, instrument)

    if active:
        status = str(active.get("status") or "PENDING").upper()
        if status in {"OPEN", "PENDING"}:
            pending = [
                x for x in (execution_plan.get("pending_orders") or [])
                if isinstance(x, dict)
            ]
            current_order = pending[0] if pending else None
            active_side = str(active.get("side") or "").upper()
            active_type = _infer_order_type(active)
            current_side = str((current_order or {}).get("side") or "").upper()
            current_type = str((current_order or {}).get("order_type") or "").upper() or active_type

            # A pending plan may be refreshed only while unfilled. A route/side
            # flip is a new thesis, so close the old pending plan and allow a new one.
            entry_touched = _entry_touched_intrabar(parsed, _num(active.get("entry")))
            if (
                status == "PENDING"
                and entry_touched
            ):
                active_state = evaluate_active_trade_state(
                    active,
                    current_price=current,
                    raw_series=parsed.get("raw_series") or {},
                    now=now,
                    entry_touched=True,
                )
                active_state["origin_as_of"] = active.get("as_of")
                active_state["stats"] = load_trade_statistics(client, instrument)
                _update_plan(client, str(active["plan_id"]), active_state)
                return active_state
            if (
                status == "PENDING"
                and current_order
                and active_side == current_side
                and active_type == current_type
            ):
                updated = dict(active)
                updated["entry"] = _num(current_order.get("entry"))
                updated["stop"] = _num(current_order.get("stop"))
                updated["targets"] = [x for x in (_num(v) for v in (current_order.get("targets") or [])) if x is not None][:4]
                updated["route"] = current_order.get("route")
                snap = dict(active.get("outcome_snapshot") or {})
                snap.update({
                    "active_order_state": "PENDING",
                    "order_type": current_type,
                    "original_stop": updated["stop"],
                    "active_stop": updated["stop"],
                    "targets": updated["targets"],
                    "hit_tps": [],
                    "updated_at": now.isoformat(),
                })
                updated["outcome_snapshot"] = snap
                active = updated
                client.table("trade_plan_journal").update({
                    "route": updated["route"],
                    "side": updated["side"],
                    "entry": updated["entry"],
                    "stop": updated["stop"],
                    "targets": updated["targets"],
                    "outcome_snapshot": snap,
                }).eq("plan_id", active["plan_id"]).execute()
            elif status in {"OPEN", "PENDING"} and current_order and (
                active_side != current_side or active_type != current_type
            ):
                invalid = {
                    "status": "INVALIDATED",
                    "lifecycle_state": "INVALIDATED",
                    "updated_at": now.isoformat(),
                    "early_exit_reason": "new execution thesis replaced the pending plan",
                    "exit_price": current,
                }
                _update_plan(client, str(active["plan_id"]), invalid)
                active = None
            if active is not None:
                active_state = evaluate_active_trade_state(
                    active,
                    current_price=current,
                    raw_series=parsed.get("raw_series") or {},
                    now=now,
                )
                active_state["origin_as_of"] = active.get("as_of")
                active_state["stats"] = load_trade_statistics(client, instrument)
                _update_plan(client, str(active["plan_id"]), active_state)
                return active_state

        active_state = evaluate_active_trade_state(
            active,
            current_price=current,
            raw_series=parsed.get("raw_series") or {},
            now=now,
        )
        active_state["origin_as_of"] = active.get("as_of")
        _update_plan(client, str(active["plan_id"]), active_state)
        if active_state.get("status") in ACTIVE_STATUSES:
            return active_state
        return None

    if inserted := _insert_pending_plan(client, parsed, execution_plan, snapshot_id=snapshot_id):
        state = evaluate_active_trade_state(
            inserted,
            current_price=current,
            raw_series=parsed.get("raw_series") or {},
            now=now,
        )
        state["stats"] = load_trade_statistics(client, instrument)
        return state
    return None


def mark_plan_outcome(client: Any, plan_id: str, outcome: dict[str, Any]) -> None:
    payload = {
        "status": outcome.get("status", "CLOSED"),
        "entry_hit_at": outcome.get("entry_hit_at"),
        "sl_hit_at": outcome.get("sl_hit_at"),
        "tp1_hit_at": outcome.get("tp1_hit_at"),
        "tp2_hit_at": outcome.get("tp2_hit_at"),
        "tp3_hit_at": outcome.get("tp3_hit_at"),
        "mfe": _num(outcome.get("mfe")),
        "mae": _num(outcome.get("mae")),
        "exit_price": _num(outcome.get("exit_price")),
        "r_multiple": _num(outcome.get("r_multiple")),
        "outcome_state": outcome.get("outcome_state"),
        "outcome_horizon_seconds": (
            int(outcome["outcome_horizon_seconds"])
            if outcome.get("outcome_horizon_seconds") is not None
            else None
        ),
        "outcome_snapshot": outcome.get("outcome_snapshot") or {},
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
    }
    client.table("trade_plan_journal").update(payload).eq("plan_id", plan_id).execute()


__all__ = [
    "build_plan_journal_rows",
    "persist_trade_plan_journal",
    "mark_plan_outcome",
    "load_active_trade_plan",
    "sync_active_trade_plan",
    "load_trade_statistics",
]
