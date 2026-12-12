"""Unified customer decision architecture.

One deterministic DecisionObject is the source of truth for the customer-facing
Market Analysis and Trade Plan cards. Renderers never re-interpret market data.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
import re

from src.market_state import desk_note_schedule


TRUTH_VALUES = {"FRESH", "STALE", "PARTIAL", "INVALID"}
ACTIONS = {"BUY", "SELL", "WAIT", "NO TRADE"}
CONFIDENCE_VALUES = {"LOW", "MODERATE", "HIGH"}
BANNED_CUSTOMER_TOKENS = (
    "SMC", "WYCKOFF", "CRT", "ELLIOTT WAVE", "ELLIOTT",
    "MSNR", "ORB", "CISD", "BSL/SSL", "BSL", "SSL", "FVG",
    "BOS", "CHOCH", "Positive Gamma", "Negative Gamma",
)
EXECUTION_TOKENS_CARD1 = (
    "SL:", "TP1:", "TP2:", "TP3:", "TP4:",
    "BUY STOP", "SELL STOP", "ห้ามไล่ราคา",
)


@dataclass(frozen=True)
class DecisionObject:
    as_of_ict: str
    data_truth: str
    source_freshness: dict[str, str]
    market_state: str
    action: str
    confidence: str
    telemetry: dict[str, float | None]
    price_structure: dict[str, Any]
    options: dict[str, Any]
    volatility: dict[str, Any]
    oi: dict[str, Any]
    catalyst: dict[str, Any]
    key_levels: tuple[dict[str, Any], ...]
    primary_scenario: dict[str, Any]
    failure_scenario: dict[str, Any]
    risk: dict[str, Any]
    expires_at_ict: str
    active_trade: dict[str, Any] = field(default_factory=dict)
    no_trade_reason: str = ""
    price_reference: dict[str, Any] = field(default_factory=dict)
    alternative_scenario: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.data_truth not in TRUTH_VALUES:
            raise ValueError(f"invalid data_truth: {self.data_truth!r}")
        if self.action not in ACTIONS:
            raise ValueError(f"invalid action: {self.action!r}")
        if self.confidence not in CONFIDENCE_VALUES:
            raise ValueError(f"invalid confidence: {self.confidence!r}")


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    number = _n(value)
    return f"{number:,.2f}" if number is not None else "-"


def _fmt_signed_int(value: Any) -> str:
    number = _n(value)
    return f"{int(round(number)):+,d}" if number is not None else "-"


def _level_relation(level: Any, spot: Any) -> str:
    level_number = _n(level)
    spot_number = _n(spot)
    if level_number is None or spot_number is None:
        return "ไม่ทราบตำแหน่ง"
    if level_number > spot_number:
        return "เหนือราคา"
    if level_number < spot_number:
        return "ใต้ราคา"
    return "ตรงกับราคา"


def _observed_ict(value: Any) -> str:
    try:
        from datetime import timedelta
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return "--:--"
        return (dt.astimezone(timezone.utc) + timedelta(hours=7)).strftime("%H:%M")
    except Exception:
        return "--:--"


def _truth(parsed: dict[str, Any]) -> tuple[str, dict[str, str]]:
    raw = parsed.get("raw_series") or {}
    runtime = raw.get("runtime_quality") or {}
    explicit = str(raw.get("data_truth") or parsed.get("data_truth") or "").upper()
    status = str(runtime.get("status") or "").upper()
    issues = [str(x).upper() for x in (runtime.get("issues") or [])]
    critical = runtime.get("critical_fields") or {}

    stale_critical = any(
        str(value).upper() in {"STALE", "EXPIRED"} for value in critical.values()
    ) if isinstance(critical, dict) else False
    invalid_critical = any(
        str(value).upper() in {"INVALID", "MISSING", "FALSE"} for value in critical.values()
    ) if isinstance(critical, dict) else False

    if any("STALE" in issue or "EXPIRED" in issue for issue in issues) or stale_critical:
        truth = "STALE"
    elif invalid_critical or any(
        token in issue
        for issue in issues
        for token in ("MISSING", "INVALID")
    ):
        truth = "INVALID"
    elif status == "BLOCKED":
        truth = "INVALID"
    elif status == "PARTIAL":
        truth = "PARTIAL"
    elif explicit in TRUTH_VALUES:
        truth = explicit
    else:
        health = str(
            ((raw.get("market_state") or {}).get("data_health") or {}).get("status") or ""
        ).upper()
        truth = "PARTIAL" if health in {"DEGRADED", "PARTIAL"} else "FRESH"

    freshness: dict[str, str] = {}
    if isinstance(critical, dict):
        for key, value in critical.items():
            flag = str(value).upper()
            freshness[str(key)] = (
                "STALE" if flag in {"STALE", "EXPIRED"}
                else "INVALID" if flag in {"INVALID", "MISSING", "FALSE"}
                else "FRESH"
            )
    for key, value in (runtime.get("source_freshness") or {}).items():
        freshness[str(key)] = str(value).upper()
    return truth, freshness


def _execution(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    canonical = raw.get("canonical_execution_plan") or {}
    if isinstance(canonical, dict) and canonical:
        return canonical
    return ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})


def _state(parsed: dict[str, Any]) -> dict[str, Any]:
    return (parsed.get("raw_series") or {}).get("market_state") or {}


def _wall_fallback(
    parsed: dict[str, Any],
    cfd: float | None,
    fut: float | None,
    call_wall: float | None,
    put_wall: float | None,
) -> tuple[float | None, float | None]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("oi_positioning_rows") or raw.get("strike_rows") or []
    if cfd is None or fut is None or not isinstance(rows, list):
        return call_wall, put_wall

    def to_cfd(value: Any) -> float | None:
        strike = _n(value)
        return None if strike is None else strike - fut + cfd

    if call_wall is None or call_wall <= 0 or call_wall <= cfd:
        candidates = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            level = to_cfd(row.get("strike"))
            oi = _n(row.get("oiCall"))
            if level is not None and level > cfd and oi is not None:
                candidates.append((oi, -abs(level - cfd), level))
        if candidates:
            call_wall = max(candidates, key=lambda x: (x[0], x[1]))[2]

    if put_wall is None or put_wall <= 0 or put_wall >= cfd:
        candidates = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            level = to_cfd(row.get("strike"))
            oi = _n(row.get("oiPut"))
            if level is not None and level < cfd and oi is not None:
                candidates.append((oi, -abs(level - cfd), level))
        if candidates:
            put_wall = max(candidates, key=lambda x: (x[0], x[1]))[2]
    return call_wall, put_wall


def _validated_walls(
    parsed: dict[str, Any],
    cfd: float | None,
    fut: float | None,
    gamma: dict[str, Any],
) -> tuple[float | None, float | None, bool]:
    call = _n(gamma.get("call_wall"))
    put = _n(gamma.get("put_wall"))
    call, put = _wall_fallback(parsed, cfd, fut, call, put)
    combined = (
        call is not None and put is not None and call > 0 and put > 0
        and abs(call - put) <= 0.25
    )
    if not combined:
        if call is not None and (call <= 0 or (cfd is not None and call <= cfd)):
            call = None
        if put is not None and (put <= 0 or (cfd is not None and put >= cfd)):
            put = None
    return call, put, combined


def _range_from_state(state: dict[str, Any], spot: float | None = None) -> tuple[float | None, float | None]:
    """Resolve an intraday range without promoting a distant macro wall."""
    levels = state.get("levels") or {}
    range_data = state.get("range") or state.get("price_range") or {}
    low = _n(state.get("range_low"))
    high = _n(state.get("range_high"))
    if low is None and isinstance(range_data, dict):
        low = _n(range_data.get("low"))
    if high is None and isinstance(range_data, dict):
        high = _n(range_data.get("high"))

    current_low = _n(levels.get("support_current"))
    current_high = _n(levels.get("resistance_current"))
    if (
        spot is not None
        and current_low is not None
        and current_high is not None
        and current_low < spot < current_high
    ):
        current_width = current_high - current_low
        explicit_width = (
            high - low
            if low is not None and high is not None and high > low
            else None
        )
        # If the explicit range is materially wider than the nearest current
        # structural boundaries, it is a context range, not an intraday range.
        if explicit_width is None or (
            current_width > 0 and explicit_width >= current_width * 2.5
        ):
            low, high = current_low, current_high

    if low is None:
        low = current_low
    if high is None:
        high = current_high
    if low is not None and high is not None and low >= high:
        return None, None
    return low, high


def _market_state_label(state: dict[str, Any], spot: float | None, low: float | None, high: float | None, truth: str) -> str:
    if truth in {"STALE", "INVALID"}:
        return "ข้อมูลยังไม่พร้อม"
    squeeze = state.get("squeeze_playbook") or {}
    squeeze_status = str(squeeze.get("status") or "").upper()
    if any(token in squeeze_status for token in ("COMPRESSION", "PRESSURE")):
        return "กำลังบีบตัว"
    if spot is not None and low is not None and high is not None and low < spot < high:
        width = high - low
        return "บีบตัวในกรอบ" if width <= 15 else "แกว่งในกรอบ"
    if spot is not None and high is not None and spot > high:
        return "กำลังเลือกทางเหนือกรอบ"
    if spot is not None and low is not None and spot < low:
        return "กำลังเลือกทางใต้กรอบ"
    return "รอยืนยันเลือกทาง"


def _primary_setup(
    execution: dict[str, Any],
    state: dict[str, Any],
    bias_hint: str = "",
) -> dict[str, Any]:
    """Resolve one canonical setup without creating levels or extra routes."""
    primary = execution.get("primary_setup")
    if isinstance(primary, dict) and primary:
        return primary

    pending = [
        item for item in (execution.get("pending_orders") or [])
        if isinstance(item, dict)
    ]
    if pending:
        return pending[0]

    routes = [item for item in (execution.get("routes") or []) if isinstance(item, dict)]
    if not routes:
        return {}

    decision = state.get("decision") or {}
    bias = str(
        bias_hint
        or execution.get("route_bias")
        or decision.get("structural_bias")
        or state.get("structural_bias")
        or ""
    ).upper()
    preferred_side = (
        "SHORT" if bias in {"BEARISH", "SELL"}
        else "LONG" if bias in {"BULLISH", "BUY"}
        else ""
    )
    return next(
        (
            route for route in routes
            if preferred_side
            and str(route.get("side") or "").upper().startswith(preferred_side)
        ),
        routes[0],
    )


def _action(
    execution: dict[str, Any],
    truth: str,
    active: dict[str, Any],
    state: dict[str, Any],
    bias_hint: str = "",
) -> tuple[str, str]:
    primary = _primary_setup(execution, state, bias_hint)
    risk = str(
        execution.get("risk_status")
        or execution.get("risk_gate")
        or primary.get("risk_status")
        or primary.get("risk_plan_status")
        or ""
    ).upper()
    state_name = str(execution.get("state") or primary.get("state") or "").upper()
    permission = str(
        execution.get("trade_permission")
        or primary.get("trade_permission")
        or ""
    ).upper()
    market_risk = str(state.get("risk_state") or state.get("risk_regime") or "").upper()
    if truth in {"STALE", "INVALID", "PARTIAL"} or "HALT" in market_risk or risk in {"BLOCKED", "FAIL"}:
        return "NO TRADE", "ข้อมูลสำคัญไม่พร้อมหรือเกณฑ์ความเสี่ยงยังไม่ผ่าน"
    active_side = str(active.get("side") or "").upper()
    if active.get("status") in {"RUNNING", "TP1_SECURED", "TRAILING"}:
        if active_side.startswith("LONG"):
            return "BUY", ""
        if active_side.startswith("SHORT"):
            return "SELL", ""
        return "NO TRADE", "สถานะออเดอร์เดิมไม่ระบุฝั่งอย่างชัดเจน"
    if state_name in {"NO_TRADE", "DATA_INSUFFICIENT", "REJECTED"}:
        return "NO TRADE", str(
            primary.get("risk_warning")
            or primary.get("reason")
            or "แผนหลักไม่ผ่านเงื่อนไขของระบบ"
        )
    side = str(primary.get("side") or "").upper()
    order_type = str(primary.get("order_type") or "").upper()
    if not side:
        side = "LONG" if order_type.startswith("BUY") else "SHORT" if order_type.startswith("SELL") else ""
    permission_allows_entry = permission in {
        "ENTER_CONDITION_SATISFIED", "ENTER", "EXECUTE_ALLOWED"
    }
    # An explicit WAIT/BLOCK permission is authoritative. The legacy
    # execution_ready flag is a fallback only when no permission was supplied.
    execution_ready_fallback = not permission and bool(primary.get("execution_ready"))
    if state_name in {"CONFIRMED", "TRIGGERED"} and (
        permission_allows_entry or execution_ready_fallback
    ):
        if side.startswith("LONG"):
            return "BUY", ""
        if side.startswith("SHORT"):
            return "SELL", ""
    return "WAIT", ""


def _confidence(
    action: str,
    truth: str,
    state: dict[str, Any],
    execution: dict[str, Any],
    price_reference_quality: str = "FRESH",
) -> str:
    if (
        action == "NO TRADE"
        or truth != "FRESH"
        or str(price_reference_quality or "").upper() in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS"}
    ):
        return "LOW"
    audit = ((state.get("analysis_audit") or {}).get("status") or "").upper()
    if action in {"BUY", "SELL"} and truth == "FRESH" and audit in {"", "PASS", "OK"}:
        return "HIGH"
    if truth == "FRESH" and execution.get("primary_setup"):
        return "MODERATE"
    return "LOW"


def _scenario(
    execution: dict[str, Any],
    state: dict[str, Any],
    spot: float | None,
    low: float | None,
    high: float | None,
    action: str,
    bias_hint: str = "",
) -> dict[str, Any]:
    primary = _primary_setup(execution, state, bias_hint)
    pending = [x for x in (execution.get("pending_orders") or []) if isinstance(x, dict)]
    order = pending[0] if pending else primary
    if not isinstance(order, dict):
        order = {}
    side = str(order.get("side") or primary.get("side") or "").upper()
    route_name = str(order.get("route") or primary.get("route") or "").upper()
    order_type = str(order.get("order_type") or primary.get("order_type") or "").upper()
    if not order_type:
        if route_name == "LONG_SUPPORT":
            order_type = "BUY_LIMIT"
        elif route_name == "SELL_REJECTION":
            order_type = "SELL_LIMIT"
        elif side.startswith("LONG"):
            order_type = "BUY_STOP"
        elif side.startswith("SHORT"):
            order_type = "SELL_STOP"
    if not side:
        if order_type.startswith("BUY"):
            side = "LONG"
        elif order_type.startswith("SELL"):
            side = "SHORT"
    direction = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else "NONE"
    entry = _n(
        order.get("entry")
        if order.get("entry") is not None
        else order.get("trigger")
        if order.get("trigger") is not None
        else primary.get("trigger")
        if primary.get("trigger") is not None
        else primary.get("entry_reference")
    )
    stop = _n(order.get("stop") if order.get("stop") is not None else primary.get("stop") or primary.get("invalidation") or primary.get("risk_stop"))
    targets = [n for n in (_n(x) for x in (order.get("targets") or primary.get("targets") or [])) if n is not None][:4]
    max_chase = _n(order.get("max_chase") if order.get("max_chase") is not None else primary.get("max_chase"))
    conditions = [str(x).strip() for x in (primary.get("conditions") or order.get("conditions") or []) if str(x).strip()]

    if entry is not None and not conditions:
        if order_type == "BUY_LIMIT":
            conditions = [f"ราคาลงมาถึง {_fmt(entry)}", f"M15 ยังยืนเหนือ {_fmt(entry)}", "ไม่หลุดฐานที่ใช้วางแผน"]
        elif order_type == "SELL_LIMIT":
            conditions = [f"ราคาขึ้นมาถึง {_fmt(entry)}", f"M15 ยังยืนต่ำกว่า {_fmt(entry)}", "ไม่กลับขึ้นเหนือระดับที่ใช้วางแผน"]
        elif direction == "BUY":
            conditions = [f"ราคาผ่าน {_fmt(entry)}", f"M15 ปิดเหนือ {_fmt(entry)}", "แท่งถัดไปไม่กลับเข้ากรอบเดิม"]
        elif direction == "SELL":
            conditions = [f"ราคาหลุด {_fmt(entry)}", f"M15 ปิดต่ำกว่า {_fmt(entry)}", "แท่งถัดไปไม่กลับเข้ากรอบเดิม"]
    preferred = str(order.get("preferred_liquidity_event") or primary.get("preferred_liquidity_event") or "").upper()
    if preferred == "BUY_SIDE_SWEEP":
        conditions.insert(0, "เห็นการกวาดระดับด้านบนตามเงื่อนไขของแผน")
    elif preferred == "SELL_SIDE_SWEEP":
        conditions.insert(0, "เห็นการกวาดระดับด้านล่างตามเงื่อนไขของแผน")
    deduped: list[str] = []
    for item in conditions:
        if item not in deduped:
            deduped.append(item)

    if direction == "BUY":
        failure_trigger = f"ราคาไม่สามารถยืนเหนือ {_fmt(entry)}" if entry is not None else "ราคาไม่ผ่านระดับหลัก"
        failure_action = "ยกเลิกแผน Buy และกลับไปประเมินกรอบใหม่"
        watch = [x for x in (low, _n((state.get("levels") or {}).get("support_main"))) if x is not None]
    elif direction == "SELL":
        failure_trigger = f"ราคากลับมายืนเหนือ {_fmt(entry)}" if entry is not None else "ราคาหลุดระดับหลักไม่สำเร็จ"
        failure_action = "ยกเลิกแผน Sell และกลับไปประเมินกรอบใหม่"
        watch = [x for x in (high, _n((state.get("levels") or {}).get("resistance_main"))) if x is not None]
    else:
        failure_trigger = "ยังไม่มีเงื่อนไขสำหรับเปิดสถานะ"
        failure_action = "ยังไม่เปิดสถานะใหม่"
        watch = [x for x in (high, low) if x is not None]

    risk_stop = _n(
        execution.get("hard_invalidation")
        or primary.get("hard_invalidation")
        or primary.get("invalidation")
    )
    if risk_stop is None:
        if direction == "BUY":
            risk_stop = _n((state.get("levels") or {}).get("support_deep")) or stop
        elif direction == "SELL":
            risk_stop = _n((state.get("levels") or {}).get("resistance_far")) or stop
    execution_state = str(
        primary.get("state")
        or order.get("state")
        or execution.get("state")
        or "WAIT"
    ).upper()
    preferred_event = str(
        order.get("preferred_liquidity_event")
        or primary.get("preferred_liquidity_event")
        or ""
    ).upper()
    return {
        "direction": direction,
        "order_type": order_type,
        "route": route_name,
        "execution_state": execution_state,
        "trade_permission": str(execution.get("trade_permission") or "").upper(),
        "preferred_liquidity_event": preferred_event,
        "plan_complete": entry is not None and stop is not None and bool(targets),
        "conditions": tuple(deduped[:4]),
        "entry_note": "เข้าหลังเงื่อนไขครบ" if entry is not None else "ยังไม่มีจุดเข้า",
        "entry_price": entry,
        "max_chase": max_chase,
        "sl": stop,
        "tp1": targets[0] if len(targets) > 0 else None,
        "tp2": targets[1] if len(targets) > 1 else None,
        "tp3": targets[2] if len(targets) > 2 else None,
        "tp4": targets[3] if len(targets) > 3 else None,
        "failure_trigger": failure_trigger,
        "failure_action": failure_action,
        "watch_levels": tuple(dict.fromkeys(watch))[:2],
        "action": action,
    }


def _levels(
    spot: float | None,
    low: float | None,
    high: float | None,
    call_wall: float | None,
    put_wall: float | None,
    combined: bool,
) -> tuple[dict[str, Any], ...]:
    items: list[dict[str, Any]] = []
    if high is not None and (spot is None or high > spot):
        items.append({"role": "RESISTANCE", "price": high, "label": "ขอบบนของกรอบ"})
    if spot is not None:
        items.append({"role": "SPOT", "price": spot, "label": "ราคาปัจจุบัน"})
    if low is not None and (spot is None or low < spot):
        items.append({"role": "SUPPORT", "price": low, "label": "ขอบล่างของกรอบ"})
    if combined and call_wall is not None:
        items.append({"role": "OI_ZONE", "price": call_wall, "label": "Call/Put Wall ซ้อนกัน"})
    else:
        if call_wall is not None and (spot is None or call_wall > spot):
            items.append({"role": "RESISTANCE", "price": call_wall, "label": "Call Wall"})
        if put_wall is not None and (spot is None or put_wall < spot):
            items.append({"role": "OI_ZONE", "price": put_wall, "label": "Put Wall"})
    deduped: list[dict[str, Any]] = []
    for item in items:
        if not any(item["role"] == old["role"] and abs(item["price"] - old["price"]) <= 0.25 for old in deduped):
            deduped.append(item)
    return tuple(deduped[:5])


def _catalyst(parsed: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    event = raw.get("news_event") or {}
    actions = event.get("customer_card_alert_actions") or event.get("alert_actions") or []
    news = [x for x in (parsed.get("news_context") or []) if isinstance(x, dict)]
    fresh_news = [
        x for x in news
        if str(x.get("freshness") or x.get("novelty") or "").upper() not in {"STALE", "EXPIRED"}
        and str(x.get("impact_tier") or x.get("impact") or x.get("event_priority") or "").upper() in {"HIGH", "CRITICAL"}
    ]
    has_new = bool(actions or fresh_news)
    cross = bool((state.get("multi_domain") or {}).get("cross_market_conflict") or state.get("cross_market_conflict"))
    if actions:
        summary = "มีปัจจัยข่าวใหม่ที่ต้องจับตาก่อนเพิ่มความเสี่ยง"
    elif fresh_news:
        summary = "มีข่าวสำคัญล่าสุด แต่ควรดูการตอบสนองของราคาและยีลด์ร่วมกัน"
    else:
        summary = "รอบนี้ยังไม่มีข่าวใหม่ที่ข้อมูลเพียงพอจะเปลี่ยนภาพหลัก"
    if cross:
        summary += " และข้อมูลตลาดเกี่ยวเนื่องยังขัดกัน"
    return {"has_new_catalyst": has_new, "cross_market_conflict": cross, "summary": summary}


def build_decision_object(parsed: dict[str, Any], ai_result: dict[str, Any] | None = None) -> DecisionObject:
    ai_result = ai_result or {}
    raw = parsed.get("raw_series") or {}
    snapshot = parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot")
    refresh_result = ai_result.get("price_refresh") or raw.get("late_price_refresh") or {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    price_reference = dict(snapshot)
    if not price_reference and str(refresh_result.get("status") or "").upper() == "FAILED":
        price_reference = {
            "price": None,
            "symbol": "XAU/USD",
            "source": refresh_result.get("source") or "twelve_data",
            "quality_status": "STALE",
            "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
            "reason": refresh_result.get("reason") or "PRICE_REFRESH_UNAVAILABLE",
        }
    price_reference_quality = str(price_reference.get("quality_status") or "FRESH").upper()
    state = _state(parsed)
    execution = _execution(parsed, ai_result)
    truth, freshness = _truth(parsed)

    cfd = _n(parsed.get("cfd_price"))
    fut = _n(parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol")) or _n((state.get("volatility") or {}).get("iv"))
    dte = _n(parsed.get("dte"))

    gamma = state.get("gamma") or state.get("gex") or {}
    net_gex = _n(gamma.get("net_gex"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    call_wall, put_wall, walls_combined = _validated_walls(parsed, cfd, fut, gamma)
    low, high = _range_from_state(state, cfd)

    active = raw.get("active_trade_state") or {}
    if not isinstance(active, dict):
        active = {}

    action, no_trade_reason = _action(
        execution,
        truth,
        active,
        state,
        str(ai_result.get("structural_bias") or ai_result.get("bias") or ""),
    )
    market_state = _market_state_label(state, cfd, low, high, truth)
    confidence = _confidence(
        action,
        truth,
        state,
        execution,
        price_reference_quality=price_reference_quality,
    )

    volatility = state.get("volatility") or {}
    rv_state = str(
        volatility.get("rv_state")
        or volatility.get("realized_state")
        or ((raw.get("quant_metrics") or {}).get("rv_state") or "")
        or "ยังไม่มีข้อมูล RV เพียงพอ"
    )
    vol_regime = str(
        volatility.get("vol_regime")
        or volatility.get("regime")
        or "ยังไม่ชัด"
    )

    # Spot vs Gamma Flip can disagree with aggregate net GEX. Use the
    # price-relative regime in that case rather than presenting a contradiction.
    spot_side = None
    if gamma_flip is not None and cfd is not None:
        spot_side = "above" if cfd >= gamma_flip else "below"

    if net_gex is None and spot_side is None:
        gamma_summary = "โครงสร้าง Gamma ยังไม่มีค่าที่ใช้จำแนกแรงหน่วงหรือแรงเร่งได้"
        gamma_regime = "ไม่ชัด"
    elif spot_side == "below" and (net_gex is None or net_gex > 0):
        gamma_summary = (
            "ราคาอยู่ใต้ Gamma Flip จึงอยู่โซนที่การหลุดระดับสำคัญมีโอกาสขยายตัวเร็วขึ้น"
            + (" แม้ Gamma รวมของทั้งตารางจะเป็นบวก" if net_gex else "")
        )
        gamma_regime = "เร่งการแกว่ง"
    elif spot_side == "above" and (net_gex is None or net_gex <= 0):
        gamma_summary = (
            "ราคาอยู่เหนือ Gamma Flip จึงอยู่โซนที่ช่วยหน่วงการแกว่ง"
            + (" แม้ Gamma รวมของทั้งตารางจะเป็นลบ" if net_gex else "")
        )
        gamma_regime = "หน่วงการแกว่ง"
    elif net_gex is not None and net_gex > 0:
        gamma_summary = "Gamma อยู่ในฝั่งที่ช่วยหน่วงการแกว่งเมื่อราคาอยู่ใกล้ระดับที่มีสัญญาแน่น"
        gamma_regime = "หน่วงการแกว่ง"
    else:
        gamma_summary = "Gamma อยู่ในฝั่งที่ทำให้การหลุดระดับสำคัญมีโอกาสขยายตัวเร็วขึ้น"
        gamma_regime = "เร่งการแกว่ง"

    wall_summary = ""
    if walls_combined and call_wall is not None:
        wall_summary = f"Call/Put Wall ซ้อนกันที่ {_fmt(call_wall)}"
    elif put_wall is not None and call_wall is not None:
        wall_summary = f"Put Wall {_fmt(put_wall)} ใต้ราคา · Call Wall {_fmt(call_wall)} เหนือราคา"
    elif put_wall is not None:
        wall_summary = f"Put Wall {_fmt(put_wall)}"
    elif call_wall is not None:
        wall_summary = f"Call Wall {_fmt(call_wall)}"

    option_summary = ". ".join(x for x in (gamma_summary, wall_summary) if x)
    if gamma_flip is not None:
        option_summary += (
            (". " if option_summary else "")
            + f"Gamma Flip {_fmt(gamma_flip)} {_level_relation(gamma_flip, cfd)}"
        )
    if option_summary and not option_summary.endswith("."):
        option_summary += "."

    oi_raw = raw.get("oi") or {}
    expiry_roll = raw.get("expiration_rollover") or {}
    expiry_intel = raw.get("expiry_intelligence") or {}
    rollover_note = ""
    if expiry_roll.get("active"):
        rollover_note = f"ระบบสลับน้ำหนักไปสัญญาถัดไป {expiry_roll.get('to') or ''}".strip()
    elif (expiry_intel.get("comparison") or {}).get("roll_candidate"):
        rollover_note = "น้ำหนักกำลังขยับไปสัญญาถัดไป"
    elif parsed.get("expiration_code"):
        rollover_note = f"อ้างอิงสัญญา {parsed.get('expiration_code')}"

    nearby_rows = raw.get("oi_positioning_rows") or raw.get("strike_rows") or []
    nearby: list[str] = []
    for row in nearby_rows if isinstance(nearby_rows, list) else []:
        if not isinstance(row, dict) or cfd is None or fut is None:
            continue
        strike = _n(row.get("strike"))
        if strike is None:
            continue
        level = strike - fut + cfd
        if abs(level - cfd) > 30:
            continue
        call_delta = _n(row.get("oiCallChange"))
        put_delta = _n(row.get("oiPutChange"))
        delta = call_delta if abs(call_delta or 0) >= abs(put_delta or 0) else put_delta
        if delta:
            nearby.append(f"{_fmt(level)} {_level_relation(level, cfd)} {_fmt_signed_int(delta)}")
    oi_summary = " · ".join(nearby[:3]) if nearby else "ไม่มี Strike ใกล้ราคาที่ข้อมูลพอสำหรับสรุป"
    oi = {
        "is_daily_snapshot": True,
        "nearby_strikes_context": oi_summary,
        "rollover_note": rollover_note,
        "summary": "OI เป็นยอดสะสมที่เผยแพร่ ใช้ดูโครงสร้างและระดับสำคัญ ไม่ใช้เป็นคำสั่งซื้อหรือขายโดยตรง",
    }

    bias_hint = str(ai_result.get("structural_bias") or ai_result.get("bias") or "")
    scenario = _scenario(
        execution,
        state,
        cfd,
        low,
        high,
        action,
        bias_hint,
    )
    alternative_setup = execution.get("alternative_setup")
    alternative_scenario: dict[str, Any] = {}
    if isinstance(alternative_setup, dict) and alternative_setup:
        primary_route = str(scenario.get("route") or "").upper()
        alternative_route = str(alternative_setup.get("route") or "").upper()
        if alternative_route and alternative_route != primary_route:
            alternative_execution = {
                "primary_setup": alternative_setup,
                "pending_orders": [],
                "trade_permission": "CONTINGENCY_ONLY",
                "hard_invalidation": execution.get("hard_invalidation"),
            }
            alternative_scenario = _scenario(
                alternative_execution,
                state,
                cfd,
                low,
                high,
                "WAIT",
                bias_hint,
            )
            alternative_scenario["trade_permission"] = "CONTINGENCY_ONLY"
            alternative_scenario["publication_role"] = "ALTERNATIVE_NOT_SIMULTANEOUS_ORDER"
    watch = scenario.pop("watch_levels", ())
    failure = {
        "trigger_text": (
            scenario["failure_trigger"]
            if "failure_trigger" in scenario
            else ("หากเงื่อนไขหลักไม่เกิดขึ้น" if scenario["direction"] == "NONE" else "")
        ),
        "outcome_action": (
            scenario["failure_action"]
            if "failure_action" in scenario
            else "ยกเลิกแผน"
        ),
        "watch_levels": tuple(watch),
    }
    scenario.pop("failure_trigger", None)
    scenario.pop("failure_action", None)

    hard_invalidation = _n(execution.get("hard_invalidation"))
    if hard_invalidation is None:
        hard_invalidation = _n((execution.get("risk") or {}).get("hard_invalidation"))
    if hard_invalidation is None:
        hard_invalidation = (
            _n((state.get("levels") or {}).get("support_deep"))
            if scenario["direction"] == "BUY"
            else _n((state.get("levels") or {}).get("resistance_far"))
            if scenario["direction"] == "SELL"
            else None
        )

    schedule = desk_note_schedule(parsed.get("observed_at") or parsed.get("retrieved_at"))
    expires = str(schedule.get("valid_until_label") or "-")
    levels = _levels(cfd, low, high, call_wall, put_wall, walls_combined)
    catalyst = _catalyst(parsed, state)

    risk = {
        "hard_invalidation": hard_invalidation,
        "sl_rule": "ตั้ง SL ทันทีที่เปิดสถานะ",
        "tp1_rule": "เมื่อถึง TP1 ให้เลื่อน SL ตามกฎของระบบ",
        "stale_data_rule": "ถ้าข้อมูลสำคัญเป็น STALE หรือ INVALID ไม่เปิดสถานะใหม่",
    }

    primary_summary = state.get("summary") or state.get("market_summary") or ""
    price_summary = (
        f"ราคาอยู่ที่ {_fmt(cfd)} ในกรอบ {_fmt(low)}–{_fmt(high)}"
        if cfd is not None and low is not None and high is not None
        else str(primary_summary or "โครงสร้างราคายังสรุปได้ไม่ครบ")
    )

    source_freshness = dict(freshness)
    source_freshness.setdefault("price", truth)
    source_freshness.setdefault("options", truth)
    source_freshness.setdefault("news", truth)
    if price_reference:
        source_freshness["spot_reference"] = price_reference_quality

    return DecisionObject(
        as_of_ict=_observed_ict(parsed.get("observed_at") or parsed.get("retrieved_at")),
        data_truth=truth,
        source_freshness=source_freshness,
        market_state=market_state,
        action=action,
        confidence=confidence,
        telemetry={"cfd": cfd, "fut": fut, "basis": basis, "atm_iv": iv, "dte": dte},
        price_structure={
            "range_low": low,
            "range_high": high,
            "spot": cfd,
            "dist_to_high": (high - cfd) if high is not None and cfd is not None else None,
            "dist_to_low": (cfd - low) if low is not None and cfd is not None else None,
            "summary": price_summary,
            "liquidity_gate": str((state.get("liquidity") or {}).get("gate") or "").upper(),
            "liquidity_event": str((state.get("liquidity") or {}).get("preferred_event") or "").upper(),
        },
        options={
            "net_gex": net_gex,
            "gamma_regime": gamma_regime,
            "gamma_flip": gamma_flip,
            "gamma_flip_relation": _level_relation(gamma_flip, cfd),
            "call_wall": call_wall,
            "put_wall": put_wall,
            "walls_combined": walls_combined,
            "summary": option_summary,
        },
        volatility={"iv": iv, "rv_state": rv_state, "vol_regime": vol_regime, "summary": f"IV { _fmt(iv) if iv is not None else '-'}% · {vol_regime} · RV {rv_state}"},
        oi=oi,
        catalyst=catalyst,
        key_levels=levels,
        primary_scenario=scenario,
        failure_scenario=failure,
        risk=risk,
        expires_at_ict=expires,
        active_trade=dict(active),
        no_trade_reason=no_trade_reason,
        price_reference=price_reference,
        alternative_scenario=alternative_scenario,
    )


def _sanitize(text: str) -> str:
    out = str(text or "")
    out = re.sub(r"\{[^{}]*\}", "", out)
    for token in BANNED_CUSTOMER_TOKENS:
        out = re.sub(re.escape(token), "", out, flags=re.IGNORECASE)
    out = re.sub(r"\b\d+(?:\.\d+)?\s*/\s*100\b", "", out)
    out = re.sub(r"\b(?:version|regime|bias|flow_state|raw_series)\s*=", "", out, flags=re.IGNORECASE)
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    out = re.sub(r"[ \t\f\v]+", " ", out)
    out = re.sub(r" *\n *", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.replace("{", "").replace("}", "").strip()


def sanitize_customer_card(text: str, *, card: str) -> str:
    out = _sanitize(text)
    if card == "analysis":
        for token in EXECUTION_TOKENS_CARD1:
            out = re.sub(re.escape(token), "", out, flags=re.IGNORECASE)
    out = re.sub(r"\n\s*\n\s*\n+", "\n\n", out)
    return out.strip()


def _customer_action_label(action: str) -> str:
    return {
        "BUY": "ซื้อ",
        "SELL": "ขาย",
        "WAIT": "รอ",
        "NO TRADE": "งดเปิดสถานะใหม่",
    }.get(str(action or "").upper(), "รอ")


def _customer_confidence_label(confidence: str) -> str:
    return {
        "LOW": "ต่ำ",
        "MODERATE": "ปานกลาง",
        "HIGH": "สูง",
    }.get(str(confidence or "").upper(), "ต่ำ")


def _price_reference_lines(
    price_reference: dict[str, Any],
    *,
    active_trade: bool = False,
) -> list[str]:
    if not isinstance(price_reference, dict) or not price_reference:
        return []
    price = _n(price_reference.get("price"))
    symbol = str(price_reference.get("symbol") or "XAU/USD")
    source = str(price_reference.get("source") or "unknown")
    timestamp = _observed_ict(price_reference.get("market_timestamp"))
    received_at = _observed_ict(price_reference.get("received_at"))
    snapshot_id = str(price_reference.get("snapshot_id") or "UNAVAILABLE")[:10]
    quality = str(price_reference.get("quality_status") or "UNKNOWN").upper()
    price_label = _fmt(price) if price is not None else "unavailable"
    role = (
        "Spot reference — not Exness XAUUSDm execution price"
        if "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE" in str(price_reference.get("price_role") or "")
        else "reference quote"
    )
    lines = [
        f"ราคาอ้างอิง {symbol}: {price_label} · {source} · ตลาด {timestamp} ICT",
        f"รับข้อมูล {received_at} ICT · Snapshot: {snapshot_id} · {quality} · {role}",
    ]
    if quality in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS"}:
        if active_trade:
            lines.append("ราคาอ้างอิงไม่พร้อม/เปลี่ยนหลังวิเคราะห์ — การจัดการสถานะเดิมยังยึด Entry/SL/TP ของออเดอร์เดิม")
        else:
            lines.append("ราคาอ้างอิงไม่พร้อม/เปลี่ยนหลังวิเคราะห์ — เก็บแผน Entry/SL/TP เดิมไว้ แต่ต้องยืนยันราคาใหม่ก่อนเปิดสถานะ")
    return lines


def render_market_analysis_card(decision: DecisionObject) -> str:
    """Render a concise, article-style market note from canonical evidence."""
    t = decision.telemetry
    p = decision.price_structure
    o = decision.options
    v = decision.volatility
    oi = decision.oi
    c = decision.catalyst

    selected_levels = []
    seen_roles: set[str] = set()
    for item in list(decision.key_levels):
        role = str(item.get("role") or "")
        if role in {"RESISTANCE", "SPOT"}:
            if role in seen_roles:
                continue
            seen_roles.add(role)
        if role in {"RESISTANCE", "SPOT", "SUPPORT", "OI_ZONE"}:
            selected_levels.append(item)
        if len(selected_levels) >= 4:
            break

    rendered_levels = []
    for item in selected_levels:
        role = item.get("role")
        label = item.get("label") or "ระดับสำคัญ"
        rendered_levels.append(f"{_fmt(item.get('price'))} ({label})")
    level_text = " · ".join(rendered_levels) if rendered_levels else "ยังไม่มีระดับราคาที่เชื่อถือได้จากข้อมูลรอบนี้"

    if p.get("range_low") is not None and p.get("range_high") is not None:
        low, high = p.get("range_low"), p.get("range_high")
        location_text = (
            f"ราคาทองคำอยู่ที่ {_fmt(t.get('cfd'))} ภายในกรอบ {_fmt(low)}–{_fmt(high)}"
        )
        if p.get("dist_to_high") is not None and p.get("dist_to_low") is not None:
            if min(p.get("dist_to_high"), p.get("dist_to_low")) > 2:
                location_text += " และยังไม่ชิดขอบกรอบ"
            else:
                location_text += " และกำลังเข้าใกล้ขอบกรอบที่ต้องจับตา"
    else:
        location_text = f"ราคาทองคำอยู่ที่ {_fmt(t.get('cfd'))} แต่ข้อมูลรอบนี้ยังระบุกรอบหลักไม่ได้"

    market_read = (
        f"{location_text} ขณะที่ภาพรวมตลาดอยู่ในภาวะ{decision.market_state.lower()}. "
        "จึงควรรอให้ราคาทดสอบและยืนยันระดับสำคัญก่อนเพิ่มความเสี่ยง"
        if decision.action == "WAIT"
        else f"{location_text} โดยภาวะตลาดขณะนี้อยู่ในช่วง{decision.market_state.lower()}."
    )
    liquidity_labels = {
        "BUY_SIDE_SWEEP": "พบการกวาดสภาพคล่องฝั่งซื้อ แต่ยังต้องรอให้ราคายืนยันก่อนเพิ่มความเสี่ยง",
        "SELL_SIDE_SWEEP": "พบการกวาดสภาพคล่องฝั่งขาย แต่ยังต้องรอให้ราคายืนยันก่อนเพิ่มความเสี่ยง",
    }
    if p.get("liquidity_gate") == "SWEEP_DETECTED":
        liquidity_note = liquidity_labels.get(p.get("liquidity_event"))
        if liquidity_note:
            market_read += " " + liquidity_note + "."

    options_read = (
        f"{o.get('summary') or 'ข้อมูล Options ยังไม่เพียงพอสำหรับสรุปโครงสร้าง'} "
        f"ความผันผวนโดยนัยอยู่ที่ {_fmt(v.get('iv'))}% และเหลืออายุสัญญา {_fmt(t.get('dte'))} วัน. "
        f"{oi.get('summary') or ''} "
        f"ΔOI ตาม Strike (จำนวนสัญญาที่เปลี่ยนแปลง ไม่ใช่ระยะห่างจากราคาปัจจุบัน): {oi.get('nearby_strikes_context') or 'ยังไม่มีข้อมูลที่ใช้สรุปได้'}."
    ).strip()
    catalyst_read = c.get("summary") or "รอบนี้ยังไม่มีข่าวใหม่ที่ยืนยันว่ามีน้ำหนักต่อทองคำโดยตรง"
    summary = (
        "ตลาดยังไม่เลือกทิศทางชัดเจน จึงควรรอการตอบสนองบริเวณขอบกรอบ แทนการไล่ราคาในช่วงกลางกรอบ"
        if decision.action == "WAIT"
        else "เงื่อนไขของระบบสอดคล้องกับแผนที่กำหนดไว้ แต่ต้องดำเนินการตามจุดเข้าและการควบคุมความเสี่ยงเท่านั้น"
        if decision.action in {"BUY", "SELL"}
        else (decision.no_trade_reason or "ยังไม่เปิดสถานะใหม่จนกว่าข้อมูลสำคัญและเงื่อนไขความเสี่ยงจะผ่าน")
    )

    reference_lines = _price_reference_lines(decision.price_reference)
    price_line = (
        f"CFD {_fmt(t.get('cfd'))} (basis-equivalent) · Futures {_fmt(t.get('fut'))} · "
        f"Basis {_fmt(t.get('basis'))} · IV {_fmt(t.get('atm_iv'))}% · DTE {_fmt(t.get('dte'))} วัน"
    )
    text = (
        f"📊 XAUUSD MARKET ANALYSIS — {decision.as_of_ict} ICT\n"
        f"สถานะตลาด: {decision.market_state} · คำสั่งตอนนี้: {_customer_action_label(decision.action)} "
        f"· ความมั่นใจ: {_customer_confidence_label(decision.confidence)}\n"
        f"{price_line}\n"
        + ("\n".join(reference_lines) + "\n" if reference_lines else "")
        + "\n"
        f"ภาพตลาด — {market_read}\n\n"
        f"Options และความผันผวน — {options_read}\n\n"
        f"ข่าวและปัจจัยแวดล้อม — {catalyst_read}\n\n"
        f"ระดับราคาที่ควรติดตาม — {level_text}\n\n"
        f"มุมมองของระบบ — {summary}"
    )
    return sanitize_customer_card(text, card="analysis")


def render_trade_plan_card(decision: DecisionObject) -> str:
    """Render the execution plan as readable prose while keeping order levels explicit."""
    t = decision.telemetry
    s = decision.primary_scenario
    failure = decision.failure_scenario

    direction = str(s.get("direction") or "NONE").upper()
    direction_label = "ซื้อ" if direction == "BUY" else "ขาย" if direction == "SELL" else "รอ"

    reference_lines = _price_reference_lines(
        decision.price_reference,
        active_trade=decision.active_trade.get("status") in {"RUNNING", "TP1_SECURED", "TRAILING"},
    )
    reference_block = "\n".join(reference_lines)
    if reference_block:
        reference_block += "\n"

    if decision.active_trade.get("status") in {"RUNNING", "TP1_SECURED", "TRAILING"}:
        active = decision.active_trade
        raw_side = str(active.get("side") or "").upper()
        side = "BUY" if raw_side.startswith("LONG") else "SELL" if raw_side.startswith("SHORT") else "สถานะเดิม"
        targets = list(active.get("targets") or [])[:4]
        hit_tps = {int(x) for x in active.get("hit_tps") or [] if str(x).isdigit()}
        target_lines = [
            f"TP{idx}: {_fmt(value)}" + (" (ถึงเป้าแล้ว)" if idx in hit_tps else "")
            for idx, value in enumerate(targets, 1)
        ] or ["ยังไม่มีเป้าหมายที่บันทึกไว้"]
        sections = [
            f"🎯 XAUUSD TRADE PLAN — {decision.as_of_ict} ICT",
            reference_block.rstrip() if reference_block else "",
            "\n".join([
                f"สถานะ: {'ถือ BUY อยู่' if side == 'BUY' else 'ถือ SELL อยู่' if side == 'SELL' else 'สถานะเดิมยังระบุฝั่งไม่ได้'}",
                f"Entry: {_fmt(active.get('entry'))}",
                f"SL: {_fmt(active.get('active_stop'))}",
                "เป้าหมาย:",
                *target_lines,
            ]),
            "ให้คง Stop Loss ตามระบบ และปรับตามกฎเมื่อราคาไปถึงเป้าหมายแรก",
            f"แผนนี้มีผลถึง {decision.expires_at_ict}",
        ]
        return sanitize_customer_card("\n\n".join(section for section in sections if section), card="trade")

    if decision.action == "NO TRADE":
        reason = decision.no_trade_reason or (
            "ข้อมูลสำคัญยังไม่พร้อมสำหรับการเปิดสถานะใหม่"
            if decision.data_truth in {"STALE", "INVALID"}
            else "เงื่อนไขความเสี่ยงยังไม่ผ่าน"
        )
        text = (
            f"🎯 XAUUSD TRADE PLAN — {decision.as_of_ict} ICT\n"
            + reference_block
            + f"\nสถานะ: งดเปิดสถานะใหม่ เนื่องจาก{reason}. "
            "ให้รอจนกว่าข้อมูลสำคัญจะกลับมาใช้งานได้และระบบประเมินแผนใหม่ "
            f"รายงานรอบนี้มีผลถึง {decision.expires_at_ict}."
        )
        return sanitize_customer_card(text, card="trade")

    execution_state = str(s.get("execution_state") or "WAIT").upper()
    state_labels = {
        "ARMED": "เข้าใกล้จุดเข้า — ยังไม่ครบเงื่อนไข",
        "TRIGGERED": "ราคาแตะระดับแล้ว แต่ยังต้องรอการยืนยัน",
        "TRIGGERED_WAIT_CONFIRMATION": "ราคาแตะระดับแล้ว แต่ยังต้องรอการยืนยัน",
        "PENDING_LIQUIDITY_SWEEP": "กำลังรอการกวาดสภาพคล่อง",
        "WAIT_LIQUIDITY_SWEEP": "กำลังรอการกวาดสภาพคล่อง",
        "NO_TRADE": "แผนยังไม่ผ่านเกณฑ์ความเสี่ยง",
        "DATA_INSUFFICIENT": "ข้อมูลไม่เพียงพอสำหรับเปิดสถานะ",
        "WAIT": "รอ — ยังไม่ถึงจังหวะเข้า",
    }
    status_label = state_labels.get(execution_state, _customer_action_label(decision.action))
    conditions = [str(x).strip() for x in list(s.get("conditions") or [])[:3] if str(x).strip()]
    condition_text = " จากนั้น ".join(conditions) if conditions else "รอให้ราคาแสดงสัญญาณยืนยันตามแผน"
    entry_note = s.get("entry_note") or "หลังเงื่อนไขครบ"
    entry_price = s.get("entry_price")
    entry_text = f"{_fmt(entry_price)} ({entry_note})" if entry_price is not None else str(entry_note)
    max_chase = s.get("max_chase")
    sl = s.get("sl")
    tp_values = [s.get("tp1"), s.get("tp2"), s.get("tp3"), s.get("tp4")]
    plan_complete = bool(s.get("plan_complete"))

    if plan_complete:
        level_lines = [
            "ระดับแผนหลัก",
            f"Entry: {_fmt(entry_price)}",
            f"SL: {_fmt(sl)}",
            *[
                f"TP{idx}: {_fmt(value)}"
                for idx, value in enumerate(tp_values, 1)
                if value is not None
            ],
        ]
        if max_chase is not None:
            level_lines.append(f"ไม่ไล่ราคาเมื่อเกิน {_fmt(max_chase)}")
    else:
        level_lines = [
            "ระดับราคา Entry / SL / TP ยังไม่ครบจากข้อมูลที่ยืนยันได้",
            "จึงยังไม่ควรนำไปตั้งคำสั่งล่วงหน้า",
        ]
    level_text = "\n".join(level_lines)

    alternative = decision.alternative_scenario or {}
    alternative_text = ""
    if alternative and alternative.get("direction") in {"BUY", "SELL"}:
        alt_side = "ซื้อ" if alternative.get("direction") == "BUY" else "ขาย"
        alt_conditions = [
            str(x).strip() for x in list(alternative.get("conditions") or [])[:2] if str(x).strip()
        ]
        alt_direction = "LONG" if alternative.get("direction") == "BUY" else "SHORT"
        alt_route = str(alternative.get("route") or "").strip()
        route_note = f" โดยใช้เส้นทาง {alt_route}" if alt_route else ""
        alternative_text = (
            f"\n\nแผนทางเลือก — {alt_direction} (Contingency only): "
            f"ใช้ได้ต่อเมื่อแผนหลักถูกยกเลิกเท่านั้น ไม่ใช่คำสั่งเปิดสองฝั่งพร้อมกัน"
            f"{route_note}"
        )
        if alternative.get("plan_complete"):
            alt_targets = " · ".join(
                f"TP{idx}: {_fmt(alternative.get(f'tp{idx}'))}"
                for idx in range(1, 5)
                if alternative.get(f"tp{idx}") is not None
            )
            alternative_text += (
                f" ระดับอ้างอิงคือ Entry: {_fmt(alternative.get('entry_price'))} "
                f"และ SL: {_fmt(alternative.get('sl'))}"
                + (f" โดยมีเป้าหมาย {alt_targets}" if alt_targets else "")
                + "."
            )
        else:
            alternative_text += " ระดับเข้าและจุดออกยังไม่ครบ จึงยังไม่เปิดใช้แผนนี้."
        if alt_conditions:
            alternative_text += " เงื่อนไขคือ " + " จากนั้น ".join(alt_conditions) + "."

    watch = list(failure.get("watch_levels") or [])[:2]
    watch_text = " และ ".join(_fmt(x) for x in watch) if watch else "ระดับที่ระบุในแผนหลัก"
    failure_text = (
        f"{failure.get('trigger_text') or 'หากเงื่อนไขหลักไม่เกิดขึ้น'} "
        f"{failure.get('outcome_action') or 'ให้ยกเลิกแผนและประเมินใหม่'}"
    )

    price_basis_note = (
        "ระดับ Entry, SL และ TP ใช้ CFD-equivalent basis ส่วนเส้นบนกราฟแปลงเป็น Spot reference เพื่อแสดงผลเท่านั้น"
        if decision.price_reference else ""
    )
    lines = [
        f"🎯 XAUUSD TRADE PLAN — {decision.as_of_ict} ICT",
        reference_block.rstrip() if reference_block else "",
        f"สถานะ: {status_label} · แผนหลัก — {direction_label}",
        f"แผนหลักจะพิจารณาเมื่อ{condition_text} ครบแล้วเท่านั้น",
        level_text,
        alternative_text.strip(),
        f"หากสถานการณ์ไม่เป็นไปตามแผน {failure_text}. ระดับที่ควรติดตามคือ {watch_text}.",
        "เมื่อเปิดสถานะให้ตั้ง Stop Loss ทันที และเมื่อถึงเป้าหมายแรกให้เลื่อน Stop Loss ตามกฎของระบบ "
        "หากข้อมูลสำคัญเป็น STALE หรือ INVALID จะไม่เปิดสถานะใหม่",
        price_basis_note,
        f"แผนนี้มีผลถึง {decision.expires_at_ict}",
    ]
    text = "\n\n".join(line for line in lines if line)
    return sanitize_customer_card(text, card="trade")



def _authority_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def _authority_unique_prices(values: Iterable[Any]) -> tuple[Decimal, ...]:
    unique = {_authority_decimal(value) for value in values}
    return tuple(sorted(value for value in unique if value is not None))


def _authority_side(value: Any) -> str:
    label = str(value or "").strip().upper()
    if label in {"LONG", "BUY", "BULLISH"} or label.startswith("LONG"):
        return "LONG"
    if label in {"SHORT", "SELL", "BEARISH"} or label.startswith("SHORT"):
        return "SHORT"
    return "WAIT"


@dataclass(frozen=True, slots=True)
class ImmutableDecisionObject:
    """Frozen deterministic execution geometry and risk authority."""

    direction: str
    order_type: str | None
    entry_price: Decimal | None
    stop_loss: Decimal | None
    tp1: Decimal | None
    tp2: Decimal | None
    tp3: Decimal | None
    tp4: Decimal | None
    rr_ratio: tuple[Decimal | None, ...]
    risk_gate_status: str
    allowed_price_levels: tuple[Decimal, ...]
    route: str | None = None
    version: str = "decision-authority.v1"

    @classmethod
    def from_execution_plan(
        cls,
        execution_plan: dict[str, Any] | None,
        *,
        allowed_price_levels: Iterable[Any] = (),
    ) -> "ImmutableDecisionObject":
        plan = execution_plan if isinstance(execution_plan, dict) else {}
        pending = plan.get("pending_orders")
        primary = plan.get("primary_setup")
        primary = primary if isinstance(primary, dict) else {}
        order: dict[str, Any] = {}
        if isinstance(pending, list):
            order = next((item for item in pending if isinstance(item, dict)), {})
        if not order:
            order = primary

        def first_number(*values: Any) -> Decimal | None:
            for value in values:
                number = _authority_decimal(value)
                if number is not None:
                    return number
            return None

        direction = _authority_side(order.get("side") or primary.get("side"))
        route = str(order.get("route") or primary.get("route") or "").strip() or None
        order_type = str(order.get("order_type") or "").strip().upper() or None
        entry = first_number(
            order.get("entry"), order.get("trigger"), order.get("entry_reference")
        )
        stop = first_number(
            order.get("stop"), order.get("stop_loss"), order.get("original_stop")
        )
        raw_targets = order.get("targets")
        if not isinstance(raw_targets, list):
            raw_targets = [order.get(f"tp{i}") for i in range(1, 5)]
        targets = [_authority_decimal(value) for value in raw_targets[:4]]
        targets.extend([None] * (4 - len(targets)))

        raw_rr = order.get("rr")
        if not isinstance(raw_rr, list):
            raw_rr = order.get("rr_ratio")
        rr_values = (
            tuple(_authority_decimal(value) for value in raw_rr[:4])
            if isinstance(raw_rr, list)
            else ()
        )

        risk = order.get("risk") if isinstance(order.get("risk"), dict) else {}
        gate_status = str(
            order.get("risk_status")
            or order.get("risk_plan_status")
            or risk.get("status")
            or ""
        ).strip().upper()
        blocked = (
            bool(order.get("risk_blocked"))
            or str(plan.get("trade_permission") or "").upper() == "WAIT_RISK"
            or gate_status in {
                "BLOCKED", "FAIL", "FAILED", "WARNING", "REJECTED", "WAIT_RISK"
            }
        )
        if direction == "WAIT" or entry is None or stop is None:
            gate_status = "BLOCKED" if blocked else "PENDING"
        elif blocked:
            gate_status = "BLOCKED"
        elif gate_status == "PASS":
            gate_status = "PASS"
        else:
            gate_status = "PENDING"

        allowed = list(allowed_price_levels)
        allowed.extend([entry, stop, *targets])
        return cls(
            direction=direction,
            order_type=order_type,
            entry_price=entry,
            stop_loss=stop,
            tp1=targets[0],
            tp2=targets[1],
            tp3=targets[2],
            tp4=targets[3],
            rr_ratio=rr_values,
            risk_gate_status=gate_status,
            allowed_price_levels=_authority_unique_prices(allowed),
            route=route,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        for key in (
            "entry_price", "stop_loss", "tp1", "tp2", "tp3", "tp4",
        ):
            value = payload[key]
            payload[key] = str(value) if value is not None else None
        payload["rr_ratio"] = [
            str(value) if value is not None else None for value in self.rr_ratio
        ]
        payload["allowed_price_levels"] = [
            str(value) for value in self.allowed_price_levels
        ]
        return payload


__all__ = [
    "DecisionObject",
    "ImmutableDecisionObject",
    "build_decision_object",
    "render_market_analysis_card",
    "render_trade_plan_card",
    "sanitize_customer_card",
]
