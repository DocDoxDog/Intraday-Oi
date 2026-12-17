"""Immutable trade-plan journal helpers."""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timedelta, UTC
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

from src.trade_plan_engine import evaluate_active_trade_state
from src.market_state import desk_note_schedule


def _num(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        number = float(v)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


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
                "expires_at_utc": desk_note_schedule(base.get("as_of")).get("valid_until"),
                "expires_at_ict": desk_note_schedule(base.get("as_of")).get("valid_until_label"),
            },
        }
        for r in _route_rows(ai)
    ]



def _signal_identity_number(value: Any) -> str | None:
    number = _num(value)
    if number is None:
        return None
    # Stable decimal spelling avoids UUID changes from equivalent JSON number forms.
    from decimal import Decimal

    normalized = Decimal(str(number)).normalize()
    return "0" if normalized == 0 else format(normalized, "f")


def _signal_identity_id(
    *,
    as_of: datetime,
    expires_at: datetime,
    instrument: str,
    route: str,
    direction: str,
    order_type: str | None,
    entry: Any,
    stop: Any,
    targets: list[Any],
) -> str:
    identity = {
        "version": "signal-identity-v1",
        "as_of_ts_utc": as_of.astimezone(UTC).isoformat(timespec="microseconds"),
        "expires_at_ts_utc": expires_at.astimezone(UTC).isoformat(timespec="microseconds"),
        "instrument": str(instrument or "XAU/USD").strip().upper(),
        "route": str(route or "UNSPECIFIED").strip().upper(),
        "direction": str(direction or "").strip().upper(),
        "order_type": str(order_type or "").strip().upper() or None,
        "entry_price": _signal_identity_number(entry),
        "stop_loss": _signal_identity_number(stop),
        "targets": [_signal_identity_number(value) for value in targets[:5]],
    }
    canonical = json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"intraday-oi:{canonical}"))


_SIGNAL_BKK = ZoneInfo("Asia/Bangkok")


def _as_utc_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _signal_session(value: datetime) -> str:
    local = value.astimezone(_SIGNAL_BKK)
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


def _signal_regime(parsed: dict[str, Any]) -> str:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    gex = raw.get("gex") or {}
    totals = raw.get("totals") or {}
    candidates = [
        state.get("gex_regime"),
        state.get("regime"),
        (state.get("decision") or {}).get("gex_regime"),
        gex.get("regime") if isinstance(gex, dict) else None,
        totals.get("gex_regime") if isinstance(totals, dict) else None,
    ]
    for candidate in candidates:
        label = str(candidate or "").upper().replace("-", "_").replace(" ", "_")
        if "PIN" in label:
            return "PINNING"
        if "POS_GEX" in label or "POSITIVE_GAMMA" in label or label == "POSITIVE":
            return "POS_GEX"
        if "NEG_GEX" in label or "NEGATIVE_GAMMA" in label or label == "NEGATIVE":
            return "NEG_GEX"

    if isinstance(gex, dict):
        for key in ("net_gex", "total_gex", "gex_total", "net_gamma", "gamma_exposure"):
            value = _num(gex.get(key))
            if value is not None:
                return "POS_GEX" if value > 0 else "NEG_GEX" if value < 0 else "PINNING"
    if isinstance(totals, dict):
        for key in ("net_gex", "total_gex", "gex_total", "net_gamma"):
            value = _num(totals.get(key))
            if value is not None:
                return "POS_GEX" if value > 0 else "NEG_GEX" if value < 0 else "PINNING"
    return "UNKNOWN"



def build_signal_plan_ledger_rows(
    parsed: dict[str, Any],
    ai: dict[str, Any],
    *,
    snapshot_id: int | None = None,
    was_notified: bool = False,
    expiry_hours: int = 4,
) -> list[dict[str, Any]]:
    """Build immutable signal records independently of active-trade state."""
    plans = build_plan_journal_rows(parsed, ai, snapshot_id)
    if not plans:
        return []

    # OHLC-only research contract: no Bid/Ask bridge or estimated spread is used.
    # Keep quote-cost fields explicitly NULL until a separately approved evidence source exists.
    bid = ask = spread = None
    raw = parsed.get("raw_series") or {}
    basis_anchor = raw.get("cfd_anchor") or parsed.get("cfd_anchor") or {}
    basis = _num(parsed.get("basis_diff"))
    if basis is None and isinstance(basis_anchor, dict):
        basis = _num(
            basis_anchor.get("anchor_basis")
            if basis_anchor.get("anchor_basis") is not None
            else basis_anchor.get("basis_futures_minus_cfd")
        )
    if basis is None:
        basis = _num(parsed.get("gc_xau_basis"))

    records: list[dict[str, Any]] = []
    for plan in plans:
        as_of = _as_utc_datetime(plan.get("as_of"))
        if as_of is None:
            continue
        targets = list(plan.get("targets") or [])[:5]
        direction = str(plan.get("side") or "").upper()
        if direction in {"BUY", "BULLISH"}:
            direction = "LONG"
        elif direction in {"SELL", "BEARISH"}:
            direction = "SHORT"
        if direction not in {"LONG", "SHORT"}:
            continue
        evidence = plan.get("evidence_snapshot") or {}
        expires_at = as_of + timedelta(hours=max(1, int(expiry_hours)))
        instrument = str(plan.get("instrument") or "XAU/USD")
        route = str(plan.get("route") or "UNSPECIFIED")
        order_type = str(plan.get("order_type") or "").upper() or None
        entry_price = _num(plan.get("entry"))
        stop_loss = _num(plan.get("stop"))
        signal_id = _signal_identity_id(
            as_of=as_of,
            expires_at=expires_at,
            instrument=instrument,
            route=route,
            direction=direction,
            order_type=order_type,
            entry=entry_price,
            stop=stop_loss,
            targets=targets,
        )
        records.append({
            "signal_id": signal_id,
            "run_id": str(plan.get("run_id") or uuid.uuid4()),
            "as_of_ts_utc": as_of.isoformat(),
            "expires_at_ts_utc": expires_at.isoformat(),
            "snapshot_id": snapshot_id,
            "instrument": instrument,
            "route": route,
            "direction": direction,
            "order_type": order_type,
            "entry_price": entry_price,
            "stop_loss": stop_loss,
            "tp1": targets[0] if len(targets) > 0 else None,
            "tp2": targets[1] if len(targets) > 1 else None,
            "tp3": targets[2] if len(targets) > 2 else None,
            "tp4": targets[3] if len(targets) > 3 else None,
            "tp5": targets[4] if len(targets) > 4 else None,
            "regime_label": _signal_regime(parsed),
            "session_label": _signal_session(as_of),
            "gc_xau_basis": basis,
            "bid_at_signal": bid,
            "ask_at_signal": ask,
            "spread_at_signal": spread,
            "was_notified": bool(was_notified),
            "signal_snapshot": {
                "identity_version": "signal-identity-v1",
                "confidence": plan.get("confidence"),
                "risk": plan.get("risk") or {},
                "evidence_refs": plan.get("evidence_refs") or [],
                "market_regime": plan.get("market_regime"),
                "market_bias": plan.get("market_bias"),
                "analysis_status": plan.get("analysis_status"),
                "evidence_snapshot": evidence,
            },
        })
    return records


def append_signal_plan_ledger(
    client: Any,
    parsed: dict[str, Any],
    ai: dict[str, Any],
    *,
    snapshot_id: int | None = None,
    was_notified: bool = False,
    expiry_hours: int = 4,
) -> int:
    """Persist each signal once using its deterministic identity key.

    Conflict handling is DO NOTHING: a repeated heartbeat cannot mutate the
    original point-in-time evidence snapshot or notification flag. This
    deliberately never inspects or mutates the live trade-plan journal.
    """
    rows = build_signal_plan_ledger_rows(
        parsed,
        ai,
        snapshot_id=snapshot_id,
        was_notified=was_notified,
        expiry_hours=expiry_hours,
    )
    if not rows:
        return 0
    result = client.table("signal_plan_ledger").upsert(
        rows,
        on_conflict="signal_id",
        ignore_duplicates=True,
    ).execute()
    return len(result.data or [])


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
            .in_("status", ["TP1", "TP2", "TP3", "TP4", "TP5", "SL", "BREAKEVEN", "CLOSED", "WIN", "LOSS", "BE"])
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
        if status in {"TP1", "TP2", "TP3", "TP4", "TP5", "WIN"}:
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

def _bar_time(row: dict[str, Any]) -> datetime | None:
    raw = row.get("ts_utc") or row.get("datetime") or row.get("time")
    if raw is None:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (TypeError, ValueError):
        return None


def _load_lifecycle_bars(
    client: Any,
    parsed: dict[str, Any],
    plan: dict[str, Any],
) -> list[dict[str, Any]]:
    """Prefer stored M5 path, falling back to M15/current technical bars."""
    start_raw = plan.get("as_of") or (plan.get("outcome_snapshot") or {}).get("origin_as_of")
    start_dt = _bar_time({"ts_utc": start_raw}) if start_raw else None
    technical = parsed.get("technical_context") or {}
    ohlcv = technical.get("ohlcv") or (parsed.get("raw_series") or {}).get("ohlcv") or {}

    for timeframe in ("m5", "m15"):
        def _is_after_start(row: dict[str, Any]) -> bool:
            bar_time = _bar_time(row)
            return bar_time is not None and (
                start_dt is None or bar_time >= start_dt
            )

        rows = ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or []
        rows = [dict(row) for row in rows if isinstance(row, dict)]
        if rows:
            filtered = [row for row in rows if _is_after_start(row)]
            if filtered:
                return sorted(
                    filtered,
                    key=lambda row: _bar_time(row)
                    or datetime.min.replace(tzinfo=UTC),
                )

        try:
            result = (
                client.table("market_ohlcv")
                .select("ts_utc,open,high,low,close,volume,is_closed")
                .eq("symbol", "XAUUSD")
                .eq("timeframe", timeframe)
                .order("ts_utc", desc=False)
                .limit(2000)
                .execute()
            )
            rows = result.data or []
            filtered = [row for row in rows if _is_after_start(row)]
            if filtered:
                return sorted(
                    filtered,
                    key=lambda row: _bar_time(row)
                    or datetime.min.replace(tzinfo=UTC),
                )
        except Exception:
            continue
    return []


def _touch(a: float, b: float, level: float) -> bool:
    return min(a, b) <= level <= max(a, b)


def _segment_hits(a: float, b: float, levels: list[tuple[str, int | None, float]]) -> list[tuple[str, int | None, float]]:
    if abs(b - a) <= 1e-12:
        return []
    hits: list[tuple[float, str, int | None, float]] = []
    for name, index, level in levels:
        if _touch(a, b, level):
            fraction = (level - a) / (b - a)
            if 0.0 <= fraction <= 1.0:
                hits.append((fraction, name, index, level))
    hits.sort(key=lambda item: item[0])
    return [(name, index, level) for _, name, index, level in hits]


def _build_path_summary(
    client: Any,
    parsed: dict[str, Any],
    plan: dict[str, Any],
) -> dict[str, Any]:
    entry = _num(plan.get("entry"))
    stop = _num(plan.get("stop"))
    targets = [_num(x) for x in (plan.get("targets") or [])]
    targets = [x for x in targets if x is not None][:5]
    side = str(plan.get("side") or "").upper()
    if entry is None or stop is None or side not in {"LONG", "SHORT"}:
        return {}

    risk = abs(entry - stop)
    if risk <= 0:
        return {}

    rows = _load_lifecycle_bars(client, parsed, plan)
    if not rows:
        return {}

    snapshot = plan.get("outcome_snapshot") or {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    expiry_raw = snapshot.get("expires_at_utc")
    if not expiry_raw and plan.get("as_of"):
        expiry_raw = desk_note_schedule(plan.get("as_of")).get("valid_until")
    expiry_dt = _bar_time({"ts_utc": expiry_raw}) if expiry_raw else None
    active_stop = _num(snapshot.get("active_stop")) or stop
    hit_tps: list[int] = [int(x) for x in snapshot.get("hit_tps") or [] if str(x).isdigit()]
    tp_hit_times: dict[str, str] = dict(snapshot.get("tp_hit_times") or {})
    entry_touched = bool(plan.get("entry_hit_at") or snapshot.get("entry_hit_at"))
    entry_hit_at: str | None = plan.get("entry_hit_at") or snapshot.get("entry_hit_at")
    recorded_entry_time = (
        _bar_time({"ts_utc": entry_hit_at}) if entry_hit_at else None
    )
    # Reconstruct the fill bar instead of replaying pre-entry candles as an
    # already-open position. A RUNNING/secured plan can have several M5 bars
    # between creation and its actual entry.
    # Never infer that a position was open merely from its current lifecycle
    # status. Without a recorded fill time, reconstruct the entry from OHLC.
    active = False
    max_favorable_r = 0.0
    max_adverse_r = 0.0
    closed_status: str | None = None
    exit_price: float | None = None
    closed_at: str | None = None

    for row in rows:
        ts = _bar_time(row)
        if ts is None or (expiry_dt is not None and ts >= expiry_dt):
            continue
        if recorded_entry_time is not None and ts < recorded_entry_time:
            continue
        replay_entry_bar = recorded_entry_time is not None and ts == recorded_entry_time
        if recorded_entry_time is not None and ts > recorded_entry_time:
            active = True
        if replay_entry_bar:
            active = False
        o = _num(row.get("open"))
        h = _num(row.get("high"))
        l = _num(row.get("low"))
        close = _num(row.get("close"))
        if o is None or h is None or l is None or close is None:
            continue

        # Conservative deterministic OHLC path. It is a lifecycle audit path,
        # not a claim about tick-by-tick execution order.
        points = [o, l, h, close] if close >= o else [o, h, l, close]
        for seg_a, seg_b in pairwise(points):
            if not active:
                if _touch(seg_a, seg_b, entry):
                    entry_touched = True
                    active = True
                    entry_hit_at = entry_hit_at or ts.isoformat()
                    seg_a = entry
                else:
                    continue

            # Track excursion after entry using the traversed segment.
            favorable_start = seg_a
            favorable_end = seg_b
            if side == "LONG":
                max_favorable_r = max(max_favorable_r, (max(favorable_start, favorable_end) - entry) / risk)
                max_adverse_r = min(max_adverse_r, (min(favorable_start, favorable_end) - entry) / risk)
            else:
                max_favorable_r = max(max_favorable_r, (entry - min(favorable_start, favorable_end)) / risk)
                max_adverse_r = min(max_adverse_r, (entry - max(favorable_start, favorable_end)) / risk)

            levels: list[tuple[str, int | None, float]] = [
                ("STOP", None, active_stop),
            ]
            for idx, target in enumerate(targets, start=1):
                if idx not in hit_tps:
                    levels.append((f"TP{idx}", idx, target))

            for name, index, level in _segment_hits(seg_a, seg_b, levels):
                if name == "STOP":
                    closed_status = "BREAKEVEN" if hit_tps and abs(active_stop - entry) <= 1e-9 else "SL"
                    exit_price = active_stop
                    closed_at = ts.isoformat()
                    break
                if index is not None:
                    hit_tps.append(index)
                    hit_tps.sort()
                    tp_hit_times[str(index)] = ts.isoformat()
                    if index == 1 and abs(active_stop - entry) > 1e-9:
                        active_stop = entry
                        # A single M5 segment may hit TP1 and then reverse through
                        # entry. Re-check the remaining path so BE is not missed.
                        if _touch(level, seg_b, entry):
                            closed_status = "BREAKEVEN"
                            exit_price = entry
                            closed_at = ts.isoformat()
                            break
                    if targets and index == len(targets):
                        closed_status = f"TP{index}"
                        exit_price = level
                        closed_at = ts.isoformat()
                        break
            if closed_status:
                break

        if replay_entry_bar and not closed_status:
            # The persisted lifecycle says this bar contained the entry. If
            # timestamp precision or a gap-open prevents reconstructing the
            # exact crossing, keep subsequent bars active but do not score any
            # part of this fill bar before the recorded entry.
            active = True

        if closed_status:
            break

    return {
        "entry_touched": entry_touched,
        "entry_hit_at": entry_hit_at,
        "hit_tps": hit_tps,
        "tp_hit_times": tp_hit_times,
        "active_stop": active_stop,
        "active_stop_reason": "TP1_BREAKEVEN" if 1 in hit_tps and abs(active_stop - entry) <= 1e-9 else None,
        "max_favorable_r": round(max_favorable_r, 6),
        "max_adverse_r": round(max_adverse_r, 6),
        "mfe_points": round(max_favorable_r * risk, 4),
        "mae_points": round(max_adverse_r * risk, 4),
        "closed_status": closed_status,
        "exit_price": exit_price,
        "closed_at": closed_at,
    }




def _now(parsed: dict[str, Any]) -> datetime:
    raw = parsed.get("observed_at") or parsed.get("retrieved_at")
    try:
        value = datetime.fromisoformat(str(raw))
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    except (TypeError, ValueError):
        return datetime.now(UTC)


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
        ][:5],
        "order_type": order.get("order_type"),
        "risk": {
            "rr": list(order.get("rr") or [])[:5],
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

    # Journal insertion is an order-publication boundary: do not create a new
    # pending plan unless the canonical execution permission and the last-mile
    # Spot Reference both still authorize it. Existing plans are managed above
    # this function and are deliberately unaffected by this gate.
    primary = execution_plan.get("primary_setup") or {}
    permission = str(
        execution_plan.get("trade_permission")
        or primary.get("trade_permission")
        or order.get("trade_permission")
        or ""
    ).upper()
    if permission != "PLACE_PENDING_ORDERS":
        parsed.setdefault("raw_series", {})["trade_plan_insert_gate"] = {
            "status": "BLOCKED",
            "reason": "EXECUTION_PERMISSION_NOT_PLACE_PENDING_ORDERS",
            "permission": permission or "MISSING",
        }
        return None

    raw = parsed.get("raw_series") or {}
    snapshot = (
        parsed.get("delivery_price_snapshot")
        or raw.get("delivery_price_snapshot")
        or {}
    )
    price_quality = str(snapshot.get("quality_status") or "").upper()
    late_refresh = raw.get("late_price_refresh") or {}
    if price_quality != "FRESH" or late_refresh.get("new_entries_allowed") is False:
        parsed.setdefault("raw_series", {})["trade_plan_insert_gate"] = {
            "status": "BLOCKED",
            "reason": "SPOT_REFERENCE_NOT_FRESH",
            "price_quality": price_quality or "MISSING",
            "late_refresh_reason": late_refresh.get("reason"),
        }
        return None

    data_truth = str(
        raw.get("data_truth")
        or parsed.get("data_truth")
        or ((raw.get("market_state") or {}).get("data_truth") or "")
    ).upper()
    if data_truth and data_truth != "FRESH":
        parsed.setdefault("raw_series", {})["trade_plan_insert_gate"] = {
            "status": "BLOCKED",
            "reason": "MARKET_DATA_NOT_FRESH",
            "data_truth": data_truth,
        }
        return None

    parsed.setdefault("raw_series", {})["trade_plan_insert_gate"] = {
        "status": "ALLOWED",
        "reason": "FRESH_SPOT_AND_PLACE_PENDING_PERMISSION",
        "price_quality": price_quality,
    }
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
    expiry = desk_note_schedule(as_of)
    outcome_snapshot = {
        "active_order_state": "PENDING",
        "origin_as_of": as_of,
        "order_type": order.get("order_type"),
        "original_stop": stop,
        "active_stop": stop,
        "side": order.get("side"),
        "targets": targets[:5],
        "hit_tps": [],
        "expires_at_utc": expiry.get("valid_until"),
        "expires_at_ict": expiry.get("valid_until_label"),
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
        "targets": targets[:5],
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
        "tp4_hit_at": (state.get("tp_hit_times") or {}).get("4"),
        "mfe": _num(state.get("max_favorable_r")),
        "mae": _num(state.get("max_adverse_r")),
        "exit_price": _num(state.get("exit_price")),
        "r_multiple": _num(state.get("r_multiple")),
        "outcome_state": state.get("lifecycle_state"),
        "outcome_snapshot": state,
        "evaluated_at": datetime.now(UTC).isoformat(),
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
    fallback_active_plan: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Advance the journal plan; recover a missing row from the durable Git mirror."""
    instrument = _instrument(parsed)
    current = _num(parsed.get("cfd_price"))
    now = _now(parsed)
    active = load_active_trade_plan(client, instrument)
    recovered_from_git_ledger = False
    if active is None and isinstance(fallback_active_plan, dict):
        fallback_status = str(fallback_active_plan.get("status") or "").upper()
        fallback_expiry = fallback_active_plan.get("expires_at_utc")
        fallback_expiry_dt = (
            _bar_time({"ts_utc": fallback_expiry}) if fallback_expiry else None
        )
        fallback_expired = (
            fallback_status in {"PENDING", "OPEN"}
            and fallback_expiry_dt is not None
            and now >= fallback_expiry_dt
            and not fallback_active_plan.get("entry_hit_at")
        )
        if fallback_status in ACTIVE_STATUSES and not fallback_expired:
            outcome = dict(fallback_active_plan.get("outcome_snapshot") or {})
            outcome.setdefault("order_type", fallback_active_plan.get("order_type"))
            outcome.setdefault("original_stop", fallback_active_plan.get("original_stop"))
            outcome.setdefault("active_stop", fallback_active_plan.get("active_stop"))
            outcome.setdefault("hit_tps", fallback_active_plan.get("hit_tps") or [])
            outcome.setdefault("tp_hit_times", fallback_active_plan.get("tp_hit_times") or {})
            outcome.setdefault("expires_at_utc", fallback_expiry)
            outcome.setdefault("expires_at_ict", fallback_active_plan.get("expires_at_ict"))
            active = {
                "plan_id": fallback_active_plan.get("plan_id"),
                "instrument": instrument,
                "as_of": fallback_active_plan.get("origin_as_of"),
                "route": fallback_active_plan.get("route"),
                "side": fallback_active_plan.get("side"),
                "entry": fallback_active_plan.get("entry"),
                "stop": fallback_active_plan.get("original_stop"),
                "targets": list(fallback_active_plan.get("targets") or [])[:5],
                "status": fallback_status,
                "entry_hit_at": fallback_active_plan.get("entry_hit_at"),
                "outcome_snapshot": outcome,
            }
            recovered_from_git_ledger = True

    closed_trade_state: dict[str, Any] | None = None

    def _finalize_state(plan: dict[str, Any], path: dict[str, Any]) -> dict[str, Any]:
        snapshot = plan.get("outcome_snapshot") or {}
        expiry_raw = snapshot.get("expires_at_utc") if isinstance(snapshot, dict) else None
        expiry_schedule = desk_note_schedule(plan.get("as_of")) if plan.get("as_of") else {}
        if not expiry_raw:
            expiry_raw = expiry_schedule.get("valid_until")
        expiry_label = (
            (snapshot.get("expires_at_ict") if isinstance(snapshot, dict) else None)
            or expiry_schedule.get("valid_until_label")
        )
        expiry_dt = _bar_time({"ts_utc": expiry_raw}) if expiry_raw else None
        expired_unfilled = bool(
            str(plan.get("status") or "").upper() == "PENDING"
            and expiry_dt is not None
            and now >= expiry_dt
            and not path.get("entry_touched")
            and not plan.get("entry_hit_at")
        )
        state = evaluate_active_trade_state(
            plan,
            current_price=None if expired_unfilled else current,
            raw_series=parsed.get("raw_series") or {},
            now=now,
            path_summary=path,
            entry_touched=bool(path.get("entry_touched")),
        )
        state["origin_as_of"] = plan.get("as_of")
        state["expires_at_utc"] = expiry_raw
        state["expires_at_ict"] = expiry_label
        if expired_unfilled and state.get("status") == "PENDING":
            state["status"] = "EXPIRED"
            state["lifecycle_state"] = "EXPIRED"
            state["expiry_reason"] = "PLAN_EXPIRED_UNFILLED"
        state["stats"] = load_trade_statistics(client, instrument)
        _update_plan(client, str(plan["plan_id"]), state)
        return state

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
            path = _build_path_summary(client, parsed, active)
            entry_touched = bool(path.get("entry_touched"))

            # A fresh thesis is not an order-management instruction. Preserve the
            # original pending geometry until price touches Entry or an explicit
            # invalidation/expiry rule closes this exact plan.
            # Do not replace Entry/SL/TP with values from the latest heartbeat.
            if status == "PENDING" and not entry_touched and current_order:
                current_identity = (
                    active_side,
                    active_type,
                    _num(active.get("entry")),
                    _num(active.get("stop")),
                    tuple(_num(v) for v in (active.get("targets") or [])),
                )
                thesis_identity = (
                    current_side,
                    current_type,
                    _num(current_order.get("entry")),
                    _num(current_order.get("stop")),
                    tuple(_num(v) for v in (current_order.get("targets") or [])),
                )
                # Record the latest thesis for audit without mutating the active order.
                if current_identity != thesis_identity:
                    snap = dict(active.get("outcome_snapshot") or {})
                    snap["latest_thesis"] = {
                        "observed_at": now.isoformat(),
                        "side": current_side,
                        "order_type": current_type,
                        "entry": _num(current_order.get("entry")),
                        "stop": _num(current_order.get("stop")),
                        "targets": [
                            value for value in (
                                _num(v) for v in (current_order.get("targets") or [])
                            ) if value is not None
                        ][:5],
                        "does_not_replace_active_plan": True,
                    }
                    client.table("trade_plan_journal").update({
                        "outcome_snapshot": snap,
                    }).eq("plan_id", active["plan_id"]).execute()
                    active["outcome_snapshot"] = snap

            if active is not None:
                active_state = _finalize_state(active, path)
                if active_state.get("status") in ACTIVE_STATUSES:
                    if recovered_from_git_ledger:
                        active_state["recovered_from_git_ledger"] = True
                    return active_state
                closed_trade_state = active_state

        else:
            path = _build_path_summary(client, parsed, active)
            active_state = _finalize_state(active, path)
            if active_state.get("status") in ACTIVE_STATUSES:
                if recovered_from_git_ledger:
                    active_state["recovered_from_git_ledger"] = True
                return active_state
            closed_trade_state = active_state

    if inserted := _insert_pending_plan(
        client,
        parsed,
        execution_plan,
        snapshot_id=snapshot_id,
    ):
        next_state = evaluate_active_trade_state(
            inserted,
            current_price=current,
            raw_series=parsed.get("raw_series") or {},
            now=now,
        )
        next_state["stats"] = load_trade_statistics(client, instrument)
        if closed_trade_state:
            next_state["closed_trade"] = closed_trade_state
        return next_state
    return closed_trade_state

def mark_plan_outcome(client: Any, plan_id: str, outcome: dict[str, Any]) -> None:
    payload = {
        "status": outcome.get("status", "CLOSED"),
        "entry_hit_at": outcome.get("entry_hit_at"),
        "sl_hit_at": outcome.get("sl_hit_at"),
        "tp1_hit_at": outcome.get("tp1_hit_at"),
        "tp2_hit_at": outcome.get("tp2_hit_at"),
        "tp3_hit_at": outcome.get("tp3_hit_at"),
        "tp4_hit_at": outcome.get("tp4_hit_at"),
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
        "evaluated_at": datetime.now(UTC).isoformat(),
    }
    client.table("trade_plan_journal").update(payload).eq("plan_id", plan_id).execute()


__all__ = [
    "build_plan_journal_rows",
    "load_active_trade_plan",
    "load_trade_statistics",
    "mark_plan_outcome",
    "persist_trade_plan_journal",
    "sync_active_trade_plan",
]
