"""Unified customer decision architecture.

One deterministic DecisionObject is the source of truth for the customer-facing
Market Analysis and Trade Plan cards. Renderers never re-interpret market data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import html
from datetime import datetime, timezone
from typing import Any
import os
import re

from src.market_state import desk_note_schedule, _validated_option_walls
from src.desk_voice import playbook_routes, render_desk_note, render_news, render_playbook, voice_inputs
from src.customer_news import select_customer_news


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
    voice: dict[str, Any] = field(default_factory=dict)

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
    if (parsed.get("price_conversion") or {}).get("basis_aligned") is not True:
        return None, None
    call, put, _call_source, _put_source = _validated_option_walls(
        parsed,
        cfd=cfd,
        future=fut,
        call_wall=call_wall,
        put_wall=put_wall,
    )
    return call, put


def _validated_walls(
    parsed: dict[str, Any],
    cfd: float | None,
    fut: float | None,
    gamma: dict[str, Any],
) -> tuple[float | None, float | None, bool]:
    if (parsed.get("price_conversion") or {}).get("basis_aligned") is not True:
        return None, None, False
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
    if (state.get("price_conversion") or {}).get("basis_aligned") is False:
        return None, None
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


def _directional_bias(value: Any) -> str | None:
    """Normalize explicit direction labels without inferring intent from prose."""
    text = str(value or "").strip().upper().replace("-", "_").replace(" ", "_")
    if text.startswith(("BULLISH", "BULL", "LONG", "BUY", "UP")):
        return "BULLISH"
    if text.startswith(("BEARISH", "BEAR", "SHORT", "SELL", "DOWN")):
        return "BEARISH"
    return None


def _confidence_evidence(
    action: str,
    state: dict[str, Any],
    execution: dict[str, Any],
) -> dict[str, Any]:
    """Count only directionally aligned, independently observed confluence."""
    expected_bias = {"BUY": "BULLISH", "SELL": "BEARISH"}.get(
        str(action or "").upper()
    )
    if expected_bias is None:
        return {
            "expected_bias": None,
            "structural_aligned": False,
            "liquidity_aligned": False,
            "technical_aligned": False,
            "technical_aligned_timeframes": [],
            "technical_opposed_timeframes": [],
            "primary_setup_aligned": False,
            "confluence_count": 0,
        }

    decision = state.get("decision") or {}
    structural_bias = _directional_bias(decision.get("structural_bias"))
    structural_aligned = structural_bias == expected_bias

    primary = _primary_setup(execution, state)
    setup_direction = _directional_bias(
        primary.get("side")
        or primary.get("direction")
        or primary.get("order_type")
    )
    primary_setup_aligned = (
        not setup_direction or setup_direction == expected_bias
    )

    expected_sweep = (
        "SELL_SIDE_SWEEP" if expected_bias == "BULLISH"
        else "BUY_SIDE_SWEEP"
    )
    expected_sweep_side = "LONG" if expected_bias == "BULLISH" else "SHORT"
    liquidity = state.get("liquidity") or {}
    latest_sweep = liquidity.get("latest_preferred_sweep") or {}
    sweep_event = str(latest_sweep.get("event") or "").upper()
    sweep_side = str(latest_sweep.get("side") or "").upper()
    sweep_timeframe = str(
        latest_sweep.get("timeframe") or latest_sweep.get("tf") or ""
    ).lower()
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    liquidity_aligned = (
        str(liquidity.get("gate") or "").upper() == "SWEEP_DETECTED"
        and preferred_event == expected_sweep
        and sweep_event == expected_sweep
        and sweep_side == expected_sweep_side
        and sweep_timeframe in {"m1", "m5", "m15"}
    )

    technical = state.get("technical") or state.get("technical_summary") or {}
    timeframes = technical.get("timeframes") if isinstance(technical, dict) else None
    if not isinstance(timeframes, dict):
        timeframes = technical
    aligned_timeframes: list[str] = []
    opposed_timeframes: list[str] = []
    for timeframe in ("h4", "h1", "m15", "m5"):
        frame = timeframes.get(timeframe) or {}
        trend = frame.get("trend") if isinstance(frame, dict) else frame
        frame_bias = _directional_bias(trend)
        if frame_bias == expected_bias:
            aligned_timeframes.append(timeframe)
        elif frame_bias is not None:
            opposed_timeframes.append(timeframe)
    technical_aligned = (
        len(aligned_timeframes) >= 2
        and len(aligned_timeframes) > len(opposed_timeframes)
    )

    # market_psychology.directional_vote is deliberately not counted here:
    # its current producer marks this vote as non-independent. Do not add it
    # as another point until a separately validated evidence contract exists.
    confluence_count = sum((
        structural_aligned,
        liquidity_aligned,
        technical_aligned,
    ))
    return {
        "expected_bias": expected_bias,
        "structural_aligned": structural_aligned,
        "liquidity_aligned": liquidity_aligned,
        "technical_aligned": technical_aligned,
        "technical_aligned_timeframes": aligned_timeframes,
        "technical_opposed_timeframes": opposed_timeframes,
        "primary_setup_aligned": primary_setup_aligned,
        "confluence_count": confluence_count,
    }


def _has_valid_oos_calibration(state: dict[str, Any]) -> bool:
    calibration = state.get("confidence_calibration") or {}
    if not isinstance(calibration, dict):
        return False
    try:
        samples = int(calibration.get("sample_count"))
        win_rate = float(calibration.get("win_rate"))
        brier = float(calibration.get("brier_score"))
    except (TypeError, ValueError, OverflowError):
        return False
    return (
        str(calibration.get("status") or "").upper() == "VALIDATED_OOS"
        and calibration.get("out_of_sample") is True
        and calibration.get("leakage_checked") is True
        and samples >= 50
        and 0.55 <= win_rate <= 1.0
        and 0.0 <= brier <= 0.22
    )


def _confidence(
    action: str,
    truth: str,
    state: dict[str, Any],
    execution: dict[str, Any],
    price_reference_quality: str = "FRESH",
) -> str:
    if (
        action not in {"BUY", "SELL"}
        or truth != "FRESH"
        or str(price_reference_quality or "").upper()
        in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"}
    ):
        return "LOW"

    audit = str(
        ((state.get("analysis_audit") or {}).get("status") or "")
    ).upper()
    if audit not in {"", "PASS", "OK"}:
        return "LOW"

    evidence = _confidence_evidence(action, state, execution)
    if (
        not evidence["structural_aligned"]
        or not evidence["primary_setup_aligned"]
    ):
        return "LOW"

    confluence = evidence["confluence_count"]
    if confluence >= 3 and _has_valid_oos_calibration(state):
        return "HIGH"
    if confluence >= 2 or (execution.get("primary_setup") and confluence >= 1):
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
        "plan_complete": (
            direction in {"BUY", "SELL"}
            and entry is not None
            and stop is not None
            and (
                stop < entry if direction == "BUY"
                else stop > entry
            )
            and bool(targets)
            and len(set(targets)) == len(targets)
            and all(
                target > entry if direction == "BUY" else target < entry
                for target in targets
            )
            and all(
                targets[index] < targets[index + 1]
                if direction == "BUY"
                else targets[index] > targets[index + 1]
                for index in range(len(targets) - 1)
            )
        ),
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
    selection = select_customer_news(parsed, limit=5)
    status = str(selection.get("status") or "UNKNOWN").upper()
    pipeline_status = str(selection.get("pipeline_status") or "UNKNOWN").upper()
    items = []
    for item in selection.get("items") or []:
        headline = str(item.get("headline") or item.get("title") or "").strip()
        if not headline:
            continue
        actual = item.get("actual")
        forecast = item.get("forecast")
        previous = item.get("previous")
        actual_forecast = ""
        if actual not in (None, "") and forecast not in (None, ""):
            actual_forecast = f"Actual {actual} เทียบ Forecast {forecast}"
            if previous not in (None, ""):
                actual_forecast += f" · Previous {previous}"
        elif forecast not in (None, ""):
            actual_forecast = f"Forecast {forecast}"
            if previous not in (None, ""):
                actual_forecast += f" · Previous {previous}"
        items.append({
            "headline": headline,
            "source": item.get("source"),
            "published_at": item.get("published_at"),
            "event_time": item.get("event_time"),
            "event_phase": item.get("event_phase") or item.get("phase"),
            "impact": str(item.get("impact_tier") or "MEDIUM").upper(),
            "gold_bias": item.get("gold_bias"),
            "gold_channel": item.get("gold_channel"),
            "surprise": item.get("surprise"),
            "actual_forecast": actual_forecast,
        })

    cross = bool(
        (state.get("multi_domain") or {}).get("cross_market_conflict")
        or state.get("cross_market_conflict")
    )
    incomplete = status in {"PARTIAL", "FAILED", "UNKNOWN"} or pipeline_status != "OK"
    if items:
        summary = (
            f"พบข่าวหรือเหตุการณ์ที่ผ่านเกณฑ์ freshness {len(items)} รายการ "
            "โดยแยกเวลาประกาศออกจากเวลาเผยแพร่"
        )
        if incomplete:
            summary += " แต่สถานะ feed/ขั้นตอนประมวลผลยังไม่สมบูรณ์ จึงอาจมีรายการตกหล่น"
    elif status == "NO_NEWS" and pipeline_status == "OK":
        summary = "ตรวจสอบ feed สำเร็จแล้ว และไม่พบข่าวหรือเหตุการณ์ USD/Gold ที่ผ่านเกณฑ์"
    elif incomplete:
        summary = "ยังยืนยันไม่ได้ว่าไม่มีข่าว เพราะ feed หรือขั้นตอนประมวลผลไม่ครบ/ไม่ทราบสถานะ"
    else:
        summary = "ไม่พบข่าวระดับกลางขึ้นไปในช่วงเวลาที่ตรวจสอบ"

    if cross:
        summary += " และข้อมูลตลาดเกี่ยวเนื่องยังขัดกัน"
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

    return {
        "has_new_catalyst": bool(items),
        "cross_market_conflict": cross,
        "summary": summary,
        "items": items,
        "observed_date_ict": observed_date,
        "news_status": status,
        "news_pipeline_status": pipeline_status,
    }

def build_decision_object(parsed: dict[str, Any], ai_result: dict[str, Any] | None = None) -> DecisionObject:
    ai_result = ai_result or {}
    raw = parsed.get("raw_series") or {}
    snapshot = parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot")
    refresh_result = ai_result.get("price_refresh") or raw.get("late_price_refresh") or {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    price_reference = dict(snapshot)
    if not price_reference and _n(parsed.get("market_price")) is not None:
        price_reference = {
            "price": _n(parsed.get("market_price")),
            "symbol": parsed.get("price_symbol") or "XAU/USD",
            "source": parsed.get("price_source") or "twelve_data",
            "market_timestamp": parsed.get("price_timestamp"),
            "quality_status": "FRESH" if str((parsed.get("price_source_status") or {}).get("status") or "").upper() == "LIVE" else "STALE",
            "price_role": "SOLE_DECISION_PRICE_NOT_BROKER_EXECUTION_QUOTE",
        }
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

    cfd = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))
    fut = _n(parsed.get("options_reference_price") or parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol")) or _n((state.get("volatility") or {}).get("iv"))
    dte = _n(parsed.get("dte"))

    gamma = state.get("gamma") or state.get("gex") or {}
    net_gex = _n(gamma.get("net_gex"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    call_wall, put_wall, walls_combined = _validated_walls(parsed, cfd, fut, gamma)
    low, high = (
        _range_from_state(state, cfd)
        if (parsed.get("price_conversion") or {}).get("basis_aligned") is True
        else (None, None)
    )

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
    if str(gamma.get("options_level_basis") or "").startswith("UNALIGNED"):
        raw_call_wall = _n(gamma.get("call_wall_options_basis"))
        raw_put_wall = _n(gamma.get("put_wall_options_basis"))
        native_wall_text = " · ".join(
            item for item in (
                f"Call Wall {_fmt(raw_call_wall)}" if raw_call_wall is not None else "",
                f"Put Wall {_fmt(raw_put_wall)}" if raw_put_wall is not None else "",
            ) if item
        )
        if native_wall_text:
            option_summary += (". " if option_summary else "") + (
                f"{native_wall_text} ใน Options/Futures strike basis; ยังไม่ overlay กับ Twelve Data Spot"
            )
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
    basis_aligned = (parsed.get("price_conversion") or {}).get("basis_aligned") is True
    for row in nearby_rows if isinstance(nearby_rows, list) else []:
        if not basis_aligned or not isinstance(row, dict) or cfd is None or fut is None:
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
    runtime_sources = (raw.get("runtime_quality") or {}).get("source_freshness") or {}
    price_health = str(runtime_sources.get("PRICE") or price_reference_quality or truth).upper()
    ohlc_health = str(runtime_sources.get("OHLC") or "UNKNOWN").upper()
    oi_health = str(runtime_sources.get("OPTIONS_OI") or "UNKNOWN").upper()
    gex_health = str(runtime_sources.get("OPTIONS_GEX") or "UNKNOWN").upper()
    source_freshness["price"] = price_health
    source_freshness["ohlc"] = ohlc_health
    source_freshness["options_oi"] = oi_health
    source_freshness["options_gex"] = gex_health
    source_freshness["options"] = (
        "FRESH" if oi_health in {"AVAILABLE", "LIVE", "FRESH"} and gex_health in {"AVAILABLE", "LIVE", "FRESH"}
        else "STALE" if "STALE" in {oi_health, gex_health}
        else "PARTIAL"
    )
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
            "call_wall_options_basis": gamma.get("call_wall_options_basis"),
            "put_wall_options_basis": gamma.get("put_wall_options_basis"),
            "gamma_flip_options_basis": gamma.get("gamma_flip_options_basis"),
            "wall_price_basis": gamma.get("options_level_basis"),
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
        voice={**voice_inputs(parsed, state), "routes": playbook_routes(execution), "block": execution.get("red_team_block")},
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
        # Analysis is explanatory prose, never an execution surface. Drop any
        # paragraph that contains an order field, trigger or directional order
        # instruction instead of leaving a misleading fragment behind.
        forbidden = re.compile(
            r"(?i)(?:\bENTRY\b|\bSL\s*:|\bSTOP\s*LOSS\b|"
            r"\bTP[1-5]\s*:|\bTAKE\s*PROFIT\b|\bTRIGGER\b|"
            r"\b(?:BUY|SELL)\s+(?:STOP|LIMIT|NOW)\b|"
            r"\bORDER\s*TYPE\b|(?:เปิด|ส่ง)\s*คำสั่ง(?:ซื้อ|ขาย)|จุดเข้า\s*[:：])"
        )
        out = "\n\n".join(
            paragraph
            for paragraph in re.split(r"\n\s*\n", out)
            if paragraph.strip() and not forbidden.search(paragraph)
        )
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
    raw_timestamp = price_reference.get("market_timestamp")
    raw_received_at = price_reference.get("received_at")
    timestamp = _observed_ict(raw_timestamp)
    received_at = _observed_ict(raw_received_at)
    timestamp_label = timestamp if timestamp != "--:--" else "ไม่ระบุเวลา"
    received_label = received_at if received_at != "--:--" else "ไม่ระบุเวลา"
    raw_snapshot_id = str(price_reference.get("snapshot_id") or "").strip()
    snapshot_id = raw_snapshot_id[:12] if raw_snapshot_id else "UNAVAILABLE"
    quality = str(price_reference.get("quality_status") or "UNKNOWN").upper()
    if quality == "FRESH" and price is not None:
        return []
    price_label = _fmt(price) if price is not None else "unavailable"
    lines = [
        f"ราคาอ้างอิง {symbol}: {price_label} · {source} · ตลาด {timestamp_label} ICT · {quality}",
        f"รับข้อมูล {received_label} ICT · Snapshot: {snapshot_id} · Spot reference — not Exness XAUUSDm execution price",
    ]
    if quality in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"}:
        if active_trade:
            lines.append("Spot reference ไม่สดหรือยืนยันไม่ได้ — ค่าราคาอ้างอิงอาจเปลี่ยนแปลง แต่สถานะที่เปิดอยู่ยังคงอิงข้อมูลสถานะเดิม")
        else:
            lines.append("ราคาอ้างอิงไม่สดหรือยืนยันไม่ได้ — ภาพราคาปัจจุบันอาจเปลี่ยนแปลง จึงต้องประเมินข้อมูลใหม่เมื่อได้รับราคาอ้างอิงที่ตรวจสอบได้")
    return lines

def render_market_analysis_card(decision: DecisionObject, *, allow_brief: bool = False) -> str:
    """Render one desk-style analysis card shared by Telegram and Discord."""
    if allow_brief and brief_style():
        from src.brief_card import render_telegram_brief
        return render_telegram_brief(decision)
    # OI_CARD_STYLE=classic restores the previous long report.
    if os.environ.get("OI_CARD_STYLE", "desk").strip().lower() != "classic":
        price_lines = _price_reference_lines(decision.price_reference)
        note = "\n\n".join(x for x in (render_desk_note(decision), "\n".join(price_lines)) if x)
        # News is appended after sanitising: an English headline must not
        # trip the execution-word filter and drop the block.
        return sanitize_customer_card(note, card="analysis") + "\n\n" + render_news(decision)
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

    if decision.data_truth in {"STALE", "INVALID", "PARTIAL"}:
        strategy_text = (
            "<b>ข้อจำกัดของหลักฐาน:</b> ข้อมูลบางส่วนไม่สดหรือไม่ครบ "
            "จึงยังสรุปทิศทางได้ไม่เต็มที่ และไม่ควรใช้ข้อมูลชุดนี้ประกอบการเปิดสถานะใหม่"
        )
    elif decision.action == "WAIT":
        strategy_text = (
            "<b>การตีความ:</b> หลักฐานหลายด้านยังไม่สอดคล้องกันพอ "
            "ภาพราคาจึงควรอ่านร่วมกับปฏิกิริยาที่ขอบกรอบ ไม่ใช่ใช้ OI เพียงค่าเดียว"
        )
    else:
        strategy_text = (
            "<b>การตีความ:</b> โครงสร้างราคาและอนุพันธ์สอดคล้องกันมากขึ้น "
            "แต่ยังต้องพิจารณาความสดของข้อมูลและความเสี่ยงประกอบเสมอ"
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
        "<b>OI BOT:</b>",
        f"📊 <b>XAUUSD MARKET ANALYSIS — {decision.as_of_ict} น.</b>",
        f"<b>สถานะตลาด:</b> {decision.market_state} · <b>คุณภาพข้อมูล:</b> {decision.data_truth}",
        f"<b>CFD:</b> {_fmt(cfd)} | <b>Futures:</b> {_fmt(fut)} | <b>Basis:</b> {_signed(basis)}",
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


def _validated_ticket(
    scenario: dict[str, Any] | None,
    *,
    require_explicit_ready: bool = False,
    require_five_targets: bool = False,
    allow_active_stop: bool = False,
) -> dict[str, Any] | None:
    """Validate ticket geometry independently of presentation flags."""
    item = scenario if isinstance(scenario, dict) else {}
    if require_explicit_ready and item.get("is_ready") is not True:
        return None
    if item.get("plan_complete") is not True and not require_explicit_ready:
        return None

    side = str(item.get("direction") or "").strip().upper()
    order_type = str(item.get("order_type") or "").strip().upper().replace(" ", "_")
    if side not in {"BUY", "SELL"}:
        return None
    allowed_types = {"BUY_LIMIT", "BUY_STOP"} if side == "BUY" else {"SELL_LIMIT", "SELL_STOP"}
    if order_type not in allowed_types:
        return None

    entry = _n(item.get("entry_price", item.get("entry")))
    stop = _n(item.get("sl", item.get("stop")))
    if entry is None or stop is None:
        return None
    if not allow_active_stop and ((side == "BUY" and stop >= entry) or (side == "SELL" and stop <= entry)):
        return None

    raw_targets = [
        item.get(f"tp{index}")
        for index in range(1, 6)
    ]
    if not any(value is not None for value in raw_targets):
        raw_targets = list(item.get("targets") or [])[:5]
    targets: list[float] = []
    seen_gap = False
    for value in raw_targets[:5]:
        number = _n(value)
        if number is None:
            if targets:
                seen_gap = True
            continue
        if seen_gap:
            return None
        targets.append(number)

    if require_five_targets and len(targets) != 5:
        return None
    if not targets or len(set(targets)) != len(targets):
        return None
    if any(
        (target <= entry if side == "BUY" else target >= entry)
        for target in targets
    ):
        return None
    if any(
        (targets[index] >= targets[index + 1] if side == "BUY"
         else targets[index] <= targets[index + 1])
        for index in range(len(targets) - 1)
    ):
        return None

    return {
        "side": side,
        "order_type": order_type,
        "entry": entry,
        "sl": stop,
        "targets": targets,
    }


def _ticket_lines(
    ticket: dict[str, Any],
    *,
    role: str,
    issued_at: str,
    expires_at: str,
) -> list[str]:
    lines = [
        f"<b>{role}</b>",
        f"Side: {ticket['side']}",
        f"Order type: {ticket['order_type']}",
        f"Entry: {_fmt(ticket['entry'])}",
        f"SL: {_fmt(ticket['sl'])}",
    ]
    lines.extend(
        f"TP{index}: {_fmt(target)}"
        for index, target in enumerate(ticket["targets"], 1)
    )
    lines.extend([
        f"Issued: {issued_at} ICT",
        f"Expires: {expires_at} ICT",
    ])
    return lines


def _render_status_only_trade_card(
    decision: DecisionObject,
    *,
    status: str,
    reason: str,
    note: str,
) -> str:
    """Always render a visible, fail-closed status when no validated ticket exists."""
    lines = [
        f"🎯 <b>XAUUSD TRADE PLAN — {decision.as_of_ict} น.</b>",
        f"<b>สถานะ:</b> {html.escape(status, quote=False)}",
        f"<b>คำสั่งใหม่:</b> ไม่มี",
        html.escape(note, quote=False),
    ]
    if reason:
        lines.append(f"<b>เหตุผล:</b> {html.escape(reason, quote=False)}")
    return sanitize_customer_card("\n".join(lines), card="trade")


def brief_style() -> bool:
    return os.environ.get("OI_CARD_STYLE", "desk").strip().lower() == "brief"


def render_trade_plan_card(decision: DecisionObject) -> str:
    """Ticket or status card, followed by the conditional playbook."""
    card = _render_ticket_card(decision)
    if os.environ.get("OI_CARD_STYLE", "desk").strip().lower() == "classic":
        return card
    playbook = render_playbook(decision)
    return f"{card}\n\n{playbook}" if playbook else card


def _render_ticket_card(decision: DecisionObject) -> str:
    """Render a validated ticket or an explicit fail-closed status card."""
    active_status = str(decision.active_trade.get("status") or "").upper()
    has_active = active_status in {"RUNNING", "TP1_SECURED", "TRAILING"}
    if has_active:
        active = decision.active_trade
        outcome = active.get("outcome_snapshot") or {}
        active_order = outcome.get("active_order") or {}
        active_direction = str(active.get("side") or "").upper()
        active_side = (
            "BUY" if active_direction.startswith("LONG")
            else "SELL" if active_direction.startswith("SHORT")
            else ""
        )
        active_ticket = {
            "direction": active_side,
            "order_type": active.get("order_type") or active_order.get("order_type") or outcome.get("order_type"),
            "entry_price": active.get("entry"),
            "sl": active.get("active_stop") or active_order.get("active_stop") or active_order.get("original_stop"),
            "targets": list(active.get("targets") or [])[:5],
            "plan_complete": True,
        }
        ticket = _validated_ticket(
            active_ticket,
            require_five_targets=True,
            allow_active_stop=True,
        )
        if ticket is None:
            return _render_status_only_trade_card(
                decision,
                status="ACTIVE POSITION — MANAGEMENT DATA INCOMPLETE",
                reason=decision.no_trade_reason or "ข้อมูลสถานะออเดอร์เดิมไม่ครบหรือไม่ผ่าน validation",
                note="พบสถานะออเดอร์เดิม แต่ระบบยืนยันข้อมูลสำหรับจัดการสถานะไม่ได้ จึงไม่สร้างหรือแก้ไขคำสั่งจากข้อมูลที่ไม่ครบ",
            )
        blocks = [
            f"🎯 <b>XAUUSD TRADE TICKET — {decision.as_of_ict} น.</b>",
            *_ticket_lines(
                ticket,
                role="ACTIVE POSITION",
                issued_at=decision.as_of_ict,
                expires_at=decision.expires_at_ict,
            ),
        ]
        return sanitize_customer_card("\n".join(blocks), card="trade")

    if decision.data_truth != "FRESH":
        truth_reason = {
            "INVALID": "ข้อมูลสำคัญไม่ผ่าน validation",
            "STALE": "ข้อมูลอ้างอิงไม่สดพอสำหรับการเปิดสถานะใหม่",
            "PARTIAL": "ข้อมูลบางส่วนไม่ครบหรือไม่สด",
        }.get(decision.data_truth, "ข้อมูลไม่ผ่านเกณฑ์คุณภาพ")
        return _render_status_only_trade_card(
            decision,
            status=f"NO TRADE — DATA {decision.data_truth}",
            reason=decision.no_trade_reason or truth_reason,
            note="ระบบปิดกั้นคำสั่งใหม่ และไม่แสดง Entry / SL / TP จากข้อมูลที่ไม่ผ่านเกณฑ์",
        )

    price_quality = str(decision.price_reference.get("quality_status") or "").upper()
    if price_quality in {"STALE", "INVALID", "MOVED_AFTER_ANALYSIS", "UNKNOWN"}:
        price_status = {
            "STALE": "NO TRADE — PRICE REFERENCE STALE",
            "INVALID": "NO TRADE — PRICE REFERENCE INVALID",
            "MOVED_AFTER_ANALYSIS": "NO TRADE — PRICE REVALIDATION REQUIRED",
            "UNKNOWN": "NO TRADE — PRICE REFERENCE UNKNOWN",
        }[price_quality]
        return _render_status_only_trade_card(
            decision,
            status=price_status,
            reason=decision.no_trade_reason or "ราคาอ้างอิง Spot ไม่ผ่าน freshness gate",
            note="ระบบไม่อนุญาตคำสั่งใหม่จนกว่าราคาอ้างอิงจะผ่านการตรวจสอบ และไม่แสดง Entry / SL / TP",
        )

    if decision.action == "NO TRADE":
        return _render_status_only_trade_card(
            decision,
            status="NO TRADE",
            reason=decision.no_trade_reason or "แผนหลักไม่ผ่านเงื่อนไขของระบบ",
            note="ไม่มีคำสั่งใหม่ในรอบนี้ และไม่มีการเผยแพร่ระดับ Entry / SL / TP",
        )

    primary = _validated_ticket(
        decision.primary_scenario,
        require_five_targets=True,
    )
    if primary is None:
        if decision.action == "WAIT":
            status = "WAIT — NO VALIDATED TICKET"
            reason = decision.no_trade_reason or "ยังไม่มีแผนที่ผ่าน validation ครบถ้วนสำหรับเผยแพร่"
        else:
            status = "NO TRADE — TICKET VALIDATION FAILED"
            reason = decision.no_trade_reason or "แผนไม่ผ่านการตรวจสอบ Entry, Stop และเป้าหมายครบ 5 ระดับ"
        return _render_status_only_trade_card(
            decision,
            status=status,
            reason=reason,
            note="ไม่มีคำสั่งใหม่ในรอบนี้ ระบบไม่สร้าง Entry / SL / TP ทดแทนระดับที่ไม่ผ่าน validation",
        )

    blocks = [
        f"🎯 <b>XAUUSD TRADE TICKET — {decision.as_of_ict} น.</b>",
        *_ticket_lines(
            primary,
            role="PRIMARY",
            issued_at=decision.as_of_ict,
            expires_at=decision.expires_at_ict,
        ),
    ]

    backup_source = decision.contingency_plan or decision.alternative_scenario or {}
    backup = _validated_ticket(
        backup_source,
        require_explicit_ready=True,
        require_five_targets=True,
    )
    if backup is not None:
        blocks.extend([
            "",
            *_ticket_lines(
                backup,
                role="BACKUP — CONTINGENCY ONLY",
                issued_at=decision.as_of_ict,
                expires_at=decision.expires_at_ict,
            ),
        ])
    return sanitize_customer_card("\n".join(blocks), card="trade")


__all__ = [
    "DecisionObject",
    "build_decision_object",
    "render_market_analysis_card",
    "render_trade_plan_card",
    "sanitize_customer_card",
]
