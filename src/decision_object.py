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
    "BOS", "CHOCH",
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
    contingency_plan: dict[str, Any] = field(default_factory=dict)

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
    price_reference_quality: str | None = None,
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
    if (
        truth in {"STALE", "INVALID", "PARTIAL"}
        or str(price_reference_quality or "").upper() in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"}
        or "HALT" in market_risk
        or risk in {"BLOCKED", "FAIL"}
    ):
        if str(price_reference_quality or "").upper() in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"}:
            return "NO TRADE", "ราคาอ้างอิง Spot ไม่ผ่าน freshness gate"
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
        if route_name in {"LONG_SUPPORT", "BUY_SUPPORT"}:
            order_type = "BUY_LIMIT"
        elif route_name in {"SELL_REJECTION", "SHORT_REJECTION"}:
            order_type = "SELL_LIMIT"
        elif route_name in {"LONG_RECLAIM", "BUY_BREAKOUT", "LONG_BREAKOUT"}:
            order_type = "BUY_STOP"
        elif route_name in {"SHORT_BREAKDOWN", "SELL_BREAKDOWN"}:
            order_type = "SELL_STOP"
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
    targets = [n for n in (_n(x) for x in (order.get("targets") or primary.get("targets") or [])) if n is not None][:5]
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
        "tp5": targets[4] if len(targets) > 4 else None,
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


def _option_detail(parsed: dict[str, Any], state: dict[str, Any], *, forward: float | None, iv: float | None, dte: float | None, gamma: dict[str, Any], net_gex: float | None, gamma_regime: str) -> dict[str, Any]:
    """Build an auditable options-positioning summary from the selected expiry.

    Published OI is positioning, not signed aggressor flow. Greek exposures
    below are OI-weighted model proxies, not observed dealer inventory.
    """
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    rows = [row for row in rows if isinstance(row, dict) and _n(row.get("strike")) is not None]
    dex = state.get("dex") or raw.get("dex") or {}
    fe = state.get("fe_metrics") or raw.get("fe_metrics") or {}
    fe_greeks = fe.get("greeks") or {}
    surface = fe.get("volatility_surface") or {}
    regimes = fe.get("regimes") or {}
    psychology = state.get("psychology") or raw.get("market_psychology") or {}
    squeeze = psychology.get("squeeze") or {}
    dealer = psychology.get("dealer") or {}

    def fmt_or_na(value: Any, digits: int = 2) -> str:
        number = _n(value)
        return f"{number:,.{digits}f}" if number is not None else "ยังไม่มีข้อมูล"

    def fmt_signed(value: Any, digits: int = 2) -> str:
        number = _n(value)
        return f"{number:+,.{digits}f}" if number is not None else "ยังไม่มีข้อมูล"

    # OI-weighted Black-76 Vega/Theta. The GC multiplier is applied per
    # contract, then multiplied by published OI. Missing IV/strike/DTE is never
    # replaced with an invented value.
    vega_exposure = 0.0
    theta_exposure = 0.0
    greek_contracts = 0
    if forward is not None and forward > 0 and dte is not None and dte > 0:
        try:
            from src.financial_engineering import black76_greeks
            for row in rows:
                strike = _n(row.get("strike"))
                if strike is None or strike <= 0:
                    continue
                row_dte = _n(row.get("dte"))
                if row_dte is None:
                    row_dte = dte
                if row_dte <= 0:
                    continue
                shared_iv = _n(row.get("vol"))
                if shared_iv is None:
                    shared_iv = iv
                if shared_iv is not None:
                    shared_iv = shared_iv / 100.0 if shared_iv > 1.5 else shared_iv
                for side, oi_key, iv_keys in (
                    ("call", "oiCall", ("callIV", "call_iv", "iv_call")),
                    ("put", "oiPut", ("putIV", "put_iv", "iv_put")),
                ):
                    oi_value = _n(row.get(oi_key))
                    if oi_value is None or oi_value <= 0:
                        continue
                    side_iv = next((_n(row.get(key)) for key in iv_keys if _n(row.get(key)) is not None), None)
                    sigma = side_iv if side_iv is not None else shared_iv
                    if sigma is None or sigma <= 0:
                        continue
                    sigma = sigma / 100.0 if sigma > 1.5 else sigma
                    greeks = black76_greeks(
                        forward, strike, sigma, row_dte,
                        option_type=side, contract_multiplier=100.0,
                    )
                    vega = _n(greeks.get("vega_per_1pct"))
                    theta = _n(greeks.get("theta_per_day"))
                    if vega is not None and theta is not None:
                        vega_exposure += vega * oi_value
                        theta_exposure += theta * oi_value
                        greek_contracts += int(oi_value)
        except Exception:
            # Keep the rest of the evidence packet even if this optional model
            # surface cannot be evaluated in a constrained runtime.
            greek_contracts = 0

    # Moneyness is classified against the selected CME Futures contract.
    call_itm = call_otm = put_itm = put_otm = 0.0
    oi_rows: list[tuple[float, float, float]] = []
    for row in rows:
        strike = _n(row.get("strike"))
        call_oi = _n(row.get("oiCall"))
        put_oi = _n(row.get("oiPut"))
        if strike is None or call_oi is None or put_oi is None:
            continue
        call_oi, put_oi = max(call_oi, 0.0), max(put_oi, 0.0)
        oi_rows.append((strike, call_oi, put_oi))
        if forward is not None:
            if strike < forward:
                call_itm += call_oi
                put_otm += put_oi
            elif strike > forward:
                call_otm += call_oi
                put_itm += put_oi

    atm_strike = None
    atm_call_oi = atm_put_oi = None
    if forward is not None and oi_rows:
        nearest = min(oi_rows, key=lambda item: abs(item[0] - forward))
        atm_strike, atm_call_oi, atm_put_oi = nearest
    moneyness = (
        f"Strike ใกล้ ATM {_fmt(atm_strike)} (Call OI {fmt_or_na(atm_call_oi, 0)} / Put OI {fmt_or_na(atm_put_oi, 0)}) · "
        f"ITM Call {fmt_or_na(call_itm, 0)} / Put {fmt_or_na(put_itm, 0)} · "
        f"OTM Call {fmt_or_na(call_otm, 0)} / Put {fmt_or_na(put_otm, 0)}"
        if atm_strike is not None else "ATM / ITM / OTM: ยังไม่มี Futures และ OI ราย Strike ครบ"
    )

    # Max Pain estimate for the selected expiry, using only strikes where both
    # call and put OI are present. This is an OI payout proxy, not a forecast.
    max_pain = None
    if len(oi_rows) >= 3:
        payouts = []
        for settle in sorted({item[0] for item in oi_rows}):
            payout = sum(
                call_oi * max(0.0, settle - strike)
                + put_oi * max(0.0, strike - settle)
                for strike, call_oi, put_oi in oi_rows
            )
            payouts.append((payout, settle))
        if payouts:
            max_pain = min(payouts, key=lambda item: (item[0], item[1]))[1]

    pinning_watch = None
    if (
        atm_strike is not None and forward is not None and dte is not None and dte <= 3.0
        and abs(atm_strike - forward) <= max(5.0, forward * 0.0015)
    ):
        pinning_watch = {
            "strike": atm_strike,
            "distance": abs(atm_strike - forward),
            "dte": dte,
        }

    term_label = {
        "BACKWARDATION": "Front IV สูงกว่า Back IV",
        "CONTANGO": "Back IV สูงกว่า Front IV",
        "FLAT": "Term Structure ค่อนข้างแบน",
    }.get(str(surface.get("term_regime") or "").upper())
    skew_label = {
        "CALL_SKEW_DEMAND": "25Δ Call IV สูงกว่า Put IV",
        "PUT_SKEW_DEMAND": "25Δ Put IV สูงกว่า Call IV",
        "BALANCED": "25Δ Skew ค่อนข้างสมดุล",
    }.get(str(surface.get("skew_regime") or "").upper())

    squeeze_status = str(squeeze.get("status") or "UNKNOWN").upper()
    squeeze_label = {
        "CONFIRMED_PROXY": "โครงสร้าง squeeze ผ่านเกณฑ์ proxy",
        "DEVELOPING": "เริ่มมีสัญญาณ squeeze แต่ยังไม่ยืนยัน",
        "SQUEEZE_FAILURE": "squeeze ล้มเหลว/ราคากลับเข้ากรอบ",
        "NOT_CONFIRMED": "ยังไม่พบหลักฐาน squeeze เพียงพอ",
    }.get(squeeze_status, "ยังประเมิน squeeze ไม่ได้")
    squeeze_direction = str(squeeze.get("direction") or "").upper()
    if squeeze_direction in {"UP", "DOWN"}:
        squeeze_label += " ฝั่ง " + ("ขึ้น" if squeeze_direction == "UP" else "ลง")

    dealer_regime = str(dealer.get("regime") or "").upper()
    dealer_label = {
        "POSITIVE_GAMMA": "Net GEX บวก: hedge มีแนวโน้มหน่วงการแกว่งและเพิ่มแรงกลับเข้าหาค่าเฉลี่ย",
        "NEGATIVE_GAMMA": "Net GEX ลบ: hedge มีแนวโน้มขยายการเคลื่อนไหวเมื่อราคาเร่งตัว",
        "NEAR_ZERO_GAMMA": "Net GEX ใกล้ศูนย์: ทิศทางแรง hedge ยังไม่ชัด",
        "UNKNOWN": "ข้อมูล Net GEX ไม่พอประเมินกลไก hedge",
    }.get(dealer_regime, "ยังไม่มีหลักฐานพอประเมินกลไก hedge")
    dealer_label += " (เป็นสมมติฐานจาก GEX ไม่ใช่ inventory ที่สังเกตได้)"

    delta_usd = _n(dex.get("modeled_dealer_dex_usd"))
    delta_units = _n(dex.get("modeled_dealer_dex_units"))
    vanna = _n(fe_greeks.get("near_spot_vanna_exposure"))
    charm = _n(fe_greeks.get("near_spot_charm_exposure"))
    delta_gamma_line = (
        f"Delta/DEX: {_fmt(delta_units)} หน่วย · Modeled DEX {_fmt(delta_usd)} USD"
        if delta_units is not None or delta_usd is not None
        else "Delta/DEX: ยังไม่มี Delta ราย Strike ที่เพียงพอ"
    )
    gamma_line = (
        f"Gamma/GEX: Net GEX {fmt_signed(net_gex)} · Gamma regime {gamma_regime}"
        if net_gex is not None
        else "Gamma/GEX: ยังไม่มี Net GEX ที่ตรวจสอบได้"
    )
    vega_line = (
        f"Vega (OI-weighted Black-76): {fmt_signed(vega_exposure)} ต่อ 1 vol point"
        if greek_contracts > 0 else "Vega: ยังไม่มี IV ราย Strike/DTE เพียงพอ"
    )
    theta_line = (
        f"Theta (OI-weighted Black-76): {fmt_signed(theta_exposure)} ต่อวัน"
        if greek_contracts > 0 else "Theta: ยังไม่มี IV ราย Strike/DTE เพียงพอ"
    )
    vanna_line = (
        f"Vanna ใกล้ราคา: {fmt_signed(vanna)} (OI-weighted model) · {regimes.get('vanna') or 'UNKNOWN'}"
        if vanna is not None else "Vanna: ยังไม่มีข้อมูลที่ใช้คำนวณได้"
    )
    charm_line = (
        f"Charm ใกล้ราคา: {fmt_signed(charm)} (OI-weighted model) · {regimes.get('charm') or 'UNKNOWN'}"
        if charm is not None else "Charm: ยังไม่มีข้อมูลที่ใช้คำนวณได้"
    )

    detail_lines = [
        delta_gamma_line,
        gamma_line,
        vega_line,
        theta_line,
        vanna_line,
        charm_line,
        f"Gamma Flip: {fmt_or_na(gamma.get('gamma_flip'))} · Net GEX regime: {gamma_regime}",
        f"Vol Surface: {term_label or 'Term Structure ไม่มีข้อมูลครบ'} · {skew_label or '25Δ Skew ไม่มีข้อมูลครบ'}",
        f"Dealer Hedge: {dealer_label}",
        f"Squeeze: {squeeze_label} (ใช้ OHLC/structure proxy ไม่ใช่ tape จริง)",
        moneyness,
        f"Max Pain (คำนวณจาก OI expiry นี้): {_fmt(max_pain) if max_pain is not None else 'ยังคำนวณไม่ได้'}",
        (
            f"Pinning Watch: Strike {_fmt(pinning_watch['strike'])} ห่าง Futures {_fmt(pinning_watch['distance'])} · DTE {_fmt(pinning_watch['dte'])} วัน"
            if pinning_watch else "Pinning: ยังไม่มีเงื่อนไขใกล้หมดอายุและ OI ใกล้ ATM มากพอ"
        ),
        "ข้อจำกัด: OI เป็นยอดคงค้าง ไม่ได้บอก aggressor/dealer inventory; Greeks, DEX, Max Pain และ Pinning เป็นค่าคำนวณ/สมมติฐาน ไม่ใช่คำสั่งซื้อขาย",
    ]
    return {
        "detail_lines": detail_lines,
        "max_pain": max_pain,
        "atm_strike": atm_strike,
        "moneyness": moneyness,
        "modeled_dex_usd": delta_usd,
        "vega_exposure": vega_exposure if greek_contracts else None,
        "theta_exposure": theta_exposure if greek_contracts else None,
        "vanna_exposure": vanna,
        "charm_exposure": charm,
        "squeeze_status": squeeze_status,
        "dealer_regime": dealer_regime,
        "oi_rows_used": len(oi_rows),
        "greek_contracts_used": greek_contracts,
    }


def _catalyst(parsed: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    event = raw.get("news_event") or {}
    actions = event.get("customer_card_alert_actions") or event.get("alert_actions") or []
    news = [x for x in (parsed.get("news_context") or []) if isinstance(x, dict)]
    observed_raw = parsed.get("observed_at") or parsed.get("retrieved_at")
    observed_date = None
    try:
        observed_dt = datetime.fromisoformat(str(observed_raw).replace("Z", "+00:00"))
        if observed_dt.tzinfo is None:
            observed_dt = observed_dt.replace(tzinfo=timezone.utc)
        from datetime import timedelta
        observed_date = (observed_dt.astimezone(timezone.utc) + timedelta(hours=7)).date().isoformat()
    except (TypeError, ValueError):
        pass

    fresh_news = []
    for item in news:
        freshness = str(item.get("freshness") or item.get("novelty") or "").upper()
        impact = str(item.get("impact_tier") or item.get("impact") or item.get("event_priority") or "").upper()
        if freshness in {"STALE", "EXPIRED", "OLD"} or impact not in {"HIGH", "CRITICAL"}:
            continue
        published = item.get("published_at") or item.get("published_at_utc") or item.get("event_time")
        if observed_date and published:
            try:
                published_dt = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
                if published_dt.tzinfo is None:
                    published_dt = published_dt.replace(tzinfo=timezone.utc)
                from datetime import timedelta
                local_date = (published_dt.astimezone(timezone.utc) + timedelta(hours=7)).date().isoformat()
                if local_date != observed_date:
                    continue
            except (TypeError, ValueError):
                pass
        fresh_news.append(item)

    fresh_news.sort(
        key=lambda item: (
            1 if str(item.get("impact_tier") or item.get("impact") or item.get("event_priority") or "").upper() == "CRITICAL" else 0,
            _n(item.get("news_score")) or 0.0,
        ),
        reverse=True,
    )
    items = []
    for item in fresh_news[:3]:
        headline = str(item.get("headline") or item.get("title") or "").strip()
        if not headline:
            continue
        actual = item.get("actual")
        forecast = item.get("forecast")
        previous = item.get("previous")
        delta_text = ""
        if actual not in (None, "") and forecast not in (None, ""):
            delta_text = f"Actual {actual} เทียบ Forecast {forecast}"
            if previous not in (None, ""):
                delta_text += f" · Previous {previous}"
        items.append({
            "headline": headline,
            "source": item.get("source"),
            "published_at": item.get("published_at") or item.get("published_at_utc") or item.get("event_time"),
            "impact": str(item.get("impact_tier") or item.get("impact") or "HIGH").upper(),
            "gold_bias": item.get("gold_bias"),
            "gold_channel": item.get("gold_channel"),
            "surprise": item.get("surprise"),
            "actual_forecast": delta_text,
        })

    if not items and actions:
        for action in actions[:3]:
            headline = str(action.get("headline") or action.get("title") or "").strip() if isinstance(action, dict) else ""
            if headline:
                items.append({
                    "headline": headline,
                    "source": (action.get("source") if isinstance(action, dict) else None),
                    "published_at": (action.get("published_at") if isinstance(action, dict) else None),
                    "impact": "HIGH",
                    "gold_bias": (action.get("gold_bias") if isinstance(action, dict) else None),
                    "actual_forecast": "",
                })
    has_new = bool(items or actions)
    cross = bool((state.get("multi_domain") or {}).get("cross_market_conflict") or state.get("cross_market_conflict"))
    if items:
        summary = f"พบข่าวสำคัญที่ผ่าน freshness gate {len(items)} รายการ; ประเมินผลผ่าน Actual/Forecast และการตอบสนองของราคา"
    elif actions:
        summary = "มี event alert ที่ผ่านเกณฑ์ระบบ แต่ไม่มี headline ที่ยืนยันซ้ำใน news context"
    else:
        summary = "ไม่พบข่าววันนี้ระดับสูงที่ผ่านการตรวจสอบและมีข้อมูลเพียงพอจะเปลี่ยนภาพทองคำ"
    if cross:
        summary += " และข้อมูลตลาดเกี่ยวเนื่องยังขัดกัน"
    return {
        "has_new_catalyst": has_new,
        "cross_market_conflict": cross,
        "summary": summary,
        "items": items,
        "observed_date_ict": observed_date,
    }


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
        price_reference_quality=price_reference_quality if price_reference else None,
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
    option_detail = _option_detail(
        parsed, state, forward=fut, iv=iv, dte=dte, gamma=gamma, net_gex=net_gex, gamma_regime=gamma_regime
    )
    oi = {
        "is_daily_snapshot": True,
        "nearby_strikes_context": oi_summary,
        "rollover_note": rollover_note,
        "summary": "OI เป็นยอดสะสมที่เผยแพร่ ใช้ดูโครงสร้างและระดับสำคัญ ไม่ใช้เป็นคำสั่งซื้อหรือขายโดยตรง",
        "max_pain": option_detail.get("max_pain"),
        "atm_strike": option_detail.get("atm_strike"),
        "moneyness": option_detail.get("moneyness"),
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
    contingency_source = execution.get("contingency_plan")
    if not isinstance(contingency_source, dict):
        contingency_source = {}
    alternative_setup = execution.get("alternative_setup")
    if not isinstance(alternative_setup, dict) or not alternative_setup:
        if contingency_source:
            alternative_setup = {
                "route": contingency_source.get("route"),
                "side": contingency_source.get("side"),
                "order_type": contingency_source.get("order_type"),
                "trigger": contingency_source.get("entry"),
                "entry_reference": contingency_source.get("entry"),
                "stop": contingency_source.get("stop"),
                "targets": list(contingency_source.get("targets") or []),
                "rr": list(contingency_source.get("rr") or []),
                "conditions": list(contingency_source.get("conditions") or []),
            }
        else:
            alternative_setup = {}
    alternative_scenario: dict[str, Any] = {}
    contingency_plan: dict[str, Any] = {}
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

            # Full contingency publication requires source-derived Entry, SL and
            # five valid reward-side targets. A supplied flag may only close the
            # gate further; it can never promote an incomplete ladder.
            alt_side = str(alternative_scenario.get("direction") or "").upper()
            alt_entry = _n(alternative_scenario.get("entry_price"))
            alt_stop = _n(alternative_scenario.get("sl"))
            alt_targets = [
                _n(alternative_scenario.get(f"tp{idx}"))
                for idx in range(1, 6)
            ]
            valid_targets = [target for target in alt_targets if target is not None]
            stop_on_risk_side = bool(
                alt_entry is not None
                and alt_stop is not None
                and (
                    alt_stop < alt_entry
                    if alt_side == "BUY"
                    else alt_stop > alt_entry
                    if alt_side == "SELL"
                    else False
                )
            )
            target_progression = bool(
                len(valid_targets) == 5
                and len(set(valid_targets)) == 5
                and all(
                    valid_targets[index] < valid_targets[index + 1]
                    if alt_side == "BUY"
                    else valid_targets[index] > valid_targets[index + 1]
                    for index in range(4)
                )
            )
            geometry_ready = bool(
                alt_side in {"BUY", "SELL"}
                and alt_entry is not None
                and alt_stop is not None
                and stop_on_risk_side
                and len(valid_targets) == 5
                and all(
                    ((target - alt_entry) if alt_side == "BUY" else (alt_entry - target)) > 0
                    for target in valid_targets
                )
                and target_progression
            )
            explicit_ready = contingency_source.get("is_ready")
            is_ready = geometry_ready and (explicit_ready is not False)
            alternative_scenario["is_ready"] = is_ready
            contingency_plan = {
                **alternative_scenario,
                "is_ready": is_ready,
                "targets": alt_targets if is_ready else [],
                "reason": (
                    "READY"
                    if is_ready
                    else str(contingency_source.get("reason") or "INCOMPLETE_SOURCE_DERIVED_LEVELS")
                ),
            }
    if not contingency_plan and isinstance(contingency_source, dict):
        # Keep the alternative section visible even when market conditions
        # have not produced an alternative route or a complete price ladder.
        # No direction or numeric level is inferred for this placeholder.
        contingency_plan = {
            "is_ready": False,
            "direction": "NONE",
            "order_type": str(contingency_source.get("order_type") or ""),
            "route": str(contingency_source.get("route") or ""),
            "conditions": list(contingency_source.get("conditions") or [])[:3],
            "reason": str(
                contingency_source.get("reason")
                or "ALTERNATIVE_ROUTE_NOT_READY"
            ),
        }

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
            "detail_lines": option_detail.get("detail_lines") or [],
            **option_detail,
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
        contingency_plan=contingency_plan,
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
    if quality in {"FRESH"} and price is not None:
        return []
    price_label = _fmt(price) if price is not None else "unavailable"
    lines = [
        f"ราคาอ้างอิง {symbol}: {price_label} · {source} · ตลาด {timestamp} ICT · {quality}",
        f"รับข้อมูล {received_at} ICT · Snapshot: {snapshot_id} · Spot reference — not Exness XAUUSDm execution price",
    ]
    if quality in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"}:
        if active_trade:
            lines.append("Spot reference ไม่สด/ยืนยันไม่ได้ — การจัดการสถานะเดิมยังยึด Entry/SL/TP ของออเดอร์เดิม")
        else:
            lines.append("ราคาอ้างอิงไม่สด/ยืนยันไม่ได้ — เก็บ Entry/SL/TP เดิมไว้ แต่ต้องยืนยันราคาใหม่ก่อนเปิดสถานะ")
    return lines

def render_market_analysis_card(decision: DecisionObject) -> str:
    """Render one desk-style analysis card shared by Telegram and Discord."""
    t = decision.telemetry
    p = decision.price_structure
    o = decision.options
    v = decision.volatility
    oi = decision.oi
    c = decision.catalyst

    def _signed(value: Any) -> str:
        number = _n(value)
        return f"{number:+,.2f}" if number is not None else "—"

    def _money_millions(value: Any) -> str:
        number = _n(value)
        if number is None:
            return "ยังไม่มีข้อมูล"
        sign = "+" if number >= 0 else "−"
        return f"{sign}${abs(number) / 1_000_000:,.2f}M"

    regime_names = {
        "บีบตัวในกรอบ": "Compression",
        "กำลังบีบตัว": "Compression",
        "แกว่งในกรอบ": "Range",
        "ผันผวนเร่งตัว": "Expansion",
        "กำลังเลือกทางเหนือกรอบ": "Upside Expansion",
        "กำลังเลือกทางใต้กรอบ": "Downside Expansion",
        "กวาดสภาพคล่องแล้วรอดูแรงดึงกลับ": "Liquidity Sweep",
        "ข้อมูลยังไม่พร้อม": "Data Degraded",
    }
    regime = regime_names.get(decision.market_state, "Transition")

    cfd = t.get("cfd")
    fut = t.get("fut")
    basis = t.get("basis")
    iv = t.get("atm_iv")
    dte = t.get("dte")
    max_pain = o.get("max_pain")
    gex = _n(o.get("net_gex"))
    gamma_flip = _n(o.get("gamma_flip"))

    low, high = p.get("range_low"), p.get("range_high")
    if low is not None and high is not None and cfd is not None:
        location_text = (
            f"ราคา CFD อยู่ที่ <b>{_fmt(cfd)}</b> ภายในกรอบ "
            f"<b>{_fmt(low)}–{_fmt(high)}</b>"
        )
        dist_high = _n(p.get("dist_to_high"))
        dist_low = _n(p.get("dist_to_low"))
        if dist_high is not None and dist_low is not None:
            if min(dist_high, dist_low) <= 2:
                location_text += " และกำลังทดสอบขอบกรอบที่ต้องจับตา"
            else:
                location_text += " โดยยังมีระยะห่างจากขอบกรอบ"
    else:
        location_text = (
            f"ราคา CFD อยู่ที่ <b>{_fmt(cfd)}</b> แต่ยังไม่มีกรอบระยะสั้น "
            "ที่ยืนยันได้จากข้อมูลรอบนี้"
        )

    effective_gamma_regime = str(o.get("gamma_regime") or "").strip()
    if effective_gamma_regime == "เร่งการแกว่ง":
        aggregate_note = (
            f" โดย Net GEX รวมอยู่ที่ {_money_millions(gex)}"
            if gex is not None else ""
        )
        flip_note = (
            f" โดย Gamma Flip {_fmt(gamma_flip)} อยู่{_level_relation(gamma_flip, cfd)}ราคาปัจจุบัน"
            if gamma_flip is not None else ""
        )
        gamma_thesis = (
            "<b>Gamma Regime: Negative Gamma / Volatility Expansion</b>"
            + aggregate_note
            + flip_note
            + ". ตามสมมติฐาน Dealer Hedging แรง Hedge อาจเร่งการเคลื่อนไหว "
            "เมื่อราคาหลุดหรือยืนพ้นระดับสำคัญได้จริง"
        )
    elif effective_gamma_regime == "หน่วงการแกว่ง":
        aggregate_note = (
            f" โดย Net GEX รวมอยู่ที่ {_money_millions(gex)}"
            if gex is not None else ""
        )
        flip_note = (
            f" และราคาอยู่{_level_relation(gamma_flip, cfd)} Gamma Flip {_fmt(gamma_flip)}"
            if gamma_flip is not None else ""
        )
        gamma_thesis = (
            "<b>Gamma Regime: Positive Gamma / Volatility Damping</b>"
            + aggregate_note
            + flip_note
            + ". ตามสมมติฐาน Dealer Hedging แรง Hedge อาจช่วยหน่วงความผันผวน "
            "และเพิ่มโอกาสที่ราคาจะกลับเข้าหาค่าเฉลี่ยบริเวณ Strike ที่มี OI หนาแน่น"
        )
    elif gex is not None:
        gamma_label = "Positive Gamma" if gex > 0 else "Negative Gamma" if gex < 0 else "Near-Zero Gamma"
        gamma_thesis = (
            f"<b>Net GEX: {gamma_label} ({_money_millions(gex)})</b> "
            "แต่ยังไม่มี Gamma Regime ที่ยืนยันได้เพียงพอจะสรุปกลไก Hedge บริเวณราคาปัจจุบัน"
        )
    else:
        gamma_thesis = (
            "ยังไม่มีค่า Net GEX หรือ Gamma Regime ที่ยืนยันได้ "
            "จึงยังสรุปทิศทางแรง Dealer Hedging จาก Gamma ไม่ได้"
        )

    liquidity_labels = {
        "BUY_SIDE_SWEEP": "พบการกวาดสภาพคล่องฝั่งซื้อจาก Structured Liquidity Event แต่ยังต้องรอ Price Reaction",
        "SELL_SIDE_SWEEP": "พบการกวาดสภาพคล่องฝั่งขายจาก Structured Liquidity Event แต่ยังต้องรอ Price Reaction",
    }
    liquidity_note = liquidity_labels.get(p.get("liquidity_event"), "")
    if p.get("liquidity_gate") != "SWEEP_DETECTED":
        liquidity_note = ""

    if decision.action == "WAIT":
        strategy_text = (
            "<b>กลยุทธ์หลัก:</b> รอให้ราคาทดสอบขอบกรอบและยืนยันด้วย Price Action "
            "ไม่ไล่ราคาในช่วงกลางกรอบ และไม่ใช้ OI เพียงอย่างเดียวเลือกทิศทาง"
        )
    elif decision.action in {"BUY", "SELL"}:
        strategy_text = (
            f"<b>กลยุทธ์หลัก:</b> ระบบอนุญาตให้ดำเนินการฝั่ง "
            f"<b>{decision.action}</b> ตาม Entry, Stop Loss และ Risk Gate "
            "ของแผนที่ผ่านการตรวจสอบเท่านั้น"
        )
    else:
        strategy_text = (
            f"<b>กลยุทธ์หลัก:</b> <b>งดเปิดสถานะใหม่</b> — "
            f"{decision.no_trade_reason or 'ข้อมูลสำคัญหรือเกณฑ์ความเสี่ยงยังไม่ผ่าน'}"
        )

    catalyst_summary = str(
        c.get("summary")
        or "รอบนี้ยังไม่พบข่าวระดับ High/Critical ที่ผ่านการตรวจสอบเพียงพอจะเปลี่ยนภาพหลัก"
    )
    news_lines: list[str] = []
    for item in (c.get("items") or [])[:3]:
        if not isinstance(item, dict):
            continue
        headline = str(item.get("headline") or "").strip()
        if not headline:
            continue
        source = f" · {item.get('source')}" if item.get("source") else ""
        impact = str(item.get("impact") or "HIGH").upper()
        line = f"• <b>{impact}</b> — {headline}{source}"
        if item.get("actual_forecast"):
            line += f"\n  {item['actual_forecast']}"
        if item.get("gold_bias"):
            line += f"\n  ผลต่อทองคำ: {item['gold_bias']}"
        news_lines.append(line)
    catalyst_block = catalyst_summary
    if news_lines:
        catalyst_block += "\n" + "\n".join(news_lines)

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
        if len(selected_levels) >= 5:
            break
    level_lines = [
        f"• <b>{_fmt(item.get('price'))}</b> — {item.get('label') or 'ระดับสำคัญ'}"
        for item in selected_levels
    ]
    level_block = "\n".join(level_lines) if level_lines else "ยังไม่มีระดับราคาที่เชื่อถือได้จากข้อมูลรอบนี้"

    detail_lines = [
        str(item).strip()
        for item in (o.get("detail_lines") or [])
        if str(item).strip()
    ]

    def take_details(prefixes: tuple[str, ...]) -> list[str]:
        selected: list[str] = []
        for line in detail_lines:
            if line.lower().startswith(tuple(prefix.lower() for prefix in prefixes)):
                selected.append(line)
        return selected

    def render_detail_group(title: str, lines: list[str]) -> str:
        if not lines:
            return ""
        return "<b>" + title + "</b>\n" + "\n".join(f"• {line}" for line in lines)

    gamma_details = take_details(("Delta/DEX:", "Gamma/GEX:", "Gamma Flip:"))
    greek_details = take_details(("Vega", "Theta", "Vanna", "Charm", "Vol Surface:"))
    positioning_details = take_details((
        "Dealer Hedge:",
        "Squeeze:",
        "Strike ใกล้ ATM",
        "ATM / ITM / OTM:",
        "Pinning Watch:",
        "Pinning:",
    ))
    caveat_details = take_details(("ข้อจำกัด:",))

    walls = []
    if o.get("put_wall") is not None:
        walls.append(f"Put Wall <b>{_fmt(o.get('put_wall'))}</b>")
    if o.get("call_wall") is not None:
        walls.append(f"Call Wall <b>{_fmt(o.get('call_wall'))}</b>")
    wall_line = " · ".join(walls) if walls else "ยังไม่มี Wall ที่ยืนยันได้"

    options_blocks = [
        render_detail_group("Gamma Exposure and Dealer Hedging", gamma_details),
        render_detail_group("Volatility Surface and Greeks", greek_details),
        render_detail_group("Positioning, Moneyness and Pinning", positioning_details),
        "<b>Options Walls</b>\n" + wall_line,
        (
            "<b>Intraday ΔOI ตาม Strike</b>\n"
            + str(oi.get("nearby_strikes_context") or "ยังไม่มีข้อมูล ΔOI ราย Strike ที่ใช้สรุปได้")
            + "\nOI เป็นยอดสะสมที่เผยแพร่ ใช้ดูโครงสร้างและระดับสำคัญ ไม่ใช้เป็นคำสั่งซื้อหรือขายโดยตรง"
            + "\nΔOI ตาม Strike คือจำนวนสัญญาที่เปลี่ยนแปลง ไม่ใช่ระยะห่างจากราคาปัจจุบัน "
            "และไม่สามารถระบุ aggressor หรือ Inventory จริงของ Dealer ได้"
        ),
    ]
    if caveat_details:
        options_blocks.append("\n".join(caveat_details))
    options_blocks = [block for block in options_blocks if block and block.strip()]

    net_gex_line = (
        f" • <b>Net GEX:</b> {_money_millions(gex)}"
        if gex is not None else ""
    )
    gamma_regime = str(o.get("gamma_regime") or "ยังไม่ชัด")
    gamma_context = (
        f" • <b>Gamma Regime:</b> {gamma_regime}"
        + (f" • <b>Gamma Flip:</b> {_fmt(gamma_flip)} ({o.get('gamma_flip_relation')})" if gamma_flip is not None else "")
    )

    reference_lines = _price_reference_lines(decision.price_reference)
    header = [
        f"🏛️ <b>XAUUSD ANALYSIS — {decision.as_of_ict} น.</b>",
        f"<b>Regime:</b> {regime} ({decision.market_state})",
        f"<b>CFD:</b> {_fmt(cfd)} | <b>Fut:</b> {_fmt(fut)} | <b>Basis:</b> {_signed(basis)}",
        f"<b>IV:</b> {_fmt(iv)}% | <b>DTE:</b> {_fmt(dte)} วัน | <b>Max Pain:</b> {_fmt(max_pain)}",
    ]
    if reference_lines:
        header.extend(reference_lines)

    thesis_parts = [
        location_text + ".",
        gamma_thesis + ".",
    ]
    if liquidity_note:
        thesis_parts.append(liquidity_note + ".")
    thesis_parts.extend([
        f"<b>ข่าวและปัจจัยวันนี้:</b> {catalyst_block}",
        strategy_text,
    ])
    executive_thesis = "\n\n".join(thesis_parts)

    text = (
        "\n".join(header)
        + "\n\n<b>1. Executive Thesis (ภาพรวมและกลยุทธ์)</b>\n"
        + executive_thesis
        + "\n\n<b>ระดับราคาที่ควรติดตาม</b>\n"
        + level_block
        + "\n\n<b>2. Derivatives and Volatility Microstructure Analysis</b>\n"
        + gamma_regime + net_gex_line
        + "\n" + gamma_context
        + "\n\n"
        + "\n\n".join(options_blocks)
    )
    return sanitize_customer_card(text, card="analysis")


def render_trade_plan_card(decision: DecisionObject) -> str:
    """Render the deterministic primary plan and a strictly gated contingency."""
    s = decision.primary_scenario
    failure = decision.failure_scenario

    active_trade = decision.active_trade
    has_active = active_trade.get("status") in {"RUNNING", "TP1_SECURED", "TRAILING"}
    reference_lines = _price_reference_lines(
        decision.price_reference,
        active_trade=has_active,
    )
    reference_block = "\n".join(reference_lines)

    def rr_text(side: str, entry: Any, stop: Any, target: Any) -> str | None:
        if side not in {"BUY", "SELL"}:
            return None
        e, sl, tp = _n(entry), _n(stop), _n(target)
        if e is None or sl is None or tp is None:
            return None
        risk = abs(e - sl)
        reward = (tp - e) if side == "BUY" else (e - tp)
        if risk <= 0 or reward <= 0:
            return None
        return f"{reward / risk:.2f} RR"

    def risk_distance(entry: Any, stop: Any) -> float | None:
        e, sl = _n(entry), _n(stop)
        return abs(e - sl) if e is not None and sl is not None else None

    def level_lines(
        heading: str,
        side: str,
        entry: Any,
        stop: Any,
        targets: list[Any],
    ) -> list[str]:
        distance = risk_distance(entry, stop)
        sl_text = f"• <b>SL:</b> {_fmt(stop)}"
        if distance is not None:
            sl_text += f" ({distance:.2f} $)"
        lines = [
            f"<b>{heading}</b>",
            f"• <b>Entry:</b> {_fmt(entry)}",
            sl_text,
        ]
        available_targets = [
            target for target in list(targets or [])[:5]
            if _n(target) is not None
        ]
        for idx, target in enumerate(available_targets, 1):
            rr = rr_text(side, entry, stop, target)
            target_text = f"• <b>TP{idx}:</b> {_fmt(target)}"
            if rr:
                target_text += f" ({rr})"
            lines.append(target_text)
        return lines

    if has_active:
        raw_side = str(active_trade.get("side") or "").upper()
        side = "BUY" if raw_side.startswith("LONG") else "SELL" if raw_side.startswith("SHORT") else "WAIT"
        entry = active_trade.get("entry")
        stop = active_trade.get("active_stop")
        targets = list(active_trade.get("targets") or [])[:5]
        hit_tps = {int(x) for x in active_trade.get("hit_tps") or [] if str(x).isdigit()}
        distance = risk_distance(entry, stop)
        lines = [
            f"🎯 <b>XAUUSD TRADE PLAN — {decision.as_of_ict} น.</b>",
            f"<b>สถานะ:</b> ถือ {side} อยู่",
            f"• <b>Entry:</b> {_fmt(entry)}",
            f"• <b>SL:</b> {_fmt(stop)}" + (f" ({distance:.2f} $)" if distance is not None else ""),
        ]
        for idx, target in enumerate(targets, 1):
            if _n(target) is None:
                continue
            value = f"• <b>TP{idx}:</b> {_fmt(target)}"
            rr = rr_text(side, entry, stop, target)
            if rr:
                value += f" ({rr})"
            if idx in hit_tps:
                value += " (ถึงเป้าแล้ว)"
            lines.append(value)
        lines.extend([
            "ตั้ง Stop Loss ตามสถานะเดิม และปรับตามกฎเมื่อราคาไปถึงเป้าหมายแรก",
            f"แผนนี้มีผลถึง {decision.expires_at_ict}",
        ])
        if reference_block:
            lines.insert(1, reference_block)
        return sanitize_customer_card("\n".join(lines), card="trade")

    if decision.action == "NO TRADE":
        reason = decision.no_trade_reason or (
            "ข้อมูลสำคัญยังไม่พร้อมสำหรับการเปิดสถานะใหม่"
            if decision.data_truth in {"STALE", "INVALID", "PARTIAL"}
            else "เงื่อนไขความเสี่ยงยังไม่ผ่าน"
        )
        reference_quality = str(decision.price_reference.get("quality_status") or "").upper()
        quote_blocked = bool(decision.price_reference) and reference_quality in {
            "STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"
        }
        if quote_blocked and bool(s.get("plan_complete")):
            direction = str(s.get("direction") or "NONE").upper()
            order_type = str(s.get("order_type") or "").upper().replace("_", " ").strip()
            order_label = order_type if order_type in {"BUY LIMIT", "BUY STOP", "SELL LIMIT", "SELL STOP"} else "WAIT"
            targets = [s.get(f"tp{idx}") for idx in range(1, 6)]
            lines = [
                f"🎯 <b>XAUUSD TRADE PLAN — {decision.as_of_ict} น.</b>",
                *reference_lines,
                f"<b>สถานะ:</b> งดเปิดสถานะใหม่ — {reason}",
                f"<b>แผนเดิม (ยังไม่อนุญาตให้เปิด) — {order_label}</b>",
                *level_lines("ระดับแผนหลัก", direction, s.get("entry_price"), s.get("sl"), targets),
                "คงระดับ Entry/SL/TP เดิมไว้ แต่ต้องยืนยัน Spot Reference ใหม่ก่อนเปิดสถานะ; ห้ามใช้ราคาอ้างอิงที่ STALE หรือ INVALID เป็นราคา execution",
                f"แผนนี้มีผลถึง {decision.expires_at_ict}",
            ]
            return sanitize_customer_card("\n".join(lines), card="trade")
        lines = [
            f"🎯 <b>XAUUSD TRADE PLAN — {decision.as_of_ict} น.</b>",
            *reference_lines,
            f"<b>สถานะ:</b> งดเปิดสถานะใหม่ เนื่องจาก{reason}.",
            "ให้รอจนกว่าข้อมูลสำคัญจะกลับมาใช้งานได้และระบบประเมินแผนใหม่",
            f"แผนนี้มีผลถึง {decision.expires_at_ict}",
        ]
        return sanitize_customer_card("\n".join(lines), card="trade")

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
    conditions = [str(x).strip() for x in list(s.get("conditions") or [])[:4] if str(x).strip()]
    condition_text = " จากนั้น ".join(conditions) if conditions else "รอให้ราคาแสดงสัญญาณยืนยันตามแผน"

    direction = str(s.get("direction") or "NONE").upper()
    order_type = str(s.get("order_type") or "").upper().replace("_", " ").strip()
    if decision.action == "BUY":
        order_label = "BUY NOW"
    elif decision.action == "SELL":
        order_label = "SELL NOW"
    elif order_type in {"BUY LIMIT", "BUY STOP", "SELL LIMIT", "SELL STOP"}:
        order_label = order_type
    else:
        order_label = "WAIT"

    entry = s.get("entry_price")
    stop = s.get("sl")
    targets = [s.get(f"tp{idx}") for idx in range(1, 6)]
    plan_complete = bool(s.get("plan_complete"))
    if plan_complete:
        plan_lines = level_lines("ระดับแผนหลัก", direction if direction in {"BUY", "SELL"} else "WAIT", entry, stop, targets)
        if s.get("max_chase") is not None:
            plan_lines.append(f"• ไม่ไล่ราคาเมื่อเกิน <b>{_fmt(s.get('max_chase'))}</b>")
    else:
        plan_lines = [
            "ระดับ Entry / SL / TP ยังไม่ครบจากข้อมูลที่ยืนยันได้",
            "จึงยังไม่ควรนำไปตั้งคำสั่งล่วงหน้า",
        ]

    alternative = decision.contingency_plan or decision.alternative_scenario or {}
    alternative_lines: list[str] = []
    alternative_direction = str(alternative.get("direction") or "NONE").upper()
    has_contingency_contract = bool(
        alternative
        and (
            "is_ready" in alternative
            or alternative_direction in {"BUY", "SELL"}
        )
    )
    if has_contingency_contract:
        alt_side = alternative_direction
        alt_type = str(alternative.get("order_type") or "").replace("_", " ").strip()
        alt_route = str(alternative.get("route") or "").strip()
        alt_label = alt_type or (alt_side if alt_side in {"BUY", "SELL"} else "CONTINGENCY")
        route_suffix = f" · {alt_route}" if alt_route else ""
        alternative_lines = [
            f"<b>แผนทางเลือก — {alt_label}{route_suffix} (Contingency Only)</b>",
            "ใช้ได้ต่อเมื่อแผนหลักถูกยกเลิกเท่านั้น ไม่ใช่คำสั่งเปิดสองฝั่งพร้อมกัน",
        ]
        if bool(alternative.get("is_ready")) and alt_side in {"BUY", "SELL"}:
            alt_targets = [alternative.get(f"tp{idx}") for idx in range(1, 6)]
            alternative_lines.extend(level_lines(
                "ระดับแผนทางเลือก",
                alt_side,
                alternative.get("entry_price"),
                alternative.get("sl"),
                alt_targets,
            ))
        else:
            alternative_lines.append("ระดับเข้าและจุดออกยังไม่ครบ จึงยังไม่เปิดใช้แผนนี้")
        alt_conditions = [
            str(x).strip()
            for x in list(alternative.get("conditions") or [])[:3]
            if str(x).strip()
        ]
        if alt_conditions and bool(alternative.get("is_ready")):
            alternative_lines.append("<b>เงื่อนไขเปิดใช้:</b> " + " จากนั้น ".join(alt_conditions))

    watch = list(failure.get("watch_levels") or [])[:2]
    watch_text = " และ ".join(_fmt(x) for x in watch) if watch else "ระดับที่ระบุในแผนหลัก"
    failure_text = (
        f"{failure.get('trigger_text') or 'หากเงื่อนไขหลักไม่เกิดขึ้น'} "
        f"{failure.get('outcome_action') or 'ให้ยกเลิกแผนและประเมินใหม่'}"
    )
    price_basis_note = (
        "ระดับ Entry, SL และ TP ใช้ CFD-equivalent basis; เส้นบนกราฟเป็น Spot reference สำหรับแสดงผล ไม่ใช่ราคา execution ของโบรกเกอร์"
        if decision.price_reference else ""
    )

    header_group = "\n".join([
        f"🎯 <b>XAUUSD TRADE PLAN — {decision.as_of_ict} น.</b>",
        *reference_lines,
        f"<b>สถานะ:</b> {status_label} · <b>แผนหลัก — {order_label}</b>",
        f"<b>เงื่อนไขเข้า:</b> {condition_text} ครบแล้วเท่านั้น",
    ])
    groups = [header_group, "\n".join(plan_lines)]
    if alternative_lines:
        groups.append("\n".join(alternative_lines))
    groups.extend([
        f"<b>เงื่อนไขยกเลิก:</b> {failure_text}. ระดับที่ควรติดตามคือ {watch_text}.",
        (
            "เมื่อเปิดสถานะให้ตั้ง Stop Loss ทันที และเมื่อถึงเป้าหมายแรกให้เลื่อน "
            "Stop Loss ตามกฎของระบบ; หากข้อมูลสำคัญเป็น STALE หรือ INVALID "
            "จะไม่เปิดสถานะใหม่"
        ),
        price_basis_note,
        f"แผนนี้มีผลถึง {decision.expires_at_ict}",
    ])
    return sanitize_customer_card(
        "\n\n".join(group for group in groups if group.strip()),
        card="trade",
    )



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
