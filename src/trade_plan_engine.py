"""Deterministic conditional trade-plan state machine.

The analyst proposes context; this module decides whether a setup is merely armed,
has triggered, or is confirmed. It never places an order.
"""
from __future__ import annotations

from typing import Any

from src.confirmation_engine import confirm_setup
from src.risk_engine import evaluate_setup_risk
from src.direction_gate import resolve_execution_bias
from src.trade_plan_ranking import rank_trade_routes


def _n(v: Any) -> float | None:
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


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
        # Canonical market_map stores route targets as a source-derived list
        # (e.g. long_reclaim_trade_targets). Older payloads may expose tp1..tp5.
        values = [_n(market_map.get(f"{prefix}_tp{i}")) for i in range(1, 6)]
        if not any(v is not None for v in values):
            candidates = [
                market_map.get(f"{prefix}_trade_targets"),
                market_map.get(f"{prefix}_targets"),
                market_map.get(legacy_prefix) if legacy_prefix else None,
            ]
            for candidate in candidates:
                if isinstance(candidate, list):
                    values = [_n(x) for x in candidate[:5]]
                    if any(v is not None for v in values):
                        break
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
        rr = [_risk_reward(side, trigger, stop, x) for x in targets]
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

    # Select a conservative structural candidate first. The final choice is
    # made later by comparing all four order geometries after source-derived
    # Entry/SL/TP values have been prepared.
    if squeeze_setup is not None and squeeze_status == "TRIGGERED":
        primary = squeeze_setup
        alternative = _pick_active([short_rejection, short_breakdown, long_reclaim, long_support])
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
        primary = _range_wait_setup()
        alternative = _range_wait_setup()

    if primary is None:
        primary = _pick_active([short_rejection, short_breakdown, long_reclaim, long_support])
        alternative = _pick_active([long_reclaim, long_support, short_rejection, short_breakdown])

    if str(primary.get("route") or "").upper() == "WAIT_RANGE":
        overall = "WAIT"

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
        original_route = str(route.get("route") or "").upper()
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

        # Keep the source-derived scenario for diagnostics, but mark it
        # unworthy when no target reaches 1R. The delivery layer can hide it
        # instead of turning a bad setup into a fake "trade opportunity".
        risk = evaluate_setup_risk(
            side, trigger, stop, valid_targets,
            atr=atr, spread=spread, slippage=None,
        )
        risk_per_unit = abs(trigger - stop)
        worthwhile_targets = [
            target for target in valid_targets
            if risk_per_unit > 0 and _risk_reward(side, trigger, stop, target) >= 1.0
        ]
        worthwhile = bool(worthwhile_targets)
        order_type = _pending_order_type(original_route, side)
        route_name = original_route or ("BUY_BREAKOUT" if is_long else "SELL_BREAKDOWN")
        rr = [_risk_reward(side, trigger, stop, target) for target in valid_targets]
        route.update({
            "side": side,
            "route": route_name,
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
            "worthwhile": worthwhile,
            "risk_plan_status": "PASS" if risk.get("status") == "PASS" and worthwhile else "WARNING",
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
                    action="BUY STOP: ใช้เมื่อราคาผ่านขอบบนและต้องการตามแรงเบรก",
                    cancel_if="กรอบถูกยกเลิกหรือราคากลับลงใต้ขอบล่างก่อน trigger",
                )
            if sell_targets:
                _prepare_boundary_pending(
                    short_breakdown,
                    side="SHORT",
                    trigger=support,
                    stop=resistance,
                    targets=sell_targets,
                    action="SELL STOP: ใช้เมื่อราคาหลุดขอบล่างและต้องการตามแรงลง",
                    cancel_if="กรอบถูกยกเลิกหรือราคากลับเหนือขอบบนก่อน trigger",
                )

            # A range also creates two mean-reversion entries. These are
            # LIMIT orders because the desired fill is at the boundary before
            # a breakout: buy the lower boundary / sell the upper boundary.
            range_up_targets = [resistance] + buy_targets
            range_down_targets = [support] + sell_targets
            _prepare_boundary_pending(
                long_support,
                side="LONG",
                trigger=support,
                stop=_n(market_map.get("long_support_invalidation")),
                targets=range_up_targets,
                action="BUY LIMIT: รอรับที่ขอบล่าง; ใช้เมื่อราคายังแกว่งในกรอบ",
                cancel_if="ราคาหลุดขอบล่างและยืนต่ำกว่ากรอบ",
            )
            _prepare_boundary_pending(
                short_rejection,
                side="SHORT",
                trigger=resistance,
                stop=_n(market_map.get("short_rejection_stop")),
                targets=range_down_targets,
                action="SELL LIMIT: รอขายที่ขอบบน; ใช้เมื่อราคายังแกว่งในกรอบ",
                cancel_if="ราคาทะลุขอบบนและยืนเหนือกรอบ",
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

    # In the middle of a range we can prepare both breakout orders now.
    # This is deliberately independent of the live liquidity sweep gate:
    # the pending order itself becomes the trigger mechanism.
    if str(primary.get("route") or "").upper() == "WAIT_RANGE":
        for candidate in (long_support, short_rejection, long_reclaim, short_breakdown):
            if bool(candidate.get("pending_order_ready")):
                pending_orders.append({
                    "role": "PRIMARY" if not pending_orders else "ALTERNATIVE",
                    "side": candidate.get("side"),
                    "route": candidate.get("route"),
                    "order_type": candidate.get("order_type"),
                    "entry": candidate.get("trigger"),
                    "stop": candidate.get("stop"),
                    "targets": list(candidate.get("targets") or [])[:4],
                    "rr": list(candidate.get("rr") or [])[:4],
                    "state": candidate.get("state"),
                    "cancel_if": candidate.get("cancel_if"),
                    "risk_status": candidate.get("risk_plan_status"),
                    "risk_warning": candidate.get("risk_plan_warning"),
                    "worthwhile": bool(candidate.get("worthwhile", True)),
                })

    if str(primary.get("route") or "").upper() != "WAIT_RANGE" and bool(primary.get("pending_order_ready")):
        pending_orders.append({
            "role": "PRIMARY",
            "side": primary.get("side"),
            "route": primary.get("route"),
            "order_type": primary.get("order_type"),
            "entry": primary.get("trigger"),
            "stop": primary.get("stop"),
            "targets": list(primary.get("targets") or [])[:4],
            "rr": list(primary.get("rr") or [])[:4],
            "state": primary.get("state"),
            "cancel_if": primary.get("cancel_if"),
            "risk_status": primary.get("risk_plan_status"),
            "risk_warning": primary.get("risk_plan_warning"),
            "worthwhile": bool(primary.get("worthwhile", True)),
        })
        if isinstance(alternative, dict) and bool(alternative.get("pending_order_ready")) and bool(alternative.get("worthwhile", True)):
            pending_orders.append({
                "role": "ALTERNATIVE",
                "side": alternative.get("side"),
                "route": alternative.get("route"),
                "order_type": alternative.get("order_type"),
                "entry": alternative.get("trigger"),
                "stop": alternative.get("stop"),
                "targets": list(alternative.get("targets") or [])[:4],
                "rr": list(alternative.get("rr") or [])[:4],
                "state": alternative.get("state"),
                "cancel_if": alternative.get("cancel_if"),
                "risk_status": alternative.get("risk_plan_status"),
                "risk_warning": alternative.get("risk_plan_warning"),
                "worthwhile": bool(alternative.get("worthwhile", True)),
            })

    # Compare BUY_LIMIT / SELL_LIMIT / BUY_STOP / SELL_STOP only after
    # their final source-derived geometry exists. Structural bias is a score
    # input, not permission to blindly choose BUY_STOP or SELL_STOP.
    route_candidates = [long_support, short_rejection, long_reclaim, short_breakdown]
    route_ranking = rank_trade_routes(route_candidates, state)
    route_lookup = {str(x.get("route") or "").upper(): x for x in route_candidates}
    eligible_names = [
        str(item.get("route") or "").upper()
        for item in (route_ranking.get("ranking") or [])
        if item.get("pending_order_ready") and item.get("worthwhile")
    ]
    ranked_routes = [route_lookup[name] for name in eligible_names if name in route_lookup]
    support_for_rank = _n(levels.get("support_current"))
    resistance_for_rank = _n(levels.get("resistance_current"))
    distance_limit = max(1.0, (atr or 0.0) * 0.35)
    midrange = bool(
        current is not None
        and support_for_rank is not None
        and resistance_for_rank is not None
        and support_for_rank < current < resistance_for_rank
        and (current - support_for_rank) > distance_limit
        and (resistance_for_rank - current) > distance_limit
    )
    if ranked_routes and (squeeze_setup is None or squeeze_status != "TRIGGERED"):
        if midrange:
            # Price location is an execution gate. Even with a bullish/bearish
            # structural bias, a mid-range market has no current fill edge.
            # Keep the directional bias for ranking diagnostics, but make the
            # live primary state WAIT_RANGE and keep source-derived pending
            # scenarios available on both sides.
            primary = _range_wait_setup()
            alternative = _range_wait_setup()
            overall = "WAIT"
        else:
            primary = ranked_routes[0]
            alternative = ranked_routes[1] if len(ranked_routes) > 1 else _range_wait_setup()
    elif not ranked_routes and (squeeze_setup is None or squeeze_status != "TRIGGERED"):
        primary = _range_wait_setup()
        alternative = _range_wait_setup()
        overall = "WAIT"

    if pending_orders:
        order_lookup = {str(x.get("route") or "").upper(): x for x in pending_orders}
        ordered_orders = []
        for item in (route_ranking.get("ranking") or []):
            route_name = str(item.get("route") or "").upper()
            order = order_lookup.get(route_name)
            if order is None or not item.get("worthwhile", True):
                continue
            order = dict(order)
            order["role"] = "BEST" if not ordered_orders else "ALTERNATIVE"
            order["rank_score"] = item.get("score")
            order["selection_reasons"] = item.get("reasons") or []
            ordered_orders.append(order)
        pending_orders = ordered_orders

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

    return {
        "version": "trade-plan-v5-ranked-four-routes",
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
        "pending_orders": pending_orders,
        "route_ranking": route_ranking,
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
            "Primary is the highest-ranked worthwhile route among BUY_LIMIT / SELL_LIMIT / BUY_STOP / SELL_STOP; structural bias is a scoring input, not an automatic entry.",
            "TP1-TP5 must come from source-derived structural nodes; missing levels stay UNKNOWN.",
            "No structural target means NO_TRADE rather than a fabricated price ladder.",
            "Risk failure blocks execution and renders WAIT/NO_TRADE.",
            "Counter-trend confirmation never promotes the global directional state.",
            "Valid source-derived pending orders may be prepared before the next scrape; live execution remains downstream.",
            "Pending-plan readiness requires only source-derived Entry/SL/TP geometry; a Risk Gate warning must be shown instead of deleting the scenario.",
        ],
    }