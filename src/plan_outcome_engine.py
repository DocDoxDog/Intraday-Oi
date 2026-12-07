"""Research-only evaluator for pending trade-plan outcomes.

It uses only M5 bars strictly after a plan's creation time. It never changes
execution permission and never places an order.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from src.trade_plan_journal import mark_plan_outcome

UTC = timezone.utc
DEFAULT_HORIZON_HOURS = 4
PLAN_FIELDS = (
    "plan_id,as_of,instrument,route,side,state_at_creation,entry,stop,targets,status"
)


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _targets(value: Any, side: str) -> list[float]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if not isinstance(value, list):
        return []

    values = sorted(
        {item for item in (_num(raw) for raw in value) if item is not None},
        reverse=str(side).upper().startswith("SHORT"),
    )
    return values


def _range_hit(bar: dict[str, Any], *, side: str, level: float) -> bool:
    high = _num(bar.get("high"))
    low = _num(bar.get("low"))
    if high is None or low is None:
        return False
    return high >= level if str(side).upper().startswith("LONG") else low <= level


def _horizon_contains(
    bar_time: datetime,
    plan_time: datetime,
    horizon_seconds: int,
) -> bool:
    return plan_time < bar_time <= plan_time + timedelta(seconds=horizon_seconds)


def _r_multiple(side: str, entry: float, exit_price: float, risk: float) -> float:
    return (exit_price - entry) / risk if side.startswith("LONG") else (entry - exit_price) / risk


def evaluate_plan(
    plan: dict[str, Any],
    bars: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    horizon_seconds: int = DEFAULT_HORIZON_HOURS * 3600,
) -> dict[str, Any] | None:
    """Return an outcome only after resolution or a fully-covered horizon."""
    plan_time = _dt(plan.get("as_of"))
    entry = _num(plan.get("entry"))
    stop = _num(plan.get("stop"))
    side = str(plan.get("side") or "").upper()

    if plan_time is None or entry is None or stop is None or side not in {"LONG", "SHORT"}:
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_PLAN",
            "outcome_horizon_seconds": int(horizon_seconds),
        }

    if (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_RISK",
            "outcome_horizon_seconds": int(horizon_seconds),
        }

    risk = abs(entry - stop)
    if risk <= 0:
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_RISK",
            "outcome_horizon_seconds": int(horizon_seconds),
        }

    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    horizon_end = plan_time + timedelta(seconds=int(horizon_seconds))

    future: list[tuple[datetime, dict[str, Any]]] = []
    for raw_bar in bars or []:
        if not isinstance(raw_bar, dict):
            continue
        bar_time = _dt(raw_bar.get("bar_time") or raw_bar.get("datetime"))
        if bar_time is None or not _horizon_contains(bar_time, plan_time, horizon_seconds):
            continue
        if _num(raw_bar.get("close")) is None:
            continue
        future.append((bar_time, raw_bar))
    future.sort(key=lambda item: item[0])

    if not future:
        return None

    coverage_complete = now_dt >= horizon_end and future[-1][0] >= horizon_end

    entry_index: int | None = None
    for index, (_, bar) in enumerate(future):
        if _range_hit(bar, side=side, level=entry):
            entry_index = index
            break

    if entry_index is None:
        if not coverage_complete:
            return None
        return {
            "status": "INVALIDATED",
            "outcome_state": "NOT_TRIGGERED",
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {
                "plan_time": plan_time.isoformat(),
                "horizon_end": horizon_end.isoformat(),
                "bars_observed": len(future),
                "entry": entry,
            },
        }

    targets = _targets(plan.get("targets"), side)
    entry_hit_at = future[entry_index][0]
    mfe = 0.0
    mae = 0.0

    for bar_time, bar in future[entry_index:]:
        high = _num(bar.get("high"))
        low = _num(bar.get("low"))
        if high is not None and low is not None:
            if side == "LONG":
                mfe = max(mfe, (high - entry) / risk)
                mae = max(mae, (entry - low) / risk)
                stop_hit = low <= stop
                target_hit = next((idx for idx, target in enumerate(targets[:3], start=1) if high >= target), None)
            else:
                mfe = max(mfe, (entry - low) / risk)
                mae = max(mae, (high - entry) / risk)
                stop_hit = high >= stop
                target_hit = next((idx for idx, target in enumerate(targets[:3], start=1) if low <= target), None)
        else:
            stop_hit = False
            target_hit = None

        # Conservative same-bar rule: SL wins if both SL and TP are touched.
        if stop_hit:
            return {
                "status": "SL",
                "outcome_state": "STOP",
                "entry_hit_at": entry_hit_at.isoformat(),
                "sl_hit_at": bar_time.isoformat(),
                "tp1_hit_at": None,
                "tp2_hit_at": None,
                "tp3_hit_at": None,
                "exit_price": stop,
                "r_multiple": -1.0,
                "mfe": round(max(0.0, mfe), 4),
                "mae": round(max(0.0, mae), 4),
                "outcome_horizon_seconds": int(horizon_seconds),
                "outcome_snapshot": {
                    "plan_time": plan_time.isoformat(),
                    "entry": entry,
                    "stop": stop,
                    "targets": targets[:3],
                    "observed_at": bar_time.isoformat(),
                    "bars_observed": len(future),
                    "same_bar_rule": "STOP_FIRST",
                },
            }

        if target_hit is not None:
            target = targets[target_hit - 1]
            return {
                "status": f"TP{target_hit}",
                "outcome_state": f"TARGET_{target_hit}",
                "entry_hit_at": entry_hit_at.isoformat(),
                f"tp{target_hit}_hit_at": bar_time.isoformat(),
                "exit_price": target,
                "r_multiple": round(_r_multiple(side, entry, target, risk), 4),
                "mfe": round(max(0.0, mfe), 4),
                "mae": round(max(0.0, mae), 4),
                "outcome_horizon_seconds": int(horizon_seconds),
                "outcome_snapshot": {
                    "plan_time": plan_time.isoformat(),
                    "entry": entry,
                    "stop": stop,
                    "targets": targets[:3],
                    "observed_at": bar_time.isoformat(),
                    "bars_observed": len(future),
                },
            }

    if not coverage_complete:
        return None

    last_time, last_bar = future[-1]
    close = _num(last_bar.get("close"))
    if close is None:
        return None

    return {
        "status": "CLOSED",
        "outcome_state": "TIMEOUT",
        "entry_hit_at": entry_hit_at.isoformat(),
        "tp1_hit_at": None,
        "tp2_hit_at": None,
        "tp3_hit_at": None,
        "sl_hit_at": None,
        "exit_price": close,
        "r_multiple": round(_r_multiple(side, entry, close, risk), 4),
        "mfe": round(max(0.0, mfe), 4),
        "mae": round(max(0.0, mae), 4),
        "outcome_horizon_seconds": int(horizon_seconds),
        "outcome_snapshot": {
            "plan_time": plan_time.isoformat(),
            "observed_at": last_time.isoformat(),
            "bars_observed": len(future),
            "entry": entry,
            "stop": stop,
            "targets": targets[:3],
        },
    }


def evaluate_open_trade_plans(
    client: Any,
    *,
    now: datetime | None = None,
    instrument: str | None = None,
    horizon_hours: int = DEFAULT_HORIZON_HOURS,
    max_plans: int = 50,
) -> dict[str, Any]:
    """Evaluate unresolved plans using bounded M5 history."""
    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    horizon_seconds = max(1, int(horizon_hours) * 3600)

    query = (
        client.table("trade_plan_journal")
        .select(PLAN_FIELDS)
        .eq("status", "OPEN")
        .lte("as_of", now_dt.isoformat())
        .order("as_of", desc=False)
        .limit(max(1, int(max_plans)))
    )
    if instrument:
        query = query.eq("instrument", instrument)

    plans = query.execute().data or []
    if not plans:
        return {
            "version": "plan-outcome-v1",
            "status": "NO_OPEN_PLANS",
            "evaluated": 0,
            "closed": 0,
            "not_ready": 0,
        }

    groups: dict[str, list[dict[str, Any]]] = {}
    for plan in plans:
        groups.setdefault(str(plan.get("instrument") or "XAU/USD"), []).append(plan)

    evaluated = 0
    closed = 0
    not_ready = 0

    for plan_instrument, group in groups.items():
        plan_times = [_dt(plan.get("as_of")) for plan in group]
        plan_times = [item for item in plan_times if item is not None]
        if not plan_times:
            continue

        start = min(plan_times) - timedelta(minutes=5)
        bars = (
            client.table("market_bars")
            .select("bar_time,open,high,low,close")
            .eq("source", "twelve_data")
            .eq("instrument", plan_instrument)
            .eq("timeframe", "m5")
            .gte("bar_time", start.isoformat())
            .lte("bar_time", now_dt.isoformat())
            .order("bar_time", desc=False)
            .limit(2500)
            .execute()
            .data
            or []
        )
        # Legacy journal rows may contain the Futures symbol (e.g. GC) while
        # Twelve Data market bars are stored in the customer CFD coordinate.
        # Fall back only when the primary instrument has no bars.
        if not bars and plan_instrument != "XAU/USD":
            bars = (
                client.table("market_bars")
                .select("bar_time,open,high,low,close")
                .eq("source", "twelve_data")
                .eq("instrument", "XAU/USD")
                .eq("timeframe", "m5")
                .gte("bar_time", start.isoformat())
                .lte("bar_time", now_dt.isoformat())
                .order("bar_time", desc=False)
                .limit(2500)
                .execute()
                .data
                or []
            )

        for plan in group:
            result = evaluate_plan(
                plan,
                bars,
                now=now_dt,
                horizon_seconds=horizon_seconds,
            )
            if result is None:
                not_ready += 1
                continue
            mark_plan_outcome(client, str(plan.get("plan_id")), result)
            evaluated += 1
            if result.get("status") != "OPEN":
                closed += 1

    return {
        "version": "plan-outcome-v1",
        "status": "VALID",
        "evaluated": evaluated,
        "closed": closed,
        "not_ready": not_ready,
        "horizon_hours": int(horizon_hours),
    }


__all__ = ["evaluate_plan", "evaluate_open_trade_plans"]
