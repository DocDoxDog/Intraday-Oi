"""Research-only evaluator for pending trade-plan outcomes.

It uses only M5 bars strictly after a plan's creation time. It never changes
execution permission and never places an order.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any


UTC = timezone.utc
DEFAULT_HORIZON_HOURS = 4
PLAN_FIELDS = (
    "plan_id,as_of,instrument,route,side,state_at_creation,entry,stop,targets,status,evidence_snapshot"
)
PAPER_EXECUTION_MODEL = "OHLC_TRIGGER_PROXY_V2"
BKK = ZoneInfo("Asia/Bangkok")


def _session_bucket(value: datetime) -> str:
    local = value.astimezone(BKK)
    minutes = local.hour * 60 + local.minute
    if 7 * 60 <= minutes < 14 * 60:
        return "ASIA"
    if 14 * 60 <= minutes < 19 * 60:
        return "LONDON"
    if 19 * 60 <= minutes < 23 * 60:
        return "NY_OVERLAP"
    if 23 * 60 <= minutes or minutes < 4 * 60:
        return "NY_LATE"
    if 4 * 60 <= minutes < 5 * 60:
        return "ROLLOVER"
    return "CLOSED"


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


def _entry_hit(bar: dict[str, Any], *, side: str, level: float, order_type: str) -> bool:
    high = _num(bar.get("high"))
    low = _num(bar.get("low"))
    if high is None or low is None:
        return False
    kind = str(order_type or "").upper()
    if kind in {"BUY_LIMIT", "BUY-LIMIT"}:
        return low <= level
    if kind in {"SELL_LIMIT", "SELL-LIMIT"}:
        return high >= level
    return high >= level if str(side).upper().startswith("LONG") else low <= level


def _horizon_contains(
    bar_time: datetime,
    plan_time: datetime,
    horizon_seconds: int,
) -> bool:
    return plan_time < bar_time <= plan_time + timedelta(seconds=horizon_seconds)


def _r_multiple(side: str, entry: float, exit_price: float, risk: float) -> float:
    return (exit_price - entry) / risk if side.startswith("LONG") else (entry - exit_price) / risk


def _market_ohlcv_symbol(instrument: str) -> str:
    """Map plan instruments to the symbol keys written by ohlcv_store."""
    raw = str(instrument or "").strip()
    normalized = raw.upper().replace("/", "").replace("-", "")
    if normalized in {"XAUUSD", "XAUUSDM"}:
        return "XAUUSD"
    if normalized.startswith("GC"):
        return "GC"
    return raw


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
    evidence = plan.get("evidence_snapshot") or {}
    active_order = evidence.get("active_order") if isinstance(evidence, dict) else {}
    # Keep initial risk immutable even when the live lifecycle trails its stop.
    stop = _num((active_order or {}).get("original_stop")) or _num(plan.get("stop"))
    side = str(plan.get("side") or "").upper()
    order_type = str(
        plan.get("order_type") or (active_order or {}).get("order_type") or ""
    ).upper()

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
        if _entry_hit(bar, side=side, level=entry, order_type=order_type):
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
    entry_hit_at, entry_bar = future[entry_index]
    entry_high = _num(entry_bar.get("high"))
    entry_low = _num(entry_bar.get("low"))
    entry_bar_stop_hit = (
        entry_low is not None and entry_low <= stop
        if side == "LONG"
        else entry_high is not None and entry_high >= stop
    )
    entry_bar_target_hit = (
        entry_high is not None and any(entry_high >= target for target in targets[:3])
        if side == "LONG"
        else entry_low is not None and any(entry_low <= target for target in targets[:3])
    )
    if entry_bar_stop_hit and entry_bar_target_hit:
        # If the fill candle spans both the stop and a target, OHLC cannot
        # prove which boundary came first. Apply the pessimistic rule only to
        # this dual-touch case; otherwise the whole entry candle stays excluded.
        return {
            "status": "SL",
            "outcome_state": "STOP",
            "entry_hit_at": entry_hit_at.isoformat(),
            "session": _session_bucket(entry_hit_at),
            "time_to_target_seconds": None,
            "sl_hit_at": entry_hit_at.isoformat(),
            "tp1_hit_at": None,
            "tp2_hit_at": None,
            "tp3_hit_at": None,
            "exit_price": stop,
            "r_multiple": -1.0,
            "mfe": 0.0,
            "mae": 1.0,
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {
                "plan_time": plan_time.isoformat(),
                "entry": entry,
                "stop": stop,
                "targets": targets[:3],
                "observed_at": entry_hit_at.isoformat(),
                "bars_observed": len(future),
                "same_bar_rule": "STOP_FIRST_ENTRY_BAR_COLLISION",
                "entry_bar_excursions": "EXCLUDED_AMBIGUOUS",
                "pnl_basis": "GROSS_PRICE_ONLY",
                "cost_adjusted": False,
            },
        }

    mfe = 0.0
    mae = 0.0

    # OHLC bars do not reveal whether the entry trigger happened before an
    # extreme in the same candle. Exclude the fill candle from excursion and
    # exit grading rather than manufacturing an intrabar sequence.
    for bar_time, bar in future[entry_index + 1:]:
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
                "session": _session_bucket(entry_hit_at),
                "time_to_target_seconds": None,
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
                    "pnl_basis": "GROSS_PRICE_ONLY",
                    "cost_adjusted": False,
                },
            }

        if target_hit is not None:
            target = targets[target_hit - 1]
            return {
                "status": f"TP{target_hit}",
                "outcome_state": f"TARGET_{target_hit}",
                "entry_hit_at": entry_hit_at.isoformat(),
                "session": _session_bucket(entry_hit_at),
                "time_to_target_seconds": int((bar_time - entry_hit_at).total_seconds()),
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
        "session": _session_bucket(entry_hit_at),
        "time_to_target_seconds": None,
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
    """Persist independent OHLC-proxy paper outcomes without mutating live lifecycle.

    This is signal-path research, not broker-fill simulation: no bid/ask quote
    or executable fill is inferred from OHLC. The separate ledger prevents
    research grading from overwriting the live trade-plan state machine.
    """
    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    horizon_seconds = max(1, int(horizon_hours) * 3600)
    eligible_statuses = [
        "OPEN", "PENDING", "RUNNING", "TP1_SECURED", "TRAILING",
        "TP1", "TP2", "TP3", "TP4", "SL", "CLOSED", "BREAKEVEN",
    ]
    query = (
        client.table("trade_plan_journal")
        .select(PLAN_FIELDS)
        .in_("status", eligible_statuses)
        .lte("as_of", now_dt.isoformat())
        .order("as_of", desc=False)
        .limit(max(1, int(max_plans)))
    )
    if instrument:
        query = query.eq("instrument", instrument)
    plans = query.execute().data or []
    if not plans:
        return {
            "version": "paper-outcome-v2",
            "status": "NO_ELIGIBLE_PLANS",
            "evaluated": 0,
            "closed": 0,
            "not_ready": 0,
        }

    existing = (
        client.table("trade_plan_paper_execution_runs")
        .select("plan_id")
        .eq("execution_model", PAPER_EXECUTION_MODEL)
        .eq("outcome_horizon_seconds", horizon_seconds)
        .execute()
        .data
        or []
    )
    completed_ids = {str(row.get("plan_id")) for row in existing}
    pending = [row for row in plans if str(row.get("plan_id")) not in completed_ids]
    if not pending:
        return {
            "version": "paper-outcome-v2",
            "status": "ALREADY_GRADED",
            "evaluated": 0,
            "closed": 0,
            "not_ready": 0,
        }

    groups: dict[str, list[dict[str, Any]]] = {}
    for plan in pending:
        groups.setdefault(str(plan.get("instrument") or "XAU/USD"), []).append(plan)

    evaluated = closed = not_ready = 0
    for plan_instrument, group in groups.items():
        plan_times = [_dt(plan.get("as_of")) for plan in group]
        plan_times = [item for item in plan_times if item is not None]
        if not plan_times:
            continue

        start = min(plan_times) - timedelta(minutes=5)
        symbol = _market_ohlcv_symbol(plan_instrument)
        stored_bars = (
            client.table("market_ohlcv")
            .select("ts_utc,open,high,low,close,is_closed")
            .eq("symbol", symbol)
            .eq("timeframe", "m5")
            .eq("is_closed", True)
            .gte("ts_utc", start.isoformat())
            .lte("ts_utc", now_dt.isoformat())
            .order("ts_utc", desc=False)
            .limit(2500)
            .execute()
            .data
            or []
        )
        # ohlcv_store writes candle-open timestamps to market_ohlcv.ts_utc.
        # Convert to the evaluator's canonical bar_time key; never substitute
        # spot bars for a different requested instrument.
        bars = [
            {**row, "bar_time": row.get("ts_utc")}
            for row in stored_bars
            if isinstance(row, dict) and row.get("is_closed") is True
        ]

        for plan in group:
            result = evaluate_plan(
                plan, bars, now=now_dt, horizon_seconds=horizon_seconds
            )
            if result is None:
                not_ready += 1
                continue
            payload = {
                "plan_id": str(plan.get("plan_id")),
                "instrument": plan_instrument,
                "route": plan.get("route"),
                "side": plan.get("side"),
                "plan_as_of": plan.get("as_of"),
                "execution_model": PAPER_EXECUTION_MODEL,
                "outcome_horizon_seconds": horizon_seconds,
                "status": result.get("status"),
                "outcome_state": result.get("outcome_state"),
                "entry_hit_at": result.get("entry_hit_at"),
                "sl_hit_at": result.get("sl_hit_at"),
                "tp1_hit_at": result.get("tp1_hit_at"),
                "tp2_hit_at": result.get("tp2_hit_at"),
                "tp3_hit_at": result.get("tp3_hit_at"),
                "exit_price": result.get("exit_price"),
                "r_multiple": result.get("r_multiple"),
                "mfe": result.get("mfe"),
                "mae": result.get("mae"),
                "session": result.get("session"),
                "time_to_target_seconds": result.get("time_to_target_seconds"),
                "outcome_snapshot": result.get("outcome_snapshot") or {},
                "evaluated_at": now_dt.isoformat(),
            }
            client.table("trade_plan_paper_execution_runs").upsert(
                payload,
                on_conflict="plan_id,execution_model,outcome_horizon_seconds",
            ).execute()
            evaluated += 1
            if result.get("status") != "OPEN":
                closed += 1

    return {
        "version": "paper-outcome-v2",
        "status": "VALID",
        "evaluated": evaluated,
        "closed": closed,
        "not_ready": not_ready,
        "horizon_hours": int(horizon_hours),
        "execution_model": PAPER_EXECUTION_MODEL,
    }


__all__ = ["evaluate_plan", "evaluate_open_trade_plans"]
