"""Research-only evaluator for pending trade-plan outcomes.

It uses only M5 bars strictly after a plan's creation time. It never changes
execution permission and never places an order.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, UTC
from typing import Any
from zoneinfo import ZoneInfo


DEFAULT_HORIZON_HOURS = 4
SIGNAL_FIELDS = (
    "signal_id,run_id,as_of_ts_utc,expires_at_ts_utc,instrument,route,direction,"
    "order_type,entry_price,stop_loss,tp1,tp2,tp3,tp4,regime_label,session_label,"
    "spread_at_signal,was_notified,signal_snapshot"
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
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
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
    """Grade one immutable signal against closed M5 OHLC bars.

    Candle timestamps are candle-open timestamps. The first eligible bar is
    ts_utc >= as_of_ts_utc. An unfilled order remains NOT_TRIGGERED until a
    closed candle timestamp is strictly later than expires_at_ts_utc.
    All price returns remain gross OHLC proxy values; no net PnL is inferred.
    """
    plan_time = _dt(plan.get("as_of_ts_utc") or plan.get("as_of"))
    entry = _num(plan.get("entry_price") if plan.get("entry_price") is not None else plan.get("entry"))
    evidence = plan.get("evidence_snapshot") or {}
    active_order = evidence.get("active_order") if isinstance(evidence, dict) else {}
    stop_value = (
        (active_order or {}).get("original_stop")
        or (plan.get("stop_loss") if plan.get("stop_loss") is not None else plan.get("stop"))
    )
    stop = _num(stop_value)
    side = str(plan.get("direction") or plan.get("side") or "").upper()
    order_type = str(
        plan.get("order_type") or (active_order or {}).get("order_type") or ""
    ).upper()
    targets_value = plan.get("targets")
    if targets_value is None:
        targets_value = [
            plan.get("tp1"), plan.get("tp2"), plan.get("tp3"), plan.get("tp4")
        ]
    targets = _targets(targets_value, side) if side in {"LONG", "SHORT"} else []

    if plan_time is None or entry is None or stop is None or side not in {"LONG", "SHORT"}:
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_PLAN",
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {"pnl_basis": "NO_VALID_TRADE", "cost_adjusted": False},
        }
    if (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_RISK",
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {"pnl_basis": "NO_VALID_TRADE", "cost_adjusted": False},
        }

    risk = abs(entry - stop)
    if risk <= 0:
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_RISK",
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {"pnl_basis": "NO_VALID_TRADE", "cost_adjusted": False},
        }

    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    expiry_time = _dt(plan.get("expires_at_ts_utc")) or (
        plan_time + timedelta(seconds=max(1, int(horizon_seconds)))
    )
    if expiry_time <= plan_time:
        return {
            "status": "INVALIDATED",
            "outcome_state": "INVALID_EXPIRY",
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {"pnl_basis": "NO_VALID_TRADE", "cost_adjusted": False},
        }

    observed: list[tuple[datetime, dict[str, Any]]] = []
    for raw_bar in bars or []:
        if not isinstance(raw_bar, dict):
            continue
        bar_time = _dt(raw_bar.get("bar_time") or raw_bar.get("ts_utc") or raw_bar.get("datetime"))
        if bar_time is None or bar_time < plan_time or bar_time > now_dt:
            continue
        if _num(raw_bar.get("close")) is None:
            continue
        observed.append((bar_time, raw_bar))
    observed.sort(key=lambda item: item[0])
    if not observed:
        return None

    # Entry may only occur while the pending signal is alive.
    entry_window = [
        item for item in observed if item[0] <= expiry_time
    ]
    entry_index: int | None = None
    for index, (_, bar) in enumerate(entry_window):
        if _entry_hit(bar, side=side, level=entry, order_type=order_type):
            entry_index = index
            break

    if entry_index is None:
        missed_bars = [bar for bar_time, bar in observed if bar_time <= expiry_time]
        favourable_points: list[float] = []
        for bar in missed_bars:
            high = _num(bar.get("high"))
            low = _num(bar.get("low"))
            if side == "LONG" and high is not None:
                favourable_points.append((high - entry) / risk)
            elif side == "SHORT" and low is not None:
                favourable_points.append((entry - low) / risk)
        missed_mfe_r = round(max(0.0, max(favourable_points, default=0.0)), 4)
        latest_bar_time = observed[-1][0]
        expiry_snapshot = {
            "plan_time": plan_time.isoformat(),
            "plan_expiry": expiry_time.isoformat(),
            "latest_closed_bar": latest_bar_time.isoformat(),
            "bars_in_lifetime": len(missed_bars),
            "entry": entry,
            "stop": stop,
            "targets": targets[:4],
            "pnl_basis": "NO_FILL_NO_PNL",
            "cost_adjusted": False,
        }
        if latest_bar_time > expiry_time:
            return {
                "status": "EXPIRED_UNFILLED",
                "outcome_state": "EXPIRED_UNFILLED",
                "entry_hit_at": None,
                "session": plan.get("session_label") or _session_bucket(plan_time),
                "sl_hit_at": None,
                "tp1_hit_at": None,
                "tp2_hit_at": None,
                "tp3_hit_at": None,
                "exit_price": None,
                "gross_r": None,
                "r_multiple": None,
                "mfe": None,
                "mae": None,
                "missed_mfe_r": missed_mfe_r,
                "time_to_target_seconds": None,
                "outcome_horizon_seconds": int(horizon_seconds),
                "outcome_snapshot": {
                    **expiry_snapshot,
                    "missed_mfe_basis": "MAX_FAVOURABLE_OHLC_MOVE_FROM_UNFILLED_ENTRY",
                },
            }
        return {
            "status": "NOT_TRIGGERED",
            "outcome_state": "NOT_TRIGGERED",
            "entry_hit_at": None,
            "session": plan.get("session_label") or _session_bucket(plan_time),
            "sl_hit_at": None,
            "tp1_hit_at": None,
            "tp2_hit_at": None,
            "tp3_hit_at": None,
            "exit_price": None,
            "gross_r": None,
            "r_multiple": None,
            "mfe": None,
            "mae": None,
            "missed_mfe_r": None,
            "time_to_target_seconds": None,
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": expiry_snapshot,
        }

    entry_hit_at, entry_bar = entry_window[entry_index]
    entry_high = _num(entry_bar.get("high"))
    entry_low = _num(entry_bar.get("low"))
    entry_bar_stop_hit = (
        entry_low is not None and entry_low <= stop
        if side == "LONG"
        else entry_high is not None and entry_high >= stop
    )
    entry_bar_target_hit = (
        entry_high is not None and any(entry_high >= target for target in targets[:4])
        if side == "LONG"
        else entry_low is not None and any(entry_low <= target for target in targets[:4])
    )
    base_snapshot = {
        "plan_time": plan_time.isoformat(),
        "plan_expiry": expiry_time.isoformat(),
        "entry": entry,
        "stop": stop,
        "targets": targets[:4],
        "pnl_basis": "GROSS_PRICE_ONLY",
        "cost_adjusted": False,
        "quote_fill_available": False,
    }
    if entry_bar_stop_hit and entry_bar_target_hit:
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
            "gross_r": -1.0,
            "r_multiple": -1.0,
            "mfe": 0.0,
            "mae": 1.0,
            "missed_mfe_r": None,
            "outcome_horizon_seconds": int(horizon_seconds),
            "outcome_snapshot": {
                **base_snapshot,
                "observed_at": entry_hit_at.isoformat(),
                "same_bar_rule": "STOP_FIRST_ENTRY_BAR_COLLISION",
                "entry_bar_excursions": "EXCLUDED_AMBIGUOUS",
            },
        }

    mfe = 0.0
    mae = 0.0
    horizon_end = plan_time + timedelta(seconds=max(1, int(horizon_seconds)))
    position_bars = [
        (bar_time, bar)
        for bar_time, bar in observed
        if bar_time > entry_hit_at and bar_time <= horizon_end
    ]
    for bar_time, bar in position_bars:
        high = _num(bar.get("high"))
        low = _num(bar.get("low"))
        if high is not None and low is not None:
            if side == "LONG":
                mfe = max(mfe, (high - entry) / risk)
                mae = max(mae, (entry - low) / risk)
                stop_hit = low <= stop
                target_hit = next(
                    (idx for idx, target in enumerate(targets[:4], start=1) if high >= target),
                    None,
                )
            else:
                mfe = max(mfe, (entry - low) / risk)
                mae = max(mae, (high - entry) / risk)
                stop_hit = high >= stop
                target_hit = next(
                    (idx for idx, target in enumerate(targets[:4], start=1) if low <= target),
                    None,
                )
        else:
            stop_hit = False
            target_hit = None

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
                "gross_r": -1.0,
                "r_multiple": -1.0,
                "mfe": round(max(0.0, mfe), 4),
                "mae": round(max(0.0, mae), 4),
                "missed_mfe_r": None,
                "outcome_horizon_seconds": int(horizon_seconds),
                "outcome_snapshot": {
                    **base_snapshot,
                    "observed_at": bar_time.isoformat(),
                    "same_bar_rule": "STOP_FIRST",
                },
            }

        if target_hit is not None:
            target = targets[target_hit - 1]
            gross_r = round(_r_multiple(side, entry, target, risk), 4)
            return {
                "status": f"TP{target_hit}",
                "outcome_state": f"TARGET_{target_hit}",
                "entry_hit_at": entry_hit_at.isoformat(),
                "session": _session_bucket(entry_hit_at),
                "time_to_target_seconds": int((bar_time - entry_hit_at).total_seconds()),
                f"tp{target_hit}_hit_at": bar_time.isoformat(),
                "exit_price": target,
                "gross_r": gross_r,
                "r_multiple": gross_r,
                "mfe": round(max(0.0, mfe), 4),
                "mae": round(max(0.0, mae), 4),
                "missed_mfe_r": None,
                "outcome_horizon_seconds": int(horizon_seconds),
                "outcome_snapshot": {
                    **base_snapshot,
                    "observed_at": bar_time.isoformat(),
                    "same_bar_rule": "STOP_FIRST",
                },
            }

    latest_position_bar = position_bars[-1][0] if position_bars else entry_hit_at
    coverage_complete = (
        now_dt >= horizon_end
        and any(bar_time >= horizon_end for bar_time, _ in observed)
    )
    if not coverage_complete:
        return None

    last_time, last_bar = next(
        ((bar_time, bar) for bar_time, bar in reversed(observed) if bar_time <= horizon_end),
        (None, None),
    )
    close = _num(last_bar.get("close")) if isinstance(last_bar, dict) else None
    if close is None or last_time is None:
        return None
    gross_r = round(_r_multiple(side, entry, close, risk), 4)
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
        "gross_r": gross_r,
        "r_multiple": gross_r,
        "mfe": round(max(0.0, mfe), 4),
        "mae": round(max(0.0, mae), 4),
        "missed_mfe_r": None,
        "outcome_horizon_seconds": int(horizon_seconds),
        "outcome_snapshot": {
            **base_snapshot,
            "observed_at": last_time.isoformat(),
            "bars_observed": len(observed),
            "latest_position_bar": latest_position_bar.isoformat(),
        },
    }


def evaluate_open_trade_plans(
    client: Any,
    *,
    now: datetime | None = None,
    instrument: str | None = None,
    horizon_hours: int = DEFAULT_HORIZON_HOURS,
    max_plans: int = 1000,
) -> dict[str, Any]:
    """Grade append-only signal observations into a separate paper-run ledger.

    This is an OHLC signal-path proxy, not a bid/ask broker-fill simulator.
    It never mutates trade_plan_journal and never computes or labels net R.
    """
    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    horizon_seconds = max(1, int(horizon_hours) * 3600)
    query = (
        client.table("signal_plan_ledger")
        .select(SIGNAL_FIELDS)
        .lte("as_of_ts_utc", now_dt.isoformat())
        .order("as_of_ts_utc", desc=True)
        .limit(max(1, int(max_plans)))
    )
    if instrument:
        query = query.eq("instrument", instrument)
    plans = query.execute().data or []
    if not plans:
        return {
            "version": "signal-outcome-v1",
            "status": "NO_ELIGIBLE_SIGNALS",
            "evaluated": 0,
            "closed": 0,
            "not_ready": 0,
        }

    existing = (
        client.table("trade_plan_paper_execution_runs")
        .select("signal_id,status")
        .eq("execution_model", PAPER_EXECUTION_MODEL)
        .eq("outcome_horizon_seconds", horizon_seconds)
        .execute()
        .data
        or []
    )
    terminal_statuses = {
        "EXPIRED_UNFILLED", "SL", "TP1", "TP2", "TP3", "TP4",
        "CLOSED", "INVALIDATED",
    }
    terminal_ids = {
        str(row.get("signal_id"))
        for row in existing
        if row.get("signal_id") and str(row.get("status") or "").upper() in terminal_statuses
    }
    pending = [row for row in plans if str(row.get("signal_id")) not in terminal_ids]
    if not pending:
        return {
            "version": "signal-outcome-v1",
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
        plan_times = [_dt(plan.get("as_of_ts_utc")) for plan in group]
        plan_times = [item for item in plan_times if item is not None]
        if not plan_times:
            continue
        start = min(plan_times)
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
            .limit(5000)
            .execute()
            .data
            or []
        )
        bars = [
            {**row, "bar_time": row.get("ts_utc")}
            for row in stored_bars
            if isinstance(row, dict) and row.get("is_closed") is True
        ]

        for signal in group:
            result = evaluate_plan(
                signal, bars, now=now_dt, horizon_seconds=horizon_seconds
            )
            if result is None:
                not_ready += 1
                continue
            result_session = result.get("session") or signal.get("session_label")
            payload = {
                "signal_id": str(signal.get("signal_id")),
                "instrument": plan_instrument,
                "route": signal.get("route"),
                "side": signal.get("direction"),
                "plan_as_of": signal.get("as_of_ts_utc"),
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
                "gross_r": result.get("gross_r"),
                "missed_mfe_r": result.get("missed_mfe_r"),
                "recorded_spread_usd": _num(signal.get("spread_at_signal")),
                "mfe": result.get("mfe"),
                "mae": result.get("mae"),
                "session": result_session,
                "time_to_target_seconds": result.get("time_to_target_seconds"),
                "outcome_snapshot": result.get("outcome_snapshot") or {},
                "evaluated_at": now_dt.isoformat(),
            }
            client.table("trade_plan_paper_execution_runs").upsert(
                payload,
                on_conflict="signal_id,execution_model,outcome_horizon_seconds",
            ).execute()
            evaluated += 1
            if str(result.get("status") or "").upper() != "NOT_TRIGGERED":
                closed += 1

    return {
        "version": "signal-outcome-v1",
        "status": "VALID",
        "evaluated": evaluated,
        "closed": closed,
        "not_ready": not_ready,
        "horizon_hours": int(horizon_hours),
        "execution_model": PAPER_EXECUTION_MODEL,
    }


__all__ = ["evaluate_open_trade_plans", "evaluate_plan"]
