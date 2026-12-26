"""Deterministic conditional trade-plan state machine.

The analyst proposes context; this module decides whether a setup is merely armed,
has triggered, or is confirmed. It never places an order.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from src.confirmation_engine import confirm_setup
from src.risk_engine import evaluate_setup_risk
from src.direction_gate import resolve_execution_bias


def _n(v: Any) -> float | None:
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


ACTIVE_TRADE_STATES = {"PENDING", "RUNNING", "TP1_SECURED", "TRAILING"}
FINAL_TRADE_STATES = {"CLOSED", "SL", "TP1", "TP2", "TP3", "TP4", "INVALIDATED", "BREAKEVEN"}


def _targets(value: Any) -> list[float]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if not isinstance(value, list):
        return []
    out: list[float] = []
    for raw in value:
        number = _n(raw)
        if number is not None and number not in out:
            out.append(number)
    return out


def _pending_triggered(order_type: str, side: str, current: float, entry: float) -> bool:
    order_type = str(order_type or "").upper()
    side = str(side or "").upper()
    if order_type == "BUY_STOP" or side.startswith("LONG") and "STOP" in order_type:
        return current >= entry
    if order_type == "BUY_LIMIT" or side.startswith("LONG"):
        return current <= entry
    if order_type == "SELL_STOP" or side.startswith("SHORT") and "STOP" in order_type:
        return current <= entry
    if order_type == "SELL_LIMIT" or side.startswith("SHORT"):
        return current >= entry
    return False


def _structure_invalidation(raw_series: dict[str, Any], side: str, current: float) -> tuple[bool, str]:
    state = raw_series.get("market_state") or {}
    gamma = state.get("gamma") or {}
    flip = _n(gamma.get("gamma_flip"))
    side = str(side or "").upper()
    reasons: list[str] = []
    if flip is not None:
        if side.startswith("LONG") and current < flip:
            reasons.append(f"Gamma Flip {_f_active(flip)}")
        elif side.startswith("SHORT") and current > flip:
            reasons.append(f"Gamma Flip {_f_active(flip)}")

    psychology = raw_series.get("market_psychology") or {}
    events = psychology.get("structure_events") or []
    for event in reversed(events):
        if not isinstance(event, dict):
            continue
        label = str(event.get("event") or "").upper()
        direction = str(event.get("direction") or "").upper()
        reaction = str(event.get("reaction") or "").upper()
        if label in {"CHOCH", "BOS"} or reaction in {"REJECT_UP", "REJECT_DOWN"}:
            if side.startswith("LONG") and (direction == "DOWN" or reaction in {"REJECT_UP", "REJECT_DOWN"} and "UP" in reaction):
                reasons.append("โครงสร้างเปลี่ยนเป็นฝั่งลง")
                break
            if side.startswith("SHORT") and direction == "UP":
                reasons.append("โครงสร้างเปลี่ยนเป็นฝั่งขึ้น")
                break
    return bool(reasons), " / ".join(dict.fromkeys(reasons))


def _f_active(value: float) -> str:
    return f"{value:,.2f}"


def evaluate_active_trade_state(
    plan: dict[str, Any],
    *,
    current_price: float | None,
    raw_series: dict[str, Any] | None = None,
    now: datetime | None = None,
    entry_touched: bool = False,
    path_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Advance a persisted plan through PENDING/RUNNING/secured/trailing states.

    This is deterministic and has no broker authority. It uses the persisted
    original geometry once a trade is running; newer pending plans cannot
    overwrite Entry/Original SL/TPs.
    """
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    raw_series = raw_series or {}
    snapshot = plan.get("outcome_snapshot") or {}
    if not isinstance(snapshot, dict):
        snapshot = {}

    status = str(plan.get("status") or snapshot.get("status") or "PENDING").upper()
    if status == "OPEN":
        status = "PENDING"
    side = str(plan.get("side") or snapshot.get("side") or "").upper()
    order_type = str(snapshot.get("order_type") or plan.get("order_type") or "").upper()
    entry = _n(plan.get("entry"))
    original_stop = _n(snapshot.get("original_stop"))
    if original_stop is None:
        original_stop = _n(plan.get("stop"))
    active_stop = _n(snapshot.get("active_stop"))
    if active_stop is None:
        active_stop = original_stop
    targets = _targets(plan.get("targets"))
    rr = [_risk_reward(side, entry, original_stop, target) for target in targets]
    hit_tps = [int(x) for x in snapshot.get("hit_tps", []) if str(x).isdigit()]
    hit_times = snapshot.get("tp_hit_times") or {}
    entry_hit_at = plan.get("entry_hit_at") or snapshot.get("entry_hit_at")

    result = {
        "version": "active-order-v1",
        "execution_mode": "OHLC_TRIGGER_PROXY",
        "execution_source": "MARKET_OHLC_RECONCILIATION",
        "broker_confirmed": False,
        "plan_id": str(plan.get("plan_id") or ""),
        "status": status,
        "lifecycle_state": status,
        "route": plan.get("route"),
        "side": side,
        "order_type": order_type,
        "entry": entry,
        "original_stop": original_stop,
        "active_stop": active_stop,
        "targets": targets[:4],
        "rr": rr[:4],
        "origin_as_of": plan.get("as_of") or snapshot.get("origin_as_of"),
        "entry_hit_at": entry_hit_at,
        "hit_tps": hit_tps,
        "tp_hit_times": hit_times,
        "current_price": current_price,
        "unrealized_points": None,
        "unrealized_r": None,
        "early_exit": False,
        "early_exit_reason": "",
        "active_stop_reason": snapshot.get("active_stop_reason"),
        "updated_at": now_dt.isoformat(),
    }
    if entry is None or original_stop is None or current_price is None or side not in {"LONG", "SHORT"}:
        result["status"] = "PENDING"
        result["lifecycle_state"] = "PENDING"
        return result

    risk = abs(entry - original_stop)
    if risk <= 0:
        result["status"] = "INVALIDATED"
        result["lifecycle_state"] = "INVALIDATED"
        result["early_exit_reason"] = "invalid risk geometry"
        return result

    path_summary = path_summary if isinstance(path_summary, dict) else {}
    if status == "PENDING":
        path_entry_touched = bool(path_summary.get("entry_touched"))
        if not entry_touched and not path_entry_touched and not _pending_triggered(order_type, side, current_price, entry):
            return result
        result["status"] = "RUNNING"
        result["lifecycle_state"] = "RUNNING"
        entry_hit_at = entry_hit_at or path_summary.get("entry_hit_at") or now_dt.isoformat()
        result["entry_hit_at"] = entry_hit_at

    if path_summary:
        path_hit_tps = [int(x) for x in path_summary.get("hit_tps") or [] if str(x).isdigit()]
        if path_hit_tps:
            hit_tps = sorted(set(hit_tps + path_hit_tps))
            result["hit_tps"] = hit_tps
        path_times = path_summary.get("tp_hit_times")
        if isinstance(path_times, dict):
            hit_times.update({str(k): v for k, v in path_times.items()})
            result["tp_hit_times"] = hit_times
        path_active_stop = _n(path_summary.get("active_stop"))
        if path_active_stop is not None:
            active_stop = path_active_stop
            result["active_stop"] = active_stop
            result["active_stop_reason"] = path_summary.get("active_stop_reason") or result.get("active_stop_reason")
        for metric in ("max_favorable_r", "max_adverse_r"):
            value = _n(path_summary.get(metric))
            if value is not None:
                result[metric] = value
        if _n(path_summary.get("mfe_points")) is not None:
            result["mfe_points"] = _n(path_summary.get("mfe_points"))
        if _n(path_summary.get("mae_points")) is not None:
            result["mae_points"] = _n(path_summary.get("mae_points"))
        closed_status = str(path_summary.get("closed_status") or "").upper()
        if closed_status:
            result["status"] = closed_status
            result["lifecycle_state"] = closed_status
            result["exit_price"] = _n(path_summary.get("exit_price"))
            result["r_multiple"] = _n(path_summary.get("r_multiple"))
            if closed_status == "SL":
                result["sl_hit_at"] = path_summary.get("closed_at") or now_dt.isoformat()
            return result

    long_side = side == "LONG"
    pnl_points = (current_price - entry) if long_side else (entry - current_price)
    pnl_r = pnl_points / risk
    result["unrealized_points"] = round(pnl_points, 4)
    result["unrealized_r"] = round(pnl_r, 4)
    if "max_favorable_r" not in result:
        result["max_favorable_r"] = max(pnl_r, 0.0)
    if "max_adverse_r" not in result:
        result["max_adverse_r"] = min(pnl_r, 0.0)
    result["mfe_points"] = round((result.get("max_favorable_r") or 0.0) * risk, 4)
    result["mae_points"] = round((result.get("max_adverse_r") or 0.0) * risk, 4)

    # Stop is evaluated before new TP hits on the same snapshot.
    if (long_side and current_price <= float(active_stop)) or ((not long_side) and current_price >= float(active_stop)):
        close_state = "BREAKEVEN" if hit_tps and abs(float(active_stop) - entry) <= 1e-8 else "SL"
        result["status"] = close_state
        result["lifecycle_state"] = close_state
        result["exit_price"] = active_stop
        result["r_multiple"] = round((active_stop - entry) / risk if long_side else (entry - active_stop) / risk, 4)
        if close_state == "SL":
            result["sl_hit_at"] = now_dt.isoformat()
        result["active_stop_reason"] = "STOP_HIT"
        return result

    for index, target in enumerate(targets[:4], start=1):
        hit = current_price >= target if long_side else current_price <= target
        if hit and index not in hit_tps:
            hit_tps.append(index)
            hit_times[str(index)] = now_dt.isoformat()
    hit_tps.sort()
    result["hit_tps"] = hit_tps
    result["tp_hit_times"] = hit_times

    final_target_index = len(targets[:4])
    if final_target_index and final_target_index in hit_tps:
        final_target = targets[final_target_index - 1]
        result["status"] = f"TP{final_target_index}"
        result["lifecycle_state"] = result["status"]
        result["exit_price"] = final_target
        result["r_multiple"] = round(_risk_reward(side, entry, original_stop, final_target) or 0.0, 4)
        return result

    if 1 in hit_tps and abs(float(active_stop) - entry) > 1e-8:
        active_stop = entry
        result["active_stop"] = entry
        result["active_stop_reason"] = "TP1_BREAKEVEN"
        result["status"] = "TP1_SECURED"
        result["lifecycle_state"] = "TP1_SECURED"

    early, early_reason = _structure_invalidation(raw_series, side, current_price)
    result["early_exit"] = early
    result["early_exit_reason"] = early_reason
    if early and 1 in hit_tps:
        result["status"] = "TRAILING"
        result["lifecycle_state"] = "TRAILING"
        result["active_stop_reason"] = "STRUCTURE_INVALIDATION_TRAIL_REVIEW"
    elif not early and result["status"] not in {"TP1_SECURED", "TRAILING"}:
        result["status"] = "RUNNING"
        result["lifecycle_state"] = "RUNNING"

    result["active_stop"] = active_stop
    return result


def apply_active_trade_state(
    execution_plan: dict[str, Any],
    active_trade_state: dict[str, Any] | None,
) -> dict[str, Any]:
    """Overlay a persisted active trade so every customer renderer sees one plan."""
    if not isinstance(active_trade_state, dict):
        return execution_plan
    status = str(active_trade_state.get("status") or "").upper()
    if status not in ACTIVE_TRADE_STATES:
        return execution_plan
    payload = dict(execution_plan or {})
    order = {
        "role": "PRIMARY",
        "active": True,
        "execution_mode": active_trade_state.get("execution_mode") or "OHLC_TRIGGER_PROXY",
        "broker_confirmed": bool(active_trade_state.get("broker_confirmed")),
        "status": status,
        "state": status,
        "side": active_trade_state.get("side"),
        "route": active_trade_state.get("route"),
        "order_type": active_trade_state.get("order_type"),
        "entry": active_trade_state.get("entry"),
        "stop": active_trade_state.get("active_stop"),
        "original_stop": active_trade_state.get("original_stop"),
        "active_stop": active_trade_state.get("active_stop"),
        "targets": list(active_trade_state.get("targets") or [])[:4],
        "rr": list(active_trade_state.get("rr") or [])[:4],
        "hit_tps": list(active_trade_state.get("hit_tps") or []),
        "current_price": active_trade_state.get("current_price"),
        "unrealized_points": active_trade_state.get("unrealized_points"),
        "unrealized_r": active_trade_state.get("unrealized_r"),
        "early_exit": active_trade_state.get("early_exit"),
        "early_exit_reason": active_trade_state.get("early_exit_reason"),
        "cancel_if": None,
        "execution_authority": "NONE",
    }
    payload["state"] = status
    payload["trade_permission"] = "ACTIVE_TRADE_MANAGEMENT"
    payload["execution_ready"] = False
    payload["active_trade_state"] = active_trade_state
    payload["pending_orders"] = [order]
    payload["primary_setup"] = order
    payload["publication_reason"] = "ACTIVE_TRADE_LOCKED"
    return payload


def _trend(state: dict[str, Any], tf: str) -> str:
    return str(((state.get("technical") or {}).get(tf) or {}).get("trend") or "").lower()


def _bos(state: dict[str, Any], tf: str) -> str:
    return str(((state.get("technical") or {}).get(tf) or {}).get("bos") or "").lower()


def _momentum(state: dict[str, Any], tf: str) -> float | None:
    return _n(((state.get("technical") or {}).get(tf) or {}).get("momentum_5"))


def _side_confirmation(state: dict[str, Any], side: str, current: float | None, trigger: float | None) -> dict[str, Any]:
    if current is None or trigger is None:
        return {"state": "DATA_INSUFFICIENT", "conditions": []}

    decision = state.get("decision") or {}
    structural_bias = str(
        decision.get("structural_bias")
        or (((state.get("decision_framework") or {}).get("steps") or {})
            .get("1_market_state") or {}).get("htf_structure")
        or "mixed"
    ).upper()
    price_levels = state.get("levels") or {}
    direction_gate = resolve_execution_bias(
        structural_bias=structural_bias,
        current_price=current,
        structural_support=price_levels.get("support_current"),
        structural_resistance=price_levels.get("resistance_current"),
    )
    htf = structural_bias.lower()
    route_bias = str(direction_gate.get("execution_bias") or "MIXED").upper()
    if side == "LONG":
        aligned = htf == "bullish" and _trend(state, "m15") == "bullish" and _trend(state, "m5") == "bullish"
        bos_ok = _bos(state, "m5") in {"bullish", "bull", "up", "bos_up", "break_up", "bullish_bos"}
        momentum = _momentum(state, "m5")
        location = current >= trigger
        conditions = [
            "htf_bullish" if htf == "bullish" else "htf_not_bullish",
            "price_above_trigger" if location else "waiting_break_above_trigger",
            "m15_bullish" if _trend(state, "m15") == "bullish" else "m15_not_bullish",
            "m5_bullish" if _trend(state, "m5") == "bullish" else "m5_not_bullish",
            "m5_bos_bullish" if bos_ok else "m5_bos_not_confirmed",
        ]
        if location and aligned and bos_ok:
            return {"state": "CONFIRMED", "conditions": conditions, "momentum": momentum}
        if location:
            return {"state": "TRIGGERED_WAIT_CONFIRMATION", "conditions": conditions, "momentum": momentum}
        return {"state": "ARMED", "conditions": conditions, "momentum": momentum}

    aligned = htf == "bearish" and _trend(state, "m15") == "bearish" and _trend(state, "m5") == "bearish"
    bos_ok = _bos(state, "m5") in {"bearish", "bear", "down", "bos_down", "break_down", "bearish_bos"}
    momentum = _momentum(state, "m5")
    location = current <= trigger
    conditions = [
        "htf_bearish" if htf == "bearish" else "htf_not_bearish",
        "price_below_trigger" if location else "waiting_break_below_trigger",
        "m15_bearish" if _trend(state, "m15") == "bearish" else "m15_not_bearish",
        "m5_bearish" if _trend(state, "m5") == "bearish" else "m5_not_confirmed",
        "m5_bos_bearish" if bos_ok else "m5_bos_not_confirmed",
    ]
    if location and aligned and bos_ok:
        return {"state": "CONFIRMED", "conditions": conditions, "momentum": momentum}
    if location:
        return {"state": "TRIGGERED_WAIT_CONFIRMATION", "conditions": conditions, "momentum": momentum}
    return {"state": "ARMED", "conditions": conditions, "momentum": momentum}


def _risk_reward(side: str, entry: float | None, stop: float | None, tp: float | None) -> float | None:
    if None in (entry, stop, tp):
        return None
    is_long = str(side).upper().startswith("LONG")
    risk = entry - stop if is_long else stop - entry
    reward = tp - entry if is_long else entry - tp
    if risk <= 0 or reward <= 0:
        return None
    return round(reward / risk, 2)


def validate_pending_orders(
    orders: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Reject (never silently clip) pending orders whose geometry is incoherent.

    - unknown side, or missing entry/stop            -> rejected
    - stop on the wrong side of entry (risk <= 0)    -> rejected
    - targets on the same side as the stop           -> dropped; none left -> rejected
    Surviving targets are ordered nearest-first (TP1 = closest) and R:R is
    recomputed with the engine's own formula so every number stays consistent.
    Nothing is invented: only existing source-derived levels are kept or removed."""
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    def reject(order: dict[str, Any], reason: str) -> None:
        rejected.append({
            "role": order.get("role"), "side": order.get("side"),
            "route": order.get("route"), "reason": reason,
        })

    for order in orders or []:
        if not isinstance(order, dict):
            continue
        side = str(order.get("side") or "").upper()
        if not (side.startswith("LONG") or side.startswith("SHORT")):
            reject(order, "UNKNOWN_SIDE")
            continue
        is_long = side.startswith("LONG")
        entry, stop = _n(order.get("entry")), _n(order.get("stop"))
        if entry is None or stop is None:
            reject(order, "MISSING_ENTRY_OR_STOP")
            continue
        if (entry - stop if is_long else stop - entry) <= 0:
            reject(order, "STOP_ON_WRONG_SIDE_OF_ENTRY")
            continue
        seen: set[float] = set()
        targets: list[float] = []
        for raw in order.get("targets") or []:
            t = _n(raw)
            if t is None or t in seen:
                continue
            if (t <= entry) if is_long else (t >= entry):
                continue
            seen.add(t)
            targets.append(t)
        if not targets:
            reject(order, "NO_TARGET_ON_REWARD_SIDE")
            continue
        targets.sort(key=lambda t: abs(t - entry))
        fixed = dict(order)
        fixed["targets"] = targets[:5]
        fixed["rr"] = [_risk_reward(side, entry, stop, t) for t in targets[:5]]
        valid.append(fixed)
    return valid, rejected


def _enforce_pending_publication_contract(
    orders: list[dict[str, Any]],
    *,
    wait_range: bool,
    primary_route: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Defense-in-depth: outside WAIT_RANGE exactly one pending order may escape."""
    if wait_range or len(orders) <= 1:
        return orders, []

    preferred = next(
        (order for order in orders if str(order.get("route") or "").upper() == str(primary_route or "").upper()),
        orders[0],
    )
    rejected: list[dict[str, Any]] = []
    kept = [preferred]
    for order in orders:
        if order is preferred:
            continue
        rejected.append({
            "role": order.get("role"),
            "side": order.get("side"),
            "route": order.get("route"),
            "reason": "MULTIPLE_DIRECTIONAL_PENDING_ORDERS",
        })
    return kept, rejected


def build_trade_execution_plan(state: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic conditional trade map.

    Four route objects are retained for backward compatibility, but the
    execution decision is reduced to:
      PRIMARY = route aligned with structural bias
      ALTERNATIVE = opposite-side contingency

    A trigger is a zone/event reference, not a literal fill price. An entry
    becomes executable only after the route-specific confirmation event and
    risk gate pass. This module never places orders.
    """
    market_map = state.get("market_map") or {}
    levels = state.get("levels") or {}
    current = _n((state.get("price") or {}).get("cfd"))
    technical = state.get("technical") or {}
    atr = _n(((technical.get("m5") or {}).get("atr14")))
    flow = state.get("order_flow") or {}
    book = flow.get("book") or {}
    spread = _n(book.get("spread"))

    action_zones = state.get("action_zones") or {}
    setups = action_zones.get("setups") or {}

    decision = state.get("decision") or {}
    structural_bias = str(
        decision.get("structural_bias")
        or (((state.get("decision_framework") or {}).get("steps") or {})
            .get("1_market_state") or {}).get("htf_structure")
        or "mixed"
    ).upper()
    direction_gate = resolve_execution_bias(
        structural_bias=structural_bias,
        current_price=current,
        structural_support=levels.get("support_current"),
        structural_resistance=levels.get("resistance_current"),
    )
    route_bias = str(direction_gate.get("execution_bias") or "MIXED").upper()
    htf = structural_bias.lower()

    def fallback_confirmation(side: str, trigger: float | None) -> dict[str, Any]:
        return _side_confirmation(state, side, current, trigger)

    def zone_confirmation(key: str, side: str, trigger: float | None) -> dict[str, Any]:
        setup = setups.get(key)
        if isinstance(setup, dict):
            result = confirm_setup(setup, state)
            result["zone_state"] = setup.get("state")
            result["event_required"] = setup.get("event_required")
            result["action"] = setup.get("action")
            result["invalidation"] = setup.get("invalidation")
        else:
            result = fallback_confirmation(side, trigger)

        # Liquidity-first execution gate:
        # LONG requires a sell-side sweep; SHORT requires a buy-side sweep.
        # The market can remain directionally bullish/bearish without allowing
        # an entry before the preferred liquidity event occurs.
        liquidity = state.get("liquidity") or {}
        preferred_event = str(liquidity.get("preferred_event") or "").upper()
        expected_event = (
            "SELL_SIDE_SWEEP" if str(side).upper().startswith("LONG")
            else "BUY_SIDE_SWEEP" if str(side).upper().startswith("SHORT")
            else ""
        )
        gate = str(liquidity.get("gate") or "").upper()
        liquidity_present = bool(preferred_event or gate)
        if expected_event and liquidity_present and gate != "SWEEP_DETECTED":
            # When liquidity evidence is explicitly present, it is an execution
            # gate. Missing/unknown preferred_event therefore fails closed.
            # With no liquidity object at all, absence of an optional evidence
            # source does not itself create a failed execution gate.
            result["state"] = "WAIT_LIQUIDITY_SWEEP"
            result["confirmed"] = False
            result.setdefault("conditions", []).append(
                "waiting_for_" + expected_event.lower()
            )
            result["event_required"] = expected_event + " before execution"
        elif expected_event and gate == "SWEEP_DETECTED":
            result.setdefault("conditions", []).append(
                "liquidity_" + expected_event.lower() + "_detected"
            )
        return result

    def target_list(prefix: str, legacy_prefix: str | None = None) -> list[float | None]:
        # Merge every source-derived representation. Legacy scalar TP fields and
        # canonical target arrays can coexist during migrations; taking only the
        # first source silently hides valid structural targets such as TP2/TP3.
        values: list[float | None] = []
        seen: set[float] = set()

        def add(value: Any) -> None:
            number = _n(value)
            if number is None or number in seen:
                return
            seen.add(number)
            values.append(number)

        for index in range(1, 6):
            add(market_map.get(f"{prefix}_tp{index}"))

        candidates = (
            market_map.get(f"{prefix}_trade_targets"),
            market_map.get(f"{prefix}_targets"),
            market_map.get(legacy_prefix) if legacy_prefix else None,
        )
        for candidate in candidates:
            if isinstance(candidate, list):
                for value in candidate[:5]:
                    add(value)
        return values

    def _pending_order_type(route: str, side: str) -> str:
        route = str(route or "").upper()
        side = str(side or "").upper()
        if route in {"BUY_BREAKOUT", "LONG_RECLAIM", "BUY_STOP"}:
            return "BUY_STOP"
        if route in {"BUY_SUPPORT", "LONG_SUPPORT", "BUY_LIMIT"}:
            return "BUY_LIMIT"
        if route in {"SELL_REJECTION", "SHORT_REJECTION", "SELL_LIMIT"}:
            return "SELL_LIMIT"
        if route in {"SELL_BREAKDOWN", "SHORT_BREAKDOWN", "SELL_STOP"}:
            return "SELL_STOP"
        return "BUY_STOP" if side.startswith("LONG") else "SELL_STOP"

    def side_payload(
        key: str,
        title: str,
        strategy: str,
        side: str,
        trigger: float | None,
        stop: float | None,
        targets: list[float | None],
        conf: dict[str, Any],
        action: str,
        cancel_if: str,
    ) -> dict[str, Any]:
        # Canonicalize route targets before risk checks and rendering.
        # A stale/legacy payload may contain the trigger itself as TP1, targets
        # on the wrong side, duplicates, or unsorted nodes. Never invent a
        # replacement price: retain only valid source-derived nodes.
        is_long = str(side).upper().startswith("LONG")
        valid_targets = []
        for value in targets or []:
            target = _n(value)
            if target is None or trigger is None:
                continue
            if is_long and target <= trigger:
                continue
            if not is_long and target >= trigger:
                continue
            if target not in valid_targets:
                valid_targets.append(target)
        targets = sorted(valid_targets, reverse=not is_long)

        # Use the same structural midpoint stop for directional breakout routes
        # whether they were built from a live route or a boundary fallback.
        if str(key).upper() in {"BUY_BREAKOUT", "LONG_RECLAIM", "SELL_BREAKDOWN", "SHORT_BREAKDOWN"}:
            range_low = _n(levels.get("support_current"))
            range_high = _n(levels.get("resistance_current"))
            if (
                trigger is not None
                and str(conf.get("state") or "").upper() != "CONFIRMED"
                and range_low is not None
                and range_high is not None
                and range_high > range_low
            ):
                box_width = range_high - range_low
                midpoint = (range_low + range_high) / 2.0
                noise_floor = min(box_width * 0.50, max(box_width * 0.35, (atr or 0.0) * 0.50))
                effective_stop = trigger - noise_floor if is_long else trigger + noise_floor
                stop = (
                    max(range_low, min(midpoint, effective_stop))
                    if is_long
                    else min(range_high, max(midpoint, effective_stop))
                )
                stop = round(stop, 5)

        rr = [_risk_reward(side, trigger, stop, x) for x in targets]
        skipped_targets: list[float] = []
        intervening_levels: list[dict[str, Any]] = []

        # Breakout TP1 must clear at least 1R. A nearby strike is still useful
        # evidence, but it should not become the first execution target when it
        # cannot pay for the structural risk of the breakout.
        if str(key).upper() in {"BUY_BREAKOUT", "LONG_RECLAIM", "SELL_BREAKDOWN", "SHORT_BREAKDOWN"}:
            qualified = [
                target for target, reward_risk in zip(targets, rr)
                if reward_risk is not None and reward_risk >= 1.0
            ]
            skipped_targets = [target for target in targets if target not in qualified]
            if qualified:
                targets = qualified
                rr = [_risk_reward(side, trigger, stop, x) for x in targets]
            else:
                # No source-derived target clears 1R. Keep the evidence as a
                # Risk Gate warning rather than silently deleting the scenario.
                targets = sorted(valid_targets, reverse=not is_long)
                rr = [_risk_reward(side, trigger, stop, x) for x in targets]

            gamma = state.get("gamma") or {}
            barrier_candidates = [
                ("Call Wall", _n(gamma.get("call_wall"))),
                ("Put Wall", _n(gamma.get("put_wall"))),
                ("Gamma Wall", _n(levels.get("gamma_wall_up_next") if is_long else levels.get("gamma_wall_down_next"))),
                ("+Gamma", _n(gamma.get("positive_zone"))),
                ("-Gamma", _n(gamma.get("negative_zone"))),
            ]
            first_target = targets[0] if targets else None
            for skipped in skipped_targets:
                if first_target is None:
                    continue
                between = trigger < skipped < first_target if is_long else first_target < skipped < trigger
                if not between:
                    continue
                matched_role = None
                for role, price in barrier_candidates:
                    if price is not None and abs(price - skipped) <= 0.10:
                        matched_role = role
                        break
                if matched_role:
                    intervening_levels.append({
                        "price": skipped,
                        "role": matched_role,
                        "note": "ระดับระหว่างทางที่อาจทำให้ราคาชะลอ; TP1 ยังอยู่ที่เป้าหมาย >= 1R",
                    })

        risk_per_unit = abs(trigger - stop) if trigger is not None and stop is not None else None
        rr1_ok = bool(rr) and rr[0] is not None and rr[0] >= 1.0
        effective_state = str(conf.get("state") or "WAIT")
        risk = evaluate_setup_risk(
            side, trigger, stop, targets,
            atr=atr, spread=spread, slippage=None,
        )

        risk_blocked = risk.get("status") != "PASS"
        if effective_state == "CONFIRMED" and risk_blocked:
            effective_state = "NO_TRADE"
        elif effective_state == "CONFIRMED":
            countertrend = (
                (htf == "bearish" and str(side).upper().startswith("LONG"))
                or (htf == "bullish" and str(side).upper().startswith("SHORT"))
            )
            if countertrend:
                effective_state = "COUNTERTREND_CONFIRMED"

        order_type = _pending_order_type(key, side)
        # A pending plan is allowed to exist before confirmation/risk PASS.
        # The order is only a plan for manual/downstream placement; execution
        # authority remains NONE. Risk status is carried as a warning, not used
        # to erase the source-derived Entry/SL/TP.
        pending_plan_ready = bool(
            trigger is not None
            and stop is not None
            and targets
        )
        pending_order_ready = pending_plan_ready
        return {
            "side": side,
            "route": key,
            "entry_mode": "PENDING_ORDER",
            "entry_reference_role": "TRIGGER_ZONE_NOT_FILL",
            "order_type": order_type,
            "pending_order_ready": pending_order_ready,
            "execution_ready": bool(
                effective_state in {"CONFIRMED", "COUNTERTREND_CONFIRMED"}
                and risk.get("status") == "PASS"
            ),
            "title": title,
            "strategy": strategy,
            "state": effective_state,
            "trigger": trigger,
            "entry_reference": trigger,
            "stop": stop,
            "targets": targets,
            "rr": rr,
            "risk_per_unit": risk_per_unit,
            "minimum_rr1": 1.0,
            "rr1_eligible": rr1_ok,
            "skipped_targets": skipped_targets,
            "intervening_levels": intervening_levels,
            "risk": risk,
            "risk_blocked": risk_blocked,
            "pending_plan_ready": pending_plan_ready,
            "risk_plan_status": "PASS" if not risk_blocked else "WARNING",
            "risk_plan_warning": None if not risk_blocked else str(risk.get("reason") or risk.get("message") or risk.get("status") or "Risk Gate ยังไม่ผ่าน; แผนนี้เป็น pending scenario เท่านั้น"),
            "action": action,
            "confirmation": conf.get("conditions") or conf.get("checks") or [],
            "event_required": conf.get("event_required"),
            "zone_state": conf.get("zone_state"),
            "cancel_if": cancel_if,
            "position_sizing": "risk_budget / abs(entry_reference - stop); downstream execution engine applies contract value, tick size and max-risk limits",
            "execution_authority": "NONE",
        }

    # Execution uses only the nearby levels prepared by the deterministic market map.
    long_reclaim_trigger = _n(market_map.get("long_reclaim_trigger"))
    long_support_trigger = _n(market_map.get("long_support_trigger"))
    short_rejection_trigger = _n(market_map.get("short_rejection_trigger"))
    short_breakdown_trigger = _n(market_map.get("short_breakdown_trigger"))

    long_reclaim_stop = _n(market_map.get("long_reclaim_stop")) if long_reclaim_trigger is not None else None
    long_support_stop = _n(market_map.get("long_support_invalidation")) if long_support_trigger is not None else None
    short_rejection_stop = _n(market_map.get("short_rejection_stop")) if short_rejection_trigger is not None else None
    short_breakdown_stop = _n(market_map.get("short_breakdown_stop")) if short_breakdown_trigger is not None else None

    long_reclaim_conf = zone_confirmation("breakout_retest_long", "LONG", long_reclaim_trigger)
    long_support_conf = zone_confirmation("reversal_long", "LONG", long_support_trigger)
    short_rejection_conf = zone_confirmation("reversal_short", "SHORT", short_rejection_trigger)
    short_breakdown_conf = zone_confirmation("breakout_retest_short", "SHORT", short_breakdown_trigger)

    # Support reaction is only allowed after the market actually reaches the
    # lower zone. A higher price being technically bullish is not a buy-at-
    # support confirmation.
    if (
        long_support_conf.get("state") == "CONFIRMED"
        and current is not None
        and long_support_trigger is not None
        and current > long_support_trigger
    ):
        long_support_conf["state"] = "ARMED"
        long_support_conf.setdefault("conditions", []).append("waiting_support_reaction")

    target_map = {
        # Read the route-specific canonical target arrays first. The previous
        # implementation read only legacy scalar fields for three routes, so
        # valid targets prepared by market_state were silently discarded.
        "long_reclaim": target_list("long_reclaim", "long_trade_targets"),
        "long_support": target_list("long_support"),
        "short_rejection": target_list("short_rejection"),
        "short_breakdown": target_list("short_breakdown"),
    }

    long_reclaim = side_payload(
        "BUY_BREAKOUT",
        "BUY — เบรกต้าน",
        "BREAKOUT_RETEST",
        "LONG",
        long_reclaim_trigger,
        long_reclaim_stop,
        target_map["long_reclaim"],
        long_reclaim_conf,
        "เบรกและยืนเหนือโซน → รีเทสต์ไม่หลุด → BUY",
        "ยืนกลับใต้ breakout zone ก่อน confirmation",
    )
    long_support = side_payload(
        "BUY_SUPPORT",
        "BUY — รับด้านล่าง",
        "REVERSAL",
        "LONG_SUPPORT",
        long_support_trigger,
        long_support_stop,
        target_map["long_support"],
        long_support_conf,
        "แตะโซนรับ → มีแรงตอบสนองราคา → M5 BOS ขึ้น → BUY",
        "รับไม่อยู่ / ยอมรับราคาต่ำกว่า support",
    )
    short_rejection = side_payload(
        "SELL_REJECTION",
        "SELL — ต้านไม่ผ่าน",
        "REVERSAL / FAILED_RETEST",
        "SHORT",
        short_rejection_trigger,
        short_rejection_stop,
        target_map["short_rejection"],
        short_rejection_conf,
        "เด้งกลับต้าน → rejection → M5 BOS ลง → SELL",
        "ยืนเหนือ resistance และรับราคาได้",
    )
    short_breakdown = side_payload(
        "SELL_BREAKDOWN",
        "SELL — หลุดแนวรับ",
        "BREAKOUT_RETEST",
        "SHORT",
        short_breakdown_trigger,
        short_breakdown_stop,
        target_map["short_breakdown"],
        short_breakdown_conf,
        "หลุดแนวรับ → รีเทสต์ไม่ผ่าน → M5 BOS ลง → SELL",
        "กลับขึ้นเหนือ breakdown zone",
    )

    # Compatibility aliases: existing Telegram/dashboard consumers can still
    # use long / long_support / short, while the four explicit routes are
    # canonical for the new UI.
    primary_short = short_rejection if htf == "bearish" else short_breakdown
    primary_long = long_reclaim if htf == "bullish" else long_support

    routes = [long_reclaim, long_support, short_rejection, short_breakdown]
    states = [str(x.get("state") or "WAIT").upper() for x in routes]

    # Squeeze is a conditional execution overlay. It never creates a market
    # order by itself; it supplies a retest zone when the gamma/price gate is met.
    squeeze = state.get("squeeze_playbook") or {}
    squeeze_setup = None
    squeeze_status = str(squeeze.get("status") or "").upper()
    squeeze_direction = str(squeeze.get("direction") or "").upper()
    squeeze_zone = squeeze.get("retest_zone") or {}
    squeeze_trigger = _n(squeeze_zone.get("mid"))
    squeeze_stop = _n(squeeze.get("invalidation"))
    if (
        squeeze_status in {"TRIGGERED", "DEVELOPING"}
        and squeeze_direction in {"UP", "DOWN"}
        and squeeze_trigger is not None
    ):
        source_route = long_reclaim if squeeze_direction == "UP" else short_breakdown
        squeeze_targets = list(source_route.get("targets") or [])
        if squeeze_stop is not None and squeeze_targets:
            squeeze_side = "LONG" if squeeze_direction == "UP" else "SHORT"
            zone_type = str(squeeze_zone.get("type") or "RETEST")
            squeeze_setup = dict(source_route)
            squeeze_setup.update({
                "side": squeeze_side,
                "route": "SQUEEZE_RETEST",
                "strategy": "GAMMA_SQUEEZE_RETEST",
                "entry_mode": "PENDING_RETEST",
                "entry_reference_role": "RETEST_ZONE_NOT_FILL",
                "order_type": "BUY_LIMIT" if squeeze_direction == "UP" else "SELL_LIMIT",
                "pending_order_ready": bool(squeeze_stop is not None and squeeze_targets and source_route.get("risk", {}).get("status") == "PASS"),
                "trigger": squeeze_trigger,
                "entry_reference": squeeze_trigger,
                "stop": squeeze_stop,
                "targets": squeeze_targets,
                "state": "ARMED",
                "execution_ready": False,
                "action": (
                    f"Squeeze → รอ retest {zone_type} → M5 continuation → "
                    + ("BUY" if squeeze_direction == "UP" else "SELL")
                ),
                "event_required": "M5 acceptance/continuation after retest",
                "squeeze_status": squeeze_status,
                "squeeze_action": squeeze.get("action"),
            })
            squeeze_setup["cancel_if"] = "Squeeze invalidation / price re-enters old range"

    if squeeze_setup is not None:
        routes.append(squeeze_setup)
        states.append("ARMED")

    aligned_confirmed = []
    if htf == "bullish":
        aligned_confirmed = [
            route for route in (long_reclaim, long_support)
            if str(route.get("state") or "").upper() == "CONFIRMED"
        ]
    elif htf == "bearish":
        aligned_confirmed = [
            route for route in (short_rejection, short_breakdown)
            if str(route.get("state") or "").upper() == "CONFIRMED"
        ]

    if aligned_confirmed:
        overall = "CONFIRMED"
    elif any(str(x.get("state") or "").upper() == "COUNTERTREND_CONFIRMED" for x in routes):
        # A counter-trend route can be confirmed locally, but it must not
        # promote the global decision state against the H4/H1 context.
        overall = "COUNTERTREND_ROUTE_CONFIRMED"
    elif any(x in states for x in {"TRIGGERED_WAIT_CONFIRMATION", "TRIGGERED", "TRIGGERED_WAIT_RISK_REWARD"}):
        overall = "TRIGGERED"
    elif any(x in states for x in {"IN_ZONE", "APPROACHING", "ARMED"}):
        overall = "ARMED"
    elif all(x in {"NO_TRADE", "WAIT", "DATA_INSUFFICIENT", "INVALIDATED"} for x in states):
        risk_ready = any(bool(route.get("trigger") is not None and route.get("stop") is not None) for route in routes)
        overall = "NO_TRADE" if risk_ready else "DATA_INSUFFICIENT"
    else:
        overall = "WAIT"

    if overall == "CONFIRMED":
        priority = [x for x in routes if x.get("state") == "CONFIRMED"]
    elif htf == "bearish":
        priority = [short_rejection, short_breakdown, long_support, long_reclaim]
    elif htf == "bullish":
        priority = [long_reclaim, long_support, short_rejection, short_breakdown]
    else:
        priority = [long_reclaim, long_support, short_rejection, short_breakdown]

    # In mixed/transition structure, location wins over headline bias.
    # Do not publish a SELL/BUY primary while price is sitting in the middle of
    # the range with no boundary event. A pending route is only selected when
    # price is actually working a decision boundary.
    def _range_wait_setup() -> dict[str, Any]:
        return {
            "side": "WAIT",
            "route": "WAIT_RANGE",
            "strategy": "RANGE_OBSERVATION",
            "entry_mode": "WAIT_FOR_BOUNDARY",
            "entry_reference_role": "NO_FILL",
            "execution_ready": False,
            "title": "WAIT — ราคาอยู่กลางทาง",
            "state": "WAIT",
            "trigger": None,
            "entry_reference": None,
            "stop": None,
            "targets": [],
            "rr": [],
            "risk_per_unit": None,
            "minimum_rr1": 1.0,
            "rr1_eligible": False,
            "risk": {"status": "WAIT"},
            "risk_blocked": True,
            "action": "รอให้ราคาทดสอบระดับตัดสินก่อน ไม่เลือกฝั่งจาก bias อย่างเดียว",
            "confirmation": [],
            "event_required": "PRICE_AT_DECISION_BOUNDARY",
            "zone_state": "OUTSIDE_DECISION_ZONE",
            "cancel_if": "ราคาอยู่กลางกรอบต่อ",
            "position_sizing": "NONE",
            "execution_authority": "NONE",
        }

    # Select the primary route from structural bias. Keep an alternative route
    # explicit, but never pretend it is simultaneously executable.
    def _pick_active(candidates: list[dict[str, Any]]) -> dict[str, Any]:
        # Prefer a route that has actually reached its event/zone. This prevents
        # a dormant rejection route from hiding an already-triggered breakdown.
        active_states = {
            "CONFIRMED",
            "TRIGGERED_WAIT_CONFIRMATION",
            "TRIGGERED",
            "IN_ZONE",
            "APPROACHING",
            "ARMED",
        }
        return next((x for x in candidates if str(x.get("state") or "WAIT").upper() in active_states), candidates[0])

    if squeeze_setup is not None and squeeze_status == "TRIGGERED":
        if squeeze_direction == "UP" and route_bias != "BEARISH_TACTICAL_BREACH":
            primary = squeeze_setup
            alternative = _pick_active([short_rejection, short_breakdown, long_reclaim, long_support])
        elif squeeze_direction == "DOWN" and route_bias != "BULLISH_TACTICAL_BREACH":
            primary = squeeze_setup
            alternative = _pick_active([long_reclaim, long_support, short_rejection, short_breakdown])
        else:
            primary = None
            alternative = None
    elif route_bias == "BEARISH_TACTICAL_BREACH":
        primary = _pick_active([short_breakdown, short_rejection])
        alternative = _pick_active([long_reclaim, long_support])
    elif route_bias == "BULLISH_TACTICAL_BREACH":
        primary = _pick_active([long_reclaim, long_support])
        alternative = _pick_active([short_rejection, short_breakdown])
    elif htf == "bearish":
        primary = _pick_active([short_rejection, short_breakdown])
        alternative = _pick_active([long_reclaim, long_support])
    elif htf == "bullish":
        primary = _pick_active([long_reclaim, long_support])
        alternative = _pick_active([short_rejection, short_breakdown])
    else:
        # Mixed/transition: choose by live location first, short-term price
        # behavior second. Otherwise stay WAIT instead of manufacturing a side.
        distance_limit = max(1.0, (atr or 0.0) * 0.35)
        near_resistance = current is not None and levels.get("resistance_current") is not None and abs(current - float(levels["resistance_current"])) <= distance_limit
        near_support = current is not None and levels.get("support_current") is not None and abs(current - float(levels["support_current"])) <= distance_limit
        m15_bear = _trend(state, "m15") == "bearish"
        m5_bear = _trend(state, "m5") == "bearish"
        m15_bull = _trend(state, "m15") == "bullish"
        m5_bull = _trend(state, "m5") == "bullish"

        if near_resistance:
            primary = _pick_active([short_rejection, long_reclaim])
            if m15_bull and m5_bull:
                primary = _pick_active([long_reclaim, short_rejection])
        elif near_support:
            primary = _pick_active([short_breakdown, long_support])
            if m15_bull and m5_bull:
                primary = _pick_active([long_support, short_breakdown])
        else:
            primary = _range_wait_setup()
        alternative = (
            long_reclaim if str(primary.get("route")) in {"SELL_REJECTION", "SELL_BREAKDOWN"}
            else short_rejection if str(primary.get("route")) in {"BUY_BREAKOUT", "BUY_SUPPORT"}
            else _range_wait_setup()
        )

    if primary is None:
        primary = _pick_active([short_rejection, short_breakdown, long_reclaim, long_support])
        alternative = _pick_active([long_reclaim, long_support, short_rejection, short_breakdown])

    if str(primary.get("route") or "").upper() == "WAIT_RANGE":
        overall = "WAIT"

    def _named_levels(obj: Any, names: set[str]) -> list[float]:
        found: list[float] = []
        def walk(value: Any, key: str = "") -> None:
            if isinstance(value, dict):
                for k, v in value.items():
                    key_name = str(k).lower()
                    if key_name in names:
                        number = _n(v)
                        if number is not None:
                            found.append(number)
                    walk(v, key_name)
            elif isinstance(value, list):
                for item in value:
                    walk(item, key)
        walk(obj)
        return found

    def _build_pullback_limit() -> dict[str, Any] | None:
        """Create a source-derived pullback limit when price is near support/resistance."""
        if current is None or htf not in {"bullish", "bearish"}:
            return None
        source = {
            "levels": levels,
            "market_map": market_map,
            "microstructure": state.get("microstructure") or {},
            "psychology": state.get("psychology") or {},
            "multi_domain": state.get("multi_domain") or {},
        }
        if htf == "bullish":
            candidates = [
                _n(levels.get("support_current")),
                _n(levels.get("gamma_wall_down_next")),
                *_named_levels(source, {"put_wall", "combined_wall", "fvg_bull", "cisd_bull", "crt_low"}),
            ]
            supports = sorted({x for x in candidates if x is not None and x < current}, reverse=True)
            support = next((x for x in supports if 3.5 <= current - x <= 15.0), None)
            if support is None:
                return None
            entry = support + min(1.0, max(0.5, (current - support) * 0.15))
            if current - entry < 3.5:
                entry = current - 3.5
            if entry <= support:
                return None
            stop = support - min(9.0, max(6.0, 7.0))
            targets = [
                _n(levels.get("resistance_current")),
                _n(levels.get("resistance_far")),
                _n(levels.get("gamma_wall_up_next")),
                *[_n(x) for x in (levels.get("gamma_wall_up_chain") or levels.get("structure_up_chain") or [])],
                *_named_levels(source, {"call_wall", "crt_high", "fvg_bear", "cisd_bear"}),
            ]
            targets = sorted({x for x in targets if x is not None and x > entry})
            side = "LONG"
            order_type = "BUY_LIMIT"
            route = "BUY_SUPPORT_LIMIT"
            action = "ย่อเข้าโซนรับ → BUY LIMIT; รอราคากลับมายืนเหนือโซน"
        else:
            candidates = [
                _n(levels.get("resistance_current")),
                _n(levels.get("gamma_wall_up_next")),
                *_named_levels(source, {"call_wall", "combined_wall", "fvg_bear", "cisd_bear", "crt_high"}),
            ]
            resistances = sorted({x for x in candidates if x is not None and x > current})
            resistance = next((x for x in resistances if 3.5 <= x - current <= 15.0), None)
            if resistance is None:
                return None
            entry = resistance - min(1.0, max(0.5, (resistance - current) * 0.15))
            if entry - current < 3.5:
                entry = current + 3.5
            if entry >= resistance:
                return None
            stop = resistance + min(9.0, max(6.0, 7.0))
            targets = [
                _n(levels.get("support_current")),
                _n(levels.get("support_deep")),
                _n(levels.get("gamma_wall_down_next")),
                *[_n(x) for x in (levels.get("gamma_wall_down_chain") or levels.get("structure_down_chain") or [])],
                *_named_levels(source, {"put_wall", "crt_low", "fvg_bull", "cisd_bull"}),
            ]
            targets = sorted({x for x in targets if x is not None and x < entry}, reverse=True)
            side = "SHORT"
            order_type = "SELL_LIMIT"
            route = "SELL_RESISTANCE_LIMIT"
            action = "เด้งเข้าโซนต้าน → SELL LIMIT; รอราคาปฏิเสธโซน"

        if not targets:
            return None
        targets = targets[:5]
        risk = evaluate_setup_risk(side, entry, stop, targets, atr=atr, spread=spread, slippage=None)
        rr = [_risk_reward(side, entry, stop, target) for target in targets]
        if not rr or rr[0] is None or rr[0] < 1.0:
            return None
        return {
            "role": "PRIMARY",
            "side": side,
            "route": route,
            "strategy": "PULLBACK_LIMIT",
            "entry_mode": "PENDING_ORDER",
            "entry_reference_role": "STRUCTURAL_PULLBACK_ZONE",
            "order_type": order_type,
            "trigger": round(entry, 5),
            "entry_reference": round(entry, 5),
            "stop": round(stop, 5),
            "targets": targets,
            "rr": rr,
            "risk": risk,
            "risk_plan_status": "PASS" if risk.get("status") == "PASS" else "WARNING",
            "risk_plan_warning": None if risk.get("status") == "PASS" else str(risk.get("reason") or risk.get("message") or "Risk Gate warning"),
            "risk_status": "PASS" if risk.get("status") == "PASS" else "WARNING",
            "risk_blocked": risk.get("status") != "PASS",
            "pending_order_ready": True,
            "pending_plan_ready": True,
            "execution_ready": False,
            "state": "ARMED",
            "action": action,
            "confirmation": ["price returns to the structural zone", "M15/M5 reaction confirms the zone is holding"],
            "event_required": "PRICE_RETESTS_STRUCTURAL_ZONE",
            "zone_state": "PULLBACK_PENDING",
            "cancel_if": "structural support/resistance is invalidated before fill",
            "execution_authority": "NONE",
        }

    pending_orders = []

    def _prepare_boundary_pending(
        route: dict[str, Any],
        *,
        side: str,
        trigger: float | None,
        stop: float | None,
        targets: list[float | None],
        action: str,
        cancel_if: str,
    ) -> dict[str, Any] | None:
        """Prepare a source-derived boundary order even before the next scrape.

        This is a planning layer only. It never submits a broker order and it
        does not manufacture prices: trigger/stop/targets must come from the
        deterministic market map.
        """
        if trigger is None or stop is None:
            return None
        valid_targets = []
        is_long = side == "LONG"
        for value in targets:
            value = _n(value)
            if value is None:
                continue
            if (is_long and value <= trigger) or ((not is_long) and value >= trigger):
                continue
            if value not in valid_targets:
                valid_targets.append(value)
        if not valid_targets:
            return None

        # Breakout invalidation is tied to the active range midpoint rather
        # than the opposite range edge. This keeps the stop tied to the
        # structure that actually fails after a breakout. ATR is used only as
        # a noise floor and is capped at half the box.
        effective_stop = stop
        range_low = _n(levels.get("support_current"))
        range_high = _n(levels.get("resistance_current"))
        if (
            range_low is not None
            and range_high is not None
            and range_high > range_low
            and str(route.get("route") or "").upper() in {"BUY_BREAKOUT", "SELL_BREAKDOWN"}
        ):
            box_width = range_high - range_low
            midpoint = (range_low + range_high) / 2.0
            noise_floor = min(box_width * 0.50, max(box_width * 0.35, (atr or 0.0) * 0.50))
            effective_stop = trigger - noise_floor if is_long else trigger + noise_floor
            if is_long:
                effective_stop = max(range_low, min(midpoint, effective_stop))
            else:
                effective_stop = min(range_high, max(midpoint, effective_stop))
        stop = round(effective_stop, 5) if effective_stop is not None else stop

        risk = evaluate_setup_risk(
            side, trigger, stop, valid_targets,
            atr=atr, spread=spread, slippage=None,
        )
        order_type = "BUY_STOP" if is_long else "SELL_STOP"
        rr = [_risk_reward(side, trigger, stop, target) for target in valid_targets]
        route.update({
            "side": side,
            "route": "BUY_BREAKOUT" if is_long else "SELL_BREAKDOWN",
            "entry_mode": "PENDING_ORDER",
            "entry_reference_role": "BOUNDARY_TRIGGER",
            "order_type": order_type,
            "pending_order_ready": True,
            "execution_ready": False,
            "title": "BUY — เบรกกรอบ" if is_long else "SELL — หลุดกรอบ",
            "strategy": "BOUNDARY_BREAKOUT",
            "state": "ARMED",
            "trigger": trigger,
            "entry_reference": trigger,
            "stop": stop,
            "targets": valid_targets[:5],
            "rr": rr[:5],
            "risk": risk,
            "risk_blocked": risk.get("status") != "PASS",
            "pending_plan_ready": True,
            "risk_plan_status": "PASS" if risk.get("status") == "PASS" else "WARNING",
            "risk_plan_warning": None if risk.get("status") == "PASS" else str(
                risk.get("reason") or risk.get("message") or "Risk Gate warning"
            ),
            "action": action,
            "confirmation": [
                "pending order activates only when price reaches the boundary",
                "M5 confirmation is used as context, not as a prerequisite for the pending trigger",
            ],
            "event_required": "PRICE_REACHES_BOUNDARY",
            "zone_state": "BOUNDARY_PENDING",
            "cancel_if": cancel_if,
            "execution_authority": "NONE",
        })
        return route

    if str(primary.get("route") or "").upper() == "WAIT_RANGE":
        resistance = _n(levels.get("resistance_current"))
        support = _n(levels.get("support_current"))
        up_nodes = []
        down_nodes = []
        for key in ("resistance_far", "gamma_wall_up_next"):
            value = _n(levels.get(key))
            if value is not None:
                up_nodes.append(value)
        for key in ("support_deep", "gamma_wall_down_next"):
            value = _n(levels.get(key))
            if value is not None:
                down_nodes.append(value)
        for value in (levels.get("gamma_wall_up_chain") or levels.get("structure_up_chain") or []):
            value = _n(value)
            if value is not None:
                up_nodes.append(value)
        for value in (levels.get("gamma_wall_down_chain") or levels.get("structure_down_chain") or []):
            value = _n(value)
            if value is not None:
                down_nodes.append(value)

        # If the market is between two source-derived boundaries, those
        # boundaries themselves provide the trigger/invalidation geometry.
        # Targets are the next source-derived structural nodes beyond them.
        if resistance is not None and support is not None:
            buy_targets = [x for x in sorted(set(up_nodes)) if x > resistance]
            sell_targets = [x for x in sorted(set(down_nodes), reverse=True) if x < support]

            # A locked OI SD ladder is source-derived too and can complete the
            # target map when gamma chains are sparse.
            sd_levels = state.get("oi_sd") or state.get("sd") or {}
            sd_map = sd_levels.get("levels") if isinstance(sd_levels, dict) else {}
            if isinstance(sd_map, dict):
                for key in ("+1SD", "+2SD", "+3SD"):
                    value = _n(sd_map.get(key))
                    if value is not None and value > resistance:
                        buy_targets.append(value)
                for key in ("-1SD", "-2SD", "-3SD"):
                    value = _n(sd_map.get(key))
                    if value is not None and value < support:
                        sell_targets.append(value)

            buy_targets = sorted(set(buy_targets))
            sell_targets = sorted(set(sell_targets), reverse=True)
            if buy_targets:
                _prepare_boundary_pending(
                    long_reclaim,
                    side="LONG",
                    trigger=resistance,
                    stop=support,
                    targets=buy_targets,
                    action="ราคาทะลุขอบบน → BUY STOP; ใช้ M5 เป็นตัวกรองคุณภาพหลัง trigger",
                    cancel_if="กรอบถูกยกเลิกหรือราคากลับลงใต้ขอบล่างก่อน trigger",
                )
            if sell_targets:
                _prepare_boundary_pending(
                    short_breakdown,
                    side="SHORT",
                    trigger=support,
                    stop=resistance,
                    targets=sell_targets,
                    action="ราคาหลุดขอบล่าง → SELL STOP; ใช้ M5 เป็นตัวกรองคุณภาพหลัง trigger",
                    cancel_if="กรอบถูกยกเลิกหรือราคากลับเหนือขอบบนก่อน trigger",
                )

    # If price is already working a boundary, prepare that boundary order
    # immediately. Do not wait for the next scrape merely to populate Entry/SL/TP.
    if (str(primary.get("route") or "").upper() != "WAIT_RANGE"
            and not bool(primary.get("pending_order_ready"))):
        primary_route = str(primary.get("route") or "").upper()
        boundary_trigger = None
        boundary_stop = None
        boundary_targets = []
        boundary_side = None
        if primary_route in {"SELL_BREAKDOWN", "SHORT_BREAKDOWN"}:
            boundary_trigger = _n(levels.get("support_current"))
            boundary_stop = _n(market_map.get("short_breakdown_stop"))
            if boundary_stop is None or boundary_stop <= _n(levels.get("support_current") or 0):
                boundary_stop = _n(levels.get("resistance_current"))
            boundary_targets = [
                _n(x) for x in (
                    levels.get("support_deep"),
                    levels.get("gamma_wall_down_next"),
                    *(levels.get("gamma_wall_down_chain") or levels.get("structure_down_chain") or []),
                ) if _n(x) is not None
            ]
            boundary_side = "SHORT"
        elif primary_route in {"BUY_BREAKOUT", "LONG_RECLAIM"}:
            boundary_trigger = _n(levels.get("resistance_current"))
            boundary_stop = _n(market_map.get("long_reclaim_stop"))
            if boundary_stop is None or boundary_stop >= _n(levels.get("resistance_current") or 0):
                boundary_stop = _n(levels.get("support_current"))
            boundary_targets = [
                _n(x) for x in (
                    levels.get("resistance_far"),
                    levels.get("gamma_wall_up_next"),
                    *(levels.get("gamma_wall_up_chain") or levels.get("structure_up_chain") or []),
                ) if _n(x) is not None
            ]
            boundary_side = "LONG"

        if boundary_side and boundary_trigger is not None and boundary_stop is not None:
            _prepare_boundary_pending(
                primary,
                side=boundary_side,
                trigger=boundary_trigger,
                stop=boundary_stop,
                targets=boundary_targets,
                action=(
                    "ราคาหลุดขอบล่าง → SELL STOP; M5 ใช้ยืนยันคุณภาพหลัง trigger"
                    if boundary_side == "SHORT"
                    else "ราคาทะลุขอบบน → BUY STOP; M5 ใช้ยืนยันคุณภาพหลัง trigger"
                ),
                cancel_if=(
                    "กลับเหนือขอบบนก่อน trigger"
                    if boundary_side == "SHORT"
                    else "กลับใต้ขอบล่างก่อน trigger"
                ),
            )

    def _pending_record(route: dict[str, Any], *, role: str) -> dict[str, Any]:
        """Canonical published pending-order payload; research routes stay separate."""
        return {
            "role": role,
            "side": route.get("side"),
            "route": route.get("route"),
            "order_type": route.get("order_type"),
            "entry": route.get("trigger"),
            "stop": route.get("stop"),
            "targets": list(route.get("targets") or [])[:5],
            "rr": list(route.get("rr") or [])[:5],
            "intervening_levels": list(route.get("intervening_levels") or [])[:3],
            "state": route.get("state"),
            "cancel_if": route.get("cancel_if"),
            "risk_status": route.get("risk_plan_status"),
            "risk_warning": route.get("risk_plan_warning"),
            "preferred_liquidity_event": route.get("preferred_liquidity_event"),
        }

    def _pending_quality(route: dict[str, Any]) -> tuple[int, float]:
        """Rank source-derived pending routes without creating new geometry."""
        risk_pass = str(route.get("risk_plan_status") or "").upper() == "PASS"
        rr = route.get("rr") or []
        rr1 = _n(rr[0]) if isinstance(rr, list) and rr else None
        rr_ok = bool(route.get("rr1_eligible")) or (rr1 is not None and rr1 >= 1.0)
        execution_ready = bool(route.get("execution_ready"))
        state_score = 1 if str(route.get("state") or "").upper() in {
            "CONFIRMED", "TRIGGERED_WAIT_CONFIRMATION", "TRIGGERED",
            "IN_ZONE", "APPROACHING", "ARMED",
        } else 0
        score = (4 if risk_pass else 0) + (3 if rr_ok else 0) + (2 if execution_ready else 0) + state_score
        return score, rr1 if rr1 is not None else -1.0

    def _opposite_routes_share_boundary(left: dict[str, Any], right: dict[str, Any]) -> bool:
        left_side = str(left.get("side") or "").upper()
        right_side = str(right.get("side") or "").upper()
        if {left_side, right_side} != {"LONG", "SHORT"}:
            return False
        left_trigger = _n(left.get("trigger"))
        right_trigger = _n(right.get("trigger"))
        if left_trigger is None or right_trigger is None:
            return False
        tolerance = max(0.25, (atr or 0.0) * 0.10)
        return abs(left_trigger - right_trigger) <= tolerance

    # PUBLICATION GATE:
    # - WAIT_RANGE = genuine OCO: two opposite boundary breakouts are allowed.
    # - Every other state = exactly one executable pending direction.
    # - Alternative stays available as contingency/research context, never as a
    #   simultaneous executable pending order outside WAIT_RANGE.
    pullback_limit = _build_pullback_limit()
    publication_primary = primary
    publication_reason = "PRIMARY_ROUTE"

    # Choose the better execution geometry. LIMIT is preferred on a clean
    # pullback zone; STOP remains valid only when the breakout is very close
    # (<=6.5 pts) and has the better expected R.
    if pullback_limit is not None:
        primary_distance = abs((_n(primary.get("trigger")) or current) - current) if current is not None else 999.0
        primary_type = str(primary.get("order_type") or "").upper()
        primary_rr = _n((primary.get("rr") or [None])[0]) or -1.0
        pullback_rr = _n((pullback_limit.get("rr") or [None])[0]) or -1.0
        stop_is_tight = primary_type in {"BUY_STOP", "SELL_STOP"} and primary_distance <= 6.5
        if (not stop_is_tight) or pullback_rr >= primary_rr:
            publication_primary = pullback_limit
            primary = pullback_limit
            publication_reason = "PULLBACK_LIMIT_HIGHER_RR" if pullback_rr >= primary_rr else "PULLBACK_LIMIT_STRUCTURAL_LOCATION"

    if str(primary.get("route") or "").upper() != "WAIT_RANGE":
        if (
            isinstance(alternative, dict)
            and bool(primary.get("pending_order_ready"))
            and bool(alternative.get("pending_order_ready"))
        ):
            primary_quality = _pending_quality(primary)
            alternative_quality = _pending_quality(alternative)
            primary_risk_pass = str(primary.get("risk_plan_status") or "").upper() == "PASS"
            alternative_risk_pass = str(alternative.get("risk_plan_status") or "").upper() == "PASS"

            # Only MIXED/transition structure may switch to the contingency for
            # risk quality. The alternative may live at a different source-derived
            # boundary; requiring identical triggers would block valid contingency
            # routes. Clear BULLISH/BEARISH structure keeps its direction.
            transition_state = structural_bias == "MIXED" or route_bias == "MIXED"
            if (
                transition_state
                and not primary_risk_pass
                and alternative_risk_pass
                and alternative_quality >= primary_quality
            ):
                publication_primary = alternative
                alternative = primary
                primary = publication_primary
                primary["selection_reason"] = "PRIMARY_RISK_BLOCKED_ALTERNATIVE_BETTER_QUALIFIED"
                publication_reason = "ALTERNATIVE_SELECTED_AFTER_PRIMARY_RISK_FAILURE"
            else:
                primary["selection_reason"] = "PRIMARY_SELECTED_SINGLE_DIRECTION"
                publication_reason = "PRIMARY_SELECTED_SINGLE_DIRECTION"
        elif (
            not bool(primary.get("pending_order_ready"))
            and isinstance(alternative, dict)
            and bool(alternative.get("pending_order_ready"))
        ):
            publication_primary = alternative
            alternative = primary
            primary = publication_primary
            primary["selection_reason"] = "PRIMARY_GEOMETRY_MISSING_ALTERNATIVE_READY"
            publication_reason = "ALTERNATIVE_SELECTED_PRIMARY_GEOMETRY_MISSING"

        if bool(publication_primary.get("pending_order_ready")):
            pending_orders.append(_pending_record(publication_primary, role="PRIMARY"))
    else:
        # Genuine mid-range OCO: the two triggers are opposite boundaries, so
        # publishing both does not represent simultaneous directional conviction.
        for candidate in (long_reclaim, short_breakdown):
            if bool(candidate.get("pending_order_ready")):
                pending_orders.append(
                    _pending_record(
                        candidate,
                        role="PRIMARY" if not pending_orders else "ALTERNATIVE",
                    )
                )
        publication_reason = "RANGE_OCO_TWO_BOUNDARIES"

    pending_orders, coherence_rejections = validate_pending_orders(pending_orders)
    pending_orders, publication_rejections = _enforce_pending_publication_contract(
        pending_orders,
        wait_range=str(primary.get("route") or "").upper() == "WAIT_RANGE",
        primary_route=primary.get("route"),
    )
    if publication_rejections:
        coherence_rejections.extend(publication_rejections)

    executable_primary = bool(primary.get("execution_ready"))
    executable_alternative = bool(alternative.get("execution_ready"))
    if pending_orders:
        permission = "PLACE_PENDING_ORDERS"
    elif str(primary.get("route") or "").upper() == "WAIT_RANGE":
        permission = "WAIT_NO_ZONE"
    elif executable_primary:
        permission = "ENTER_CONDITION_SATISFIED"
    elif primary.get("risk_blocked"):
        permission = "WAIT_RISK"
    elif primary.get("trigger") is None:
        permission = "WAIT_NO_ZONE"
    else:
        permission = "WAIT_CONFIRMATION"

    # The contingency publication contract is deliberately stricter than the
    # primary pending-plan contract: show its full numeric ladder only when
    # Entry, SL and five source-derived reward-side targets are all present.
    contingency_route = alternative if isinstance(alternative, dict) else {}
    contingency_side = str(contingency_route.get("side") or "").upper()
    contingency_entry = _n(
        contingency_route.get("trigger")
        if contingency_route.get("trigger") is not None
        else contingency_route.get("entry_reference")
    )
    contingency_stop = _n(contingency_route.get("stop"))
    contingency_targets: list[float] = []
    for raw_target in contingency_route.get("targets") or []:
        target = _n(raw_target)
        if target is None or contingency_entry is None:
            continue
        if _risk_reward(contingency_side, contingency_entry, contingency_stop, target) is None:
            continue
        if target not in contingency_targets:
            contingency_targets.append(target)
    contingency_targets = contingency_targets[:5]
    contingency_rr = [
        _risk_reward(contingency_side, contingency_entry, contingency_stop, target)
        for target in contingency_targets
    ]
    contingency_long = contingency_side.startswith("LONG")
    contingency_short = contingency_side.startswith("SHORT")
    contingency_stop_valid = bool(
        contingency_entry is not None
        and contingency_stop is not None
        and (
            contingency_stop < contingency_entry
            if contingency_long
            else contingency_stop > contingency_entry
            if contingency_short
            else False
        )
    )
    contingency_targets_ordered = bool(
        len(contingency_targets) == 5
        and len(set(contingency_targets)) == 5
        and all(
            contingency_targets[index] < contingency_targets[index + 1]
            if contingency_long
            else contingency_targets[index] > contingency_targets[index + 1]
            for index in range(4)
        )
    )
    contingency_ready = bool(
        (contingency_long or contingency_short)
        and contingency_entry is not None
        and contingency_stop is not None
        and contingency_stop_valid
        and contingency_targets_ordered
        and len(contingency_rr) == 5
        and all(value is not None for value in contingency_rr)
    )
    contingency_plan = {
        "is_ready": contingency_ready,
        "side": contingency_side or None,
        "route": contingency_route.get("route"),
        "order_type": contingency_route.get("order_type"),
        "entry": contingency_entry,
        "stop": contingency_stop,
        "targets": contingency_targets,
        "rr": contingency_rr,
        "conditions": list(
            contingency_route.get("confirmation")
            or contingency_route.get("conditions")
            or []
        )[:4],
        "reason": "READY" if contingency_ready else "INCOMPLETE_SOURCE_DERIVED_LEVELS",
    }

    return {
        "version": "trade-plan-v4-two-scenario",
        "contingency_plan": contingency_plan,
        "state": overall,
        "htf_context": htf,
        "structural_bias": structural_bias,
        "direction_gate": direction_gate,
        "route_bias": route_bias,
        "current_price": current,
        "preferred_setup": primary.get("route") if primary else None,
        "squeeze_setup": squeeze_setup,
        "preferred_action": primary.get("action") if primary else "รอให้เกิด Action ที่โซน",
        "primary_setup": primary,
        "alternative_setup": alternative,
        "trade_permission": permission,
        "execution_ready": executable_primary,
        "publication_reason": publication_reason,
        "pending_orders": pending_orders,
        "coherence_rejections": coherence_rejections,
        "long": primary_long,
        "long_support": long_support,
        "short": primary_short,
        "long_reclaim": long_reclaim,
        "short_rejection": short_rejection,
        "short_breakdown": short_breakdown,
        "routes": routes,
        "rules": [
            "A structural zone is not an entry price.",
            "Entry becomes actionable only after route confirmation and risk gate pass.",
            "Primary follows the shared direction gate; outside WAIT_RANGE the alternative remains contingency context and is not published as a simultaneous pending order.",
            "TP1-TP5 must come from source-derived structural nodes; missing levels stay UNKNOWN.",
            "No structural target means NO_TRADE rather than a fabricated price ladder.",
            "Risk failure blocks execution and renders WAIT/NO_TRADE.",
            "Counter-trend confirmation never promotes the global directional state.",
            "Valid source-derived pending orders may be prepared before the next scrape; live execution remains downstream.",
            "Pending-plan readiness requires only source-derived Entry/SL/TP geometry; a Risk Gate warning must be shown instead of deleting the scenario.",
            "Breakout STOP orders are publishable only when Entry is <= 6.5 points from current price; otherwise use a qualifying pullback LIMIT or WAIT."
        ],
    }
