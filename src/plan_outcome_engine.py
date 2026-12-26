"""Research-only evaluator for pending trade-plan outcomes.

It uses only M5 bars strictly after a plan's creation time. It never changes
execution permission and never places an order.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta, UTC
from typing import Any
from zoneinfo import ZoneInfo

try:
    from .market_calendar import is_bar_open
    from .performance_metrics import expectancy_stats
    from .quality_tracking import resolve_forecast
except ImportError:  # script-style execution with src/ on sys.path
    from market_calendar import is_bar_open
    from performance_metrics import expectancy_stats
    from quality_tracking import resolve_forecast


DEFAULT_HORIZON_HOURS = 4
SIGNAL_FIELDS = (
    "signal_id,run_id,as_of_ts_utc,expires_at_ts_utc,instrument,route,direction,"
    "order_type,entry_price,stop_loss,tp1,tp2,tp3,tp4,tp5,regime_label,session_label,"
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
        return "XAU/USD"
    if normalized.startswith("GC"):
        return "GC"
    return raw


def _bar_coverage(
    bars: list[dict[str, Any]], start: datetime, end: datetime
) -> dict[str, Any]:
    """Count M5 bars missing between fill and resolution while the market was open."""
    step = timedelta(minutes=5)
    seen = sorted({
        t for bar in bars or [] if isinstance(bar, dict) and _num(bar.get("close")) is not None
        for t in [_dt(bar.get("bar_time") or bar.get("ts_utc") or bar.get("datetime"))]
        if t is not None and start <= t <= end
    })
    missing = 0
    max_gap = 0
    for previous, current in zip(seen, seen[1:]):
        slot = previous + step
        run = 0
        while slot < current:
            if is_bar_open(slot, "m5", "EXNESS_XAUUSD"):
                run += 1
            slot += step
        missing += run
        max_gap = max(max_gap, run * 300)
    expected = len(seen) + missing
    return {
        "expected_bars": expected,
        "observed_bars": len(seen),
        "bar_coverage_pct": round(100.0 * len(seen) / expected, 2) if expected else None,
        "max_gap_sec": max_gap,
        "data_gap_flag": missing > 0,
    }


def _net_r(plan: dict[str, Any], result: dict[str, Any]) -> float | None:
    """Gross R minus spread and slippage. Unknown spread means unknown net."""
    gross = _num(result.get("gross_r"))
    spread = _num(plan.get("spread_at_signal"))
    entry = _num(plan.get("entry_price", plan.get("entry")))
    stop = _num(plan.get("stop_loss", plan.get("stop")))
    slippage = _num(os.environ.get("OI_SLIPPAGE_USD", "0")) or 0.0
    if None in (gross, spread, entry, stop) or entry == stop:
        return None
    return round(gross - (spread + slippage) / abs(entry - stop), 4)


def _failure_tag(
    plan: dict[str, Any], bars: list[dict[str, Any]], result: dict[str, Any],
    *, now: datetime | None, horizon_seconds: int,
) -> str:
    """Why a stop-out happened, using only what OHLC can show."""
    snapshot = result["outcome_snapshot"]
    if snapshot.get("data_gap_flag"):
        return "DATA_ARTIFACT"
    side = str(plan.get("direction") or plan.get("side") or "").upper()
    targets = snapshot.get("targets") or _targets(plan.get("targets") or [plan.get("tp1")], side)
    stopped = _dt(result.get("sl_hit_at"))
    planned = _dt(plan.get("as_of_ts_utc") or plan.get("as_of"))
    if not targets or stopped is None or planned is None:
        return "UNCLASSIFIED"
    end = planned + timedelta(seconds=horizon_seconds)
    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    for bar in bars:
        when = _dt(bar.get("bar_time") or bar.get("ts_utc") or bar.get("datetime"))
        if when and stopped < when <= min(end, now_dt) and _range_hit(bar, side=side, level=targets[0]):
            return "EARLY_SL_THEN_HIT_TP"
    if now_dt < end:
        return "PENDING_HORIZON"
    if (_num(result.get("mfe")) or 0.0) < 0.3:
        return "DIRECTION_WRONG"
    if str(plan.get("regime_label") or "").upper() in {"POS_GEX", "PINNING"}:
        return "CHOP_IN_POSITIVE_GAMMA"
    return "UNCLASSIFIED"


# Engine tag -> quant_trade_reviews.failure_type. Unclassified and pending stay out.
_REVIEW_TYPES = {
    "DIRECTION_WRONG": "DIRECTION_WRONG",
    "EARLY_SL_THEN_HIT_TP": "EARLY_SL_THEN_HIT_TP",
    "CHOP_IN_POSITIVE_GAMMA": "CHOP_OVERTRADED",
    "DATA_ARTIFACT": "DATA_OR_BASIS_ARTIFACT",
}


def _save_review(client: Any, signal_id: str, result: dict[str, Any], reviewed_at: datetime) -> bool:
    """Store a classified stop-out. Never lets a review failure stop grading."""
    snapshot = result.get("outcome_snapshot") or {}
    failure = _REVIEW_TYPES.get(str(snapshot.get("failure_tag") or ""))
    if not failure:
        return True
    coverage = _num(snapshot.get("bar_coverage_pct"))
    try:
        client.table("quant_trade_reviews").upsert(
            {
                "plan_id": signal_id,
                "failure_type": failure,
                "gross_r": result.get("gross_r"),
                "net_r": snapshot.get("net_r"),
                "bar_coverage_pct": None if coverage is None else max(0.0, min(100.0, coverage)),
                "reviewed_at": reviewed_at.isoformat(),
            },
            on_conflict="plan_id",
        ).execute()
    except Exception:
        return False
    return True


def evaluate_plan(
    plan: dict[str, Any],
    bars: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    horizon_seconds: int = DEFAULT_HORIZON_HOURS * 3600,
) -> dict[str, Any] | None:
    """Grade a plan, then annotate filled outcomes with bar coverage."""
    result = _grade_plan(plan, bars, now=now, horizon_seconds=horizon_seconds)
    if result and result.get("entry_hit_at"):
        snapshot = result["outcome_snapshot"]
        start = _dt(result["entry_hit_at"])
        end = _dt(snapshot.get("observed_at"))
        if start and end:
            snapshot.update(_bar_coverage(bars, start, end))
        snapshot["net_r"] = _net_r(plan, result)
        if result.get("status") == "SL":
            snapshot["failure_tag"] = _failure_tag(plan, bars, result, now=now, horizon_seconds=horizon_seconds)
    return result


def _grade_plan(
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
    # A bare "LIMIT" takes its direction from the trade side.
    if order_type == "LIMIT" and side in {"LONG", "SHORT"}:
        order_type = "BUY_LIMIT" if side == "LONG" else "SELL_LIMIT"
    targets_value = plan.get("targets")
    if targets_value is None:
        targets_value = [
            plan.get("tp1"), plan.get("tp2"), plan.get("tp3"), plan.get("tp4"), plan.get("tp5")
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
            "targets": targets[:5],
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
                "tp4_hit_at": None,
                "tp5_hit_at": None,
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
        entry_high is not None and any(entry_high >= target for target in targets[:5])
        if side == "LONG"
        else entry_low is not None and any(entry_low <= target for target in targets[:5])
    )
    base_snapshot = {
        "plan_time": plan_time.isoformat(),
        "plan_expiry": expiry_time.isoformat(),
        "entry": entry,
        "stop": stop,
        "targets": targets[:5],
        "pnl_basis": "GROSS_PRICE_ONLY",
        "cost_adjusted": False,
        "quote_fill_available": False,
    }
    # A limit order fills before price can travel on to the stop, so that loss
    # is certain. For stop/unknown orders a stop-only fill bar stays ambiguous.
    limit_fill = order_type.replace("-", "_") in {"BUY_LIMIT", "SELL_LIMIT"}
    if entry_bar_stop_hit and (entry_bar_target_hit or limit_fill):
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
                "same_bar_rule": (
                    "STOP_FIRST_ENTRY_BAR_COLLISION" if entry_bar_target_hit else "STOP_ON_ENTRY_BAR"
                ),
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
                    (idx for idx, target in enumerate(targets[:5], start=1) if high >= target),
                    None,
                )
            else:
                mfe = max(mfe, (entry - low) / risk)
                mae = max(mae, (high - entry) / risk)
                stop_hit = high >= stop
                target_hit = next(
                    (idx for idx, target in enumerate(targets[:5], start=1) if low <= target),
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


def _fetch_paged_rows(
    query_factory: Any,
    *,
    page_size: int = 1000,
    max_rows: int = 10000,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch ordered PostgREST rows in bounded pages and report cap truncation."""
    size = max(1, min(1000, int(page_size)))
    cap = max(1, int(max_rows))
    rows: list[dict[str, Any]] = []
    offset = 0
    while offset < cap:
        requested = min(size, cap - offset)
        page = query_factory().range(offset, offset + requested - 1).execute().data or []
        batch = [row for row in page if isinstance(row, dict)]
        rows.extend(batch)
        if len(page) < requested:
            return rows, False
        offset += len(page)
        if not page:
            return rows, False
    # Probe one row beyond the cap so an exactly-full final page is not
    # mistaken for a complete dataset.
    extra = query_factory().range(cap, cap).execute().data or []
    return rows, bool(extra)


def summarize_paper_outcomes(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize genuinely filled/closed OHLC paper outcomes, not live P&L."""
    wins = losses = breakeven = unfilled_expired = invalidated = not_triggered = gap_affected = 0
    filled_r: list[float] = []
    net_r: list[float] = []
    failures: dict[str, int] = {}
    for row in rows or []:
        status = str(row.get("status") or "").upper()
        if status == "INVALIDATED":
            invalidated += 1
            continue
        if status == "EXPIRED_UNFILLED":
            unfilled_expired += 1
            continue
        if status == "NOT_TRIGGERED":
            not_triggered += 1
            continue
        if not row.get("entry_hit_at"):
            continue
        if row.get("data_gap_flag") is True:
            gap_affected += 1
            continue
        if _num(row.get("gross_r")) is not None:
            filled_r.append(_num(row.get("gross_r")))
        if _num(row.get("net_r")) is not None:
            net_r.append(_num(row.get("net_r")))
        if row.get("failure_tag"):
            failures[str(row["failure_tag"])] = failures.get(str(row["failure_tag"]), 0) + 1
        if status in {"TP1", "TP2", "TP3", "TP4", "TP5", "WIN"}:
            wins += 1
        elif status in {"SL", "LOSS"}:
            losses += 1
        elif status in {"BREAKEVEN", "BE"}:
            breakeven += 1
        elif status == "CLOSED":
            gross_r = _num(row.get("gross_r"))
            if gross_r is not None and gross_r > 0:
                wins += 1
            elif gross_r is not None and gross_r < 0:
                losses += 1
            elif gross_r == 0:
                breakeven += 1

    sample = wins + losses + breakeven
    result: dict[str, Any] = {
        "execution_model": PAPER_EXECUTION_MODEL,
        "basis": "OHLC_GROSS_PROXY_NOT_REALIZED_PNL",
        "closed_filled_count": sample,
        "wins": wins,
        "losses": losses,
        "breakeven": breakeven,
        "unfilled_expired": unfilled_expired,
        "not_triggered": not_triggered,
        "invalidated": invalidated,
        "gap_affected_excluded": gap_affected,
        "gross": expectancy_stats(filled_r),
        "net": expectancy_stats(net_r),
        "failure_counts": failures,
        "win_rate_status": "SUPPRESSED_INSUFFICIENT_SAMPLE" if sample < 30 else "SUPPRESSED_WIDE_UNCERTAINTY",
    }
    if sample:
        rate = wins / sample
        z = 1.96
        denominator = 1 + z * z / sample
        center = (rate + z * z / (2 * sample)) / denominator
        margin = (
            z
            * math.sqrt((rate * (1 - rate) / sample) + (z * z / (4 * sample * sample)))
            / denominator
        )
        lower = max(0.0, center - margin)
        upper = min(1.0, center + margin)
        result["win_rate_95ci"] = [round(lower * 100, 1), round(upper * 100, 1)]
        if sample >= 30 and (upper - lower) <= 0.40:
            result["win_rate_percent"] = round(rate * 100, 1)
            result["win_rate_status"] = "AVAILABLE"
    else:
        result["win_rate_95ci"] = None
    return result


def fetch_paper_outcome_summary(
    client: Any,
    *,
    instrument: str | None = None,
    horizon_seconds: int | None = None,
    max_rows: int = 50000,
) -> dict[str, Any]:
    """Fetch closed paper rows for research reporting, isolated from live journals."""
    def build_query():
        query = (
            client.table("trade_plan_paper_execution_runs")
            .select("signal_id,status,entry_hit_at,gross_r,data_gap_flag:outcome_snapshot->data_gap_flag,"
                    "net_r:outcome_snapshot->net_r,failure_tag:outcome_snapshot->>failure_tag")
            .eq("execution_model", PAPER_EXECUTION_MODEL)
            .order("evaluated_at", desc=True)
        )
        if instrument:
            query = query.eq("instrument", instrument)
        if horizon_seconds is not None:
            query = query.eq("outcome_horizon_seconds", max(1, int(horizon_seconds)))
        return query

    rows, truncated = _fetch_paged_rows(
        build_query,
        page_size=1000,
        max_rows=max_rows,
    )
    summary = summarize_paper_outcomes(rows)
    summary.update({
        "status": "PARTIAL_LIMIT_REACHED" if truncated else "VALID",
        "rows_fetched": len(rows),
        "truncated": truncated,
    })
    # A capped history is not a complete denominator; do not publish a win rate.
    if truncated:
        summary.pop("win_rate_percent", None)
        summary["win_rate_status"] = "SUPPRESSED_INCOMPLETE_HISTORY"
    return summary


def evaluate_open_trade_plans(
    client: Any,
    *,
    now: datetime | None = None,
    instrument: str | None = None,
    horizon_hours: int = DEFAULT_HORIZON_HOURS,
    max_plans: int = 1000,
) -> dict[str, Any]:
    """Grade immutable signal observations into a separate gross-OHLC paper ledger.

    This is an OHLC signal-path proxy, not a bid/ask broker-fill simulator.
    It never mutates trade_plan_journal and never computes or labels net R.
    """
    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    horizon_seconds = max(1, int(horizon_hours) * 3600)

    def build_plan_query():
        query = (
            client.table("signal_plan_ledger")
            .select(SIGNAL_FIELDS)
            .lte("as_of_ts_utc", now_dt.isoformat())
            .order("as_of_ts_utc", desc=True)
        )
        if instrument:
            query = query.eq("instrument", instrument)
        return query

    plans, plans_truncated = _fetch_paged_rows(
        build_plan_query,
        page_size=1000,
        max_rows=max(1, int(max_plans)),
    )
    diagnostics: dict[str, Any] = {
        "plans_requested": max(1, int(max_plans)),
        "plans_fetched": len(plans),
        "plans_truncated": plans_truncated,
        "bars_fetched_by_instrument": {},
        "bars_truncated_by_instrument": {},
    }
    if not plans:
        return {
            "version": "signal-outcome-v2",
            "status": "PARTIAL_LIMIT_REACHED" if plans_truncated else "NO_ELIGIBLE_SIGNALS",
            "evaluated": 0,
            "closed": 0,
            "filled": 0,
            "unfilled_expired": 0,
            "invalidated": 0,
            "not_triggered": 0,
            "not_ready": 0,
            "diagnostics": diagnostics,
        }

    signal_ids = [
        str(row.get("signal_id"))
        for row in plans
        if row.get("signal_id")
    ]
    existing: list[dict[str, Any]] = []
    # Restrict outcome lookups to the current signal page and split IN filters
    # into modest batches to avoid URL/query-size limits.
    for start in range(0, len(signal_ids), 200):
        id_batch = signal_ids[start:start + 200]
        if not id_batch:
            continue
        rows = (
            client.table("trade_plan_paper_execution_runs")
            .select("signal_id,status,failure_tag:outcome_snapshot->>failure_tag")
            .in_("signal_id", id_batch)
            .eq("execution_model", PAPER_EXECUTION_MODEL)
            .eq("outcome_horizon_seconds", horizon_seconds)
            .execute()
            .data
            or []
        )
        existing.extend(row for row in rows if isinstance(row, dict))

    terminal_statuses = {
        "EXPIRED_UNFILLED", "SL", "TP1", "TP2", "TP3", "TP4", "TP5",
        "CLOSED", "INVALIDATED",
    }
    terminal_ids = {
        str(row.get("signal_id"))
        for row in existing
        if row.get("signal_id") and str(row.get("status") or "").upper() in terminal_statuses
        # A stop-out stays open for review until its horizon has passed.
        and row.get("failure_tag") != "PENDING_HORIZON"
    }
    pending = [row for row in plans if str(row.get("signal_id")) not in terminal_ids]
    if not pending:
        return {
            "version": "signal-outcome-v2",
            "status": "PARTIAL_LIMIT_REACHED" if plans_truncated else "ALREADY_GRADED",
            "evaluated": 0,
            "closed": 0,
            "filled": 0,
            "unfilled_expired": 0,
            "invalidated": 0,
            "not_triggered": 0,
            "not_ready": 0,
            "diagnostics": diagnostics,
        }

    groups: dict[str, list[dict[str, Any]]] = {}
    for plan in pending:
        groups.setdefault(str(plan.get("instrument") or "XAU/USD"), []).append(plan)

    evaluated = closed = filled = unfilled_expired = invalidated = not_triggered = not_ready = 0
    any_bars_truncated = False
    for plan_instrument, group in groups.items():
        plan_times = [_dt(plan.get("as_of_ts_utc")) for plan in group]
        plan_times = [item for item in plan_times if item is not None]
        if not plan_times:
            continue
        start = min(plan_times)
        symbol = _market_ohlcv_symbol(plan_instrument)

        def build_bar_query():
            return (
                client.table("market_bars")
                .select("bar_time,open,high,low,close,is_final")
                .eq("source", "twelve_data")
                .eq("instrument", symbol)
                .eq("timeframe", "m5")
                .eq("is_final", True)
                .gte("bar_time", start.isoformat())
                .lte("bar_time", now_dt.isoformat())
                .order("bar_time", desc=False)
            )

        stored_bars, bars_truncated = _fetch_paged_rows(
            build_bar_query,
            page_size=1000,
            max_rows=100000,
        )
        any_bars_truncated = any_bars_truncated or bars_truncated
        diagnostics["bars_fetched_by_instrument"][plan_instrument] = len(stored_bars)
        diagnostics["bars_truncated_by_instrument"][plan_instrument] = bars_truncated
        bars = [
            {**row}
            for row in stored_bars
            if isinstance(row, dict) and row.get("is_final") is True
        ]

        for signal in group:
            result = evaluate_plan(
                signal, bars, now=now_dt, horizon_seconds=horizon_seconds
            )
            if result is None:
                not_ready += 1
                continue
            result_session = result.get("session") or signal.get("session_label")
            status = str(result.get("status") or "").upper()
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
                "tp4_hit_at": result.get("tp4_hit_at"),
                "tp5_hit_at": result.get("tp5_hit_at"),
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
            if not _save_review(client, str(signal.get("signal_id")), result, now_dt):
                diagnostics["review_write_errors"] = diagnostics.get("review_write_errors", 0) + 1
            try:
                resolve_forecast(client, str(signal.get("signal_id")), result, now_dt)
            except Exception:
                diagnostics["forecast_write_errors"] = diagnostics.get("forecast_write_errors", 0) + 1
            evaluated += 1
            has_fill = bool(result.get("entry_hit_at"))
            if has_fill and status in {"SL", "TP1", "TP2", "TP3", "TP4", "TP5", "CLOSED"}:
                filled += 1
                closed += 1
            elif status == "EXPIRED_UNFILLED":
                unfilled_expired += 1
            elif status == "INVALIDATED":
                invalidated += 1
            elif status == "NOT_TRIGGERED":
                not_triggered += 1

    diagnostics["signal_history_truncated"] = plans_truncated
    diagnostics["bar_history_truncated"] = any_bars_truncated
    return {
        "version": "signal-outcome-v2",
        "status": "PARTIAL_LIMIT_REACHED" if plans_truncated or any_bars_truncated else "VALID",
        "evaluated": evaluated,
        "closed": closed,
        "filled": filled,
        "unfilled_expired": unfilled_expired,
        "invalidated": invalidated,
        "not_triggered": not_triggered,
        "not_ready": not_ready,
        "horizon_hours": int(horizon_hours),
        "execution_model": PAPER_EXECUTION_MODEL,
        "diagnostics": diagnostics,
    }


__all__ = [
    "evaluate_open_trade_plans",
    "evaluate_plan",
    "fetch_paper_outcome_summary",
    "summarize_paper_outcomes",
]
