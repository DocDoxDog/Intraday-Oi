"""Production Market Analyst V4 renderer.

The V4 path keeps deterministic market/scenario facts separate from narrative.
It never treats Gamma/OI as participant inventory and never grants execution
permission from the LLM or the scenario renderer.
"""
from __future__ import annotations

import os

from dataclasses import replace
from html import escape
from typing import Any

from src.analyst_scenario_engine import build_market_scenarios
from src.decision_object import (
    DecisionObject,
    render_market_analysis_card,
    render_trade_plan_card,
    sanitize_customer_card,
)

ANALYST_VERSION = "market-analyst-v5-unified-story"
RENDERER_VERSION = "telegram-unified-market-story-v5"


def _customer_story_has_required_coverage(story: str, parsed: dict[str, Any]) -> bool:
    """Reject overly thin LLM prose when enriched market evidence is available."""
    raw = parsed.get("raw_series") or {}
    psychology = raw.get("market_psychology") or {}
    if not psychology:
        return True

    body = str(story or "").strip()
    if len(body) < 420:
        return False

    state = raw.get("market_state") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}
    flow = state.get("flow") or {}
    gamma = state.get("gamma") or {}
    volatility = state.get("volatility") or {}
    liquidity = state.get("liquidity") or {}
    lower = body.lower()

    required: list[tuple[str, ...]] = []
    for tf in ("h4", "h1", "m15", "m5"):
        if (technical.get(tf) or {}).get("trend"):
            required.append((tf,))

    if any(
        flow.get(key) is not None
        for key in ("oi_change_put", "oi_change_call", "delta_oi_put", "delta_oi_call")
    ):
        required.append(("oi", "open interest", "ออปชัน"))

    if gamma.get("net_gex") is not None:
        required.append(("gamma", "แกมมา"))

    if volatility.get("iv") is not None or parsed.get("vol") is not None:
        required.append(("iv", "ความผันผวน"))

    if liquidity.get("gate") in {"WAITING", "SWEEP_PENDING"}:
        required.append(("สภาพคล่อง", "กวาด", "sweep"))

    if psychology.get("squeeze"):
        required.append(("squeeze", "บีบตัว"))

    return all(any(token in lower for token in alternatives) for alternatives in required)


def _deterministic_customer_story(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Build a source-bound integrated fallback without domain headings."""
    try:
        from src.customer_narrative_writer import build_human_article

        article = build_human_article(parsed, narrative, ai_result)
    except Exception:
        return ""

    section_titles = {
        "โครงสร้างราคาและโมเมนตัม",
        "มุมมองออปชันและสถานะคงค้าง (OI)",
        "Gamma / IV / Liquidity",
        "กลยุทธ์",
    }
    paragraphs = []
    for block in str(article or "").split("\n\n"):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if lines and lines[0] in section_titles:
            lines = lines[1:]
        paragraph = " ".join(lines).strip()
        if paragraph:
            paragraphs.append(paragraph)
    return "\n\n".join(paragraphs)


def _n(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    number = _n(value)
    return f"{number:,.2f}" if number is not None else "UNKNOWN"


def _safe(value: Any, default: str = "ยังไม่มีข้อมูล") -> str:
    text = str(value or "").strip()
    return escape(text) if text else default


def _state(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    state = ai_result.get("market_state") or raw.get("market_state") or {}
    state = dict(state) if isinstance(state, dict) else {}
    market_map = state.get("market_map") or ai_result.get("market_map") or {}
    state["market_map"] = dict(market_map) if isinstance(market_map, dict) else {}

    price = state.get("price") or {}
    state["price"] = dict(price) if isinstance(price, dict) else {}
    state["price"].setdefault("cfd", _n(parsed.get("cfd_price")))

    technical = state.get("technical") or {}
    if not technical:
        technical = (
            (parsed.get("technical_context") or {}).get("timeframes") or {}
        )
    state["technical"] = dict(technical) if isinstance(technical, dict) else {}
    return state


def build_v4_scenarios(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
) -> dict[str, Any]:
    """Build V4 LONG/SHORT scenarios and apply the independent risk gate."""
    state = _state(parsed, ai_result)
    result = build_market_scenarios(state)

    reference_quality = str(
        (decision.price_reference or {}).get("quality_status") or "FRESH"
    ).upper()
    price_reference_ok = (
        not decision.price_reference or reference_quality == "FRESH"
    )
    source_quality_ok = decision.data_truth == "FRESH" and price_reference_ok

    execution = (
        (parsed.get("raw_series") or {}).get("canonical_execution_plan")
        or ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    )
    permission = str(
        execution.get("trade_permission")
        or ((execution.get("primary_setup") or {}).get("trade_permission") or "")
    ).upper()
    risk_status = str(
        execution.get("risk_status")
        or execution.get("risk_gate")
        or ((execution.get("primary_setup") or {}).get("risk_status") or "")
    ).upper()
    risk_blocked = risk_status in {"BLOCKED", "FAIL", "REJECTED"} or permission in {
        "BLOCK", "BLOCKED", "WAIT", "WAIT_NO_ZONE", "WAIT_CONFIRMATION",
        "NO_TRADE", "REJECTED",
    }

    for key, side in (("long", "BUY"), ("short", "SELL")):
        scenario = result.get("scenarios", {}).get(key) or {}
        side_action = decision.action == side
        scenario_confirmed = scenario.get("status") == "CONFIRMED"
        targets_ready = bool(scenario.get("execution_eligible"))
        allowed = (
            source_quality_ok
            and side_action
            and scenario_confirmed
            and targets_ready
            and not risk_blocked
        )
        scenario["risk_gate"] = {
            "source_quality_ok": source_quality_ok,
            "decision_action_matches": side_action,
            "scenario_confirmed": scenario_confirmed,
            "execution_targets_pass_rr": targets_ready,
            "execution_risk_not_blocked": not risk_blocked,
            "entry_permitted": allowed,
            "reason": (
                "ALL_GATES_PASSED" if allowed else
                "DATA_OR_PRICE_REFERENCE_NOT_FRESH" if not source_quality_ok else
                "DETERMINISTIC_ACTION_NOT_APPROVED" if not side_action else
                "SCENARIO_CONFIRMATION_INCOMPLETE" if not scenario_confirmed else
                "NO_EXECUTABLE_TARGET_GE_1R" if not targets_ready else
                "RISK_GATE_BLOCKED"
            ),
        }
        result["scenarios"][key] = scenario

    result["analyst_version"] = ANALYST_VERSION
    result["renderer_version"] = RENDERER_VERSION
    result["data_truth"] = decision.data_truth
    result["price_reference_quality"] = reference_quality
    result["execution_decision"] = decision.action
    return result


def _narrative(ai_result: dict[str, Any], key: str) -> str:
    """Read V4 narrative only; never mix legacy fallback prose into V4 cards."""
    v3 = ai_result.get("_market_analyst_v3") or {}
    narrative = v3.get("narrative") or {}
    value = narrative.get(key)
    return value.strip() if isinstance(value, str) else ""


def _public_data_limitations(values: Any) -> list[str]:
    """Hide raw provider exceptions from customer cards while preserving diagnostics."""
    if not isinstance(values, (list, tuple)):
        return []
    output: list[str] = []
    provider_failure_reported = False
    for item in values:
        value = str(item or "").strip()
        if not value:
            continue
        lowered = value.lower()
        if (
            "llm output unavailable or rejected" in lowered
            or "llm_task_failed" in lowered
            or "gemini_http_error" in lowered
            or "rejected_schema_validation" in lowered
        ):
            if not provider_failure_reported:
                output.append(
                    "AI narrative unavailable in this cycle; V4 omits legacy prose "
                    "and keeps execution subject to deterministic data-quality gates."
                )
                provider_failure_reported = True
            continue
        output.append(value)
    return output


def _expectation(state: dict[str, Any], ai_result: dict[str, Any]) -> str:
    market_map = state.get("market_map") or {}
    decision = state.get("decision") or {}
    bias = str(
        market_map.get("structural_bias")
        or decision.get("structural_bias")
        or ai_result.get("structural_bias")
        or ai_result.get("bias")
        or "UNKNOWN"
    ).upper()
    return {
        "BULLISH": "BULLISH",
        "BUY": "BULLISH",
        "BEARISH": "BEARISH",
        "SELL": "BEARISH",
        "MIXED": "NEUTRAL",
        "WAIT": "NEUTRAL",
    }.get(bias, "UNKNOWN")


def render_market_read(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
    scenarios: dict[str, Any],
) -> str:
    state = _state(parsed, ai_result)
    telemetry = decision.telemetry
    options = decision.options
    v3 = ai_result.get("_market_analyst_v3") or {}
    regime = str(
        (state.get("regime") or {}).get("state")
        or ai_result.get("market_regime")
        or decision.market_state
        or "UNKNOWN"
    ).upper()
    expectation = _expectation(state, ai_result)
    confidence = {
        "LOW": "ต่ำ", "MODERATE": "ปานกลาง", "HIGH": "สูง"
    }.get(decision.confidence, "ต่ำ")

    lines = [
        "<b>OI BOT — MARKET READ · V4</b>",
        f"📊 <b>XAUUSD MARKET ANALYSIS — {decision.as_of_ict} ICT</b>",
        (
            f"<b>Market Regime:</b> {_safe(regime)} · "
            f"<b>Expectation:</b> {_safe(expectation)} · "
            f"<b>Execution:</b> {_safe(decision.action)} · "
            f"<b>Confidence:</b> {confidence}"
        ),
        (
            f"<b>CFD:</b> {_fmt(telemetry.get('cfd'))} | "
            f"<b>Futures:</b> {_fmt(telemetry.get('fut'))} | "
            f"<b>Basis:</b> {_fmt(telemetry.get('basis'))}"
        ),
        (
            f"<b>IV:</b> {_fmt(telemetry.get('atm_iv'))}% | "
            f"<b>DTE:</b> {_fmt(telemetry.get('dte'))} วัน | "
            f"<b>Max Pain:</b> {_fmt(options.get('max_pain'))}"
        ),
    ]

    price_lines = []
    ref = decision.price_reference or {}
    if ref and str(ref.get("quality_status") or "").upper() != "FRESH":
        price_lines.append(
            f"Spot Reference: {_safe(ref.get('quality_status'), 'UNKNOWN')} · "
            f"{_safe(ref.get('source'), 'unknown source')} · "
            "ไม่ใช่ราคา execution ของ Exness XAUUSDm"
        )
    if scenarios.get("data_truth") != "FRESH":
        price_lines.append(
            f"Data Quality: {scenarios.get('data_truth')} — "
            "ข้อมูลไม่ผ่านเกณฑ์ความสดครบทุกแหล่ง"
        )
    lines.extend(price_lines)

    sections = [
        ("NOW", _narrative(ai_result, "now")),
        ("CHANGE", _narrative(ai_result, "change")),
        ("WHY", _narrative(ai_result, "why")),
        ("CONFLICT", _narrative(ai_result, "conflict")),
        ("ACTION", _narrative(ai_result, "action")),
    ]
    seen_narratives: set[str] = set()
    rendered_sections = 0
    for label, value in sections:
        if not value:
            continue
        fingerprint = " ".join(value.casefold().split())
        if fingerprint in seen_narratives:
            continue
        seen_narratives.add(fingerprint)
        lines.extend(["", f"<b>{label}</b>", _safe(value)])
        rendered_sections += 1

    if rendered_sections == 0:
        lines.extend([
            "",
            "<b>ANALYST STATUS</b>",
            "รอบนี้ไม่มี narrative จาก Market Analyst V3 ที่ผ่านการตรวจสอบ "
            "จึงไม่ดึงข้อความ fallback/legacy มาแทนหรือสรุปซ้ำ",
            "ให้ยึด Market Map, Scenario Engine และ Data Quality Gate เท่านั้น; "
            "เมื่อข้อมูลไม่สด ระบบคงสถานะ NO TRADE",
        ])

    detail_lines = [
        str(x).strip() for x in (options.get("detail_lines") or []) if str(x).strip()
    ]
    if detail_lines:
        lines.extend(["", "<b>DERIVATIVES & VOLATILITY</b>"])
        lines.extend(f"• {_safe(item)}" for item in detail_lines[:18])

    lines.extend([
        "",
        "<b>DATA LIMITATIONS</b>",
        "OI เป็นยอดคงค้าง ไม่ระบุ aggressor หรือ dealer inventory จริง; "
        "GEX/Greeks เป็นค่าคำนวณตามสมมติฐานของแบบจำลอง",
    ])
    limitations = _public_data_limitations(ai_result.get("data_limitations"))
    for item in limitations[:5]:
        lines.append(f"• {_safe(item)}")

    lines.append(f"\n<code>{ANALYST_VERSION} · {RENDERER_VERSION}</code>")
    return "\n".join(lines)


def _format_levels(values: Any, label: str) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return [f"• {label} {index}: <b>{_fmt(value)}</b>" for index, value in enumerate(values, 1) if _n(value) is not None]


def render_market_map(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
    scenarios: dict[str, Any],
) -> str:
    state = _state(parsed, ai_result)
    market_map = state.get("market_map") or {}
    gamma = state.get("gamma") or {}
    lines = [
        "<b>OI BOT — MARKET MAP · V4</b>",
        f"📍 <b>XAUUSD STRUCTURE MAP — {decision.as_of_ict} ICT</b>",
        f"<b>Current CFD:</b> {_fmt(decision.telemetry.get('cfd'))}",
        "",
        "<b>STRUCTURAL RESISTANCE</b>",
    ]
    resistance = market_map.get("structural_resistance_nodes") or [
        market_map.get(f"R{i}") for i in range(1, 6)
    ]
    lines.extend(_format_levels(resistance, "R"))
    if not any(_n(x) is not None for x in resistance):
        lines.append("• UNKNOWN — ไม่มีระดับต้านที่ยืนยันได้")

    lines.extend(["", "<b>STRUCTURAL SUPPORT</b>"])
    support = market_map.get("structural_support_nodes") or [
        market_map.get(f"S{i}") for i in range(1, 6)
    ]
    lines.extend(_format_levels(support, "S"))
    if not any(_n(x) is not None for x in support):
        lines.append("• UNKNOWN — ไม่มีระดับรับที่ยืนยันได้")

    lines.extend(["", "<b>OPTIONS DECISION ZONES</b>"])
    lines.extend([
        f"• Call Wall: <b>{_fmt(market_map.get('call_wall'))}</b> — context / decision zone",
        f"• Put Wall: <b>{_fmt(market_map.get('put_wall'))}</b> — context / decision zone",
        "",
        "<b>SCENARIO TRIGGERS</b>",
    ])
    for key, label in (("long", "LONG trigger"), ("short", "SHORT trigger")):
        item = scenarios.get("scenarios", {}).get(key) or {}
        trigger = (item.get("trigger") or {}).get("level")
        invalidation = (item.get("invalidation") or {}).get("level")
        trigger_source = (item.get("trigger") or {}).get("source") or "UNKNOWN"
        lines.append(
            f"• {label}: <b>{_fmt(trigger)}</b> · "
            f"Invalidation: <b>{_fmt(invalidation)}</b> · Source: {_safe(trigger_source)}"
        )

    gamma_mean = market_map.get("pivot")
    if gamma_mean is None:
        gamma_mean = gamma.get("gamma_mean") or gamma.get("pivot")
    positive_zone = market_map.get("positive_gamma_zone") or gamma.get("positive_gamma_zone")
    negative_zone = market_map.get("negative_gamma_zone") or gamma.get("negative_gamma_zone")
    lines.extend([
        "",
        "<b>GAMMA CONTEXT — NOT EXECUTION TARGETS</b>",
        f"• Gamma Mean / Pivot: <b>{_fmt(gamma_mean)}</b>",
        f"• Positive Gamma Zone: <b>{_fmt(positive_zone)}</b>",
        f"• Negative Gamma Zone: <b>{_fmt(negative_zone)}</b>",
        "Gamma levels ใช้เป็นบริบทความผันผวน ไม่ใช้แทน Structural Target, SL หรือ TP",
        "",
        "<b>MAP SOURCE</b>",
        _safe(market_map.get("source"), "UNKNOWN — ไม่มี source metadata"),
        f"<code>{RENDERER_VERSION}</code>",
    ])
    return "\n".join(lines)


def _confirmation_text(confirmation: dict[str, Any]) -> str:
    observed = confirmation.get("observed") or {}
    if not observed:
        return "UNKNOWN — ไม่มีหลักฐานยืนยันครบ"
    return " · ".join(
        f"{key.upper()} {'PASS' if value else 'MISSING'}"
        for key, value in observed.items()
    )


def _scenario_block(
    label: str,
    item: dict[str, Any],
    *,
    data_gate: bool,
) -> list[str]:
    status = str(item.get("status") or "DATA_INSUFFICIENT")
    trigger = (item.get("trigger") or {}).get("level")
    invalidation = (item.get("invalidation") or {}).get("level")
    confirmation = item.get("confirmation") or {}
    gate = item.get("risk_gate") or {}
    structural_path = item.get("structural_path") or []
    targets = item.get("execution_targets") or []
    rr = item.get("rr") or []
    allowed = bool(gate.get("entry_permitted")) and data_gate

    status_labels = {
        "ARMED": "รอราคาเข้าถึง Trigger",
        "LEVEL_REACHED_WAIT_CONFIRMATION": "ถึง Trigger แล้ว แต่ยังขาด Confirmation",
        "CONFIRMED": "Scenario Confirmed",
        "DATA_INSUFFICIENT": "ข้อมูลไม่เพียงพอ",
        "INVALIDATED": "Scenario Invalidated",
    }
    lines = [
        f"<b>{label} — {status_labels.get(status, status)}</b>",
        f"• Trigger: <b>{_fmt(trigger)}</b>",
        f"• Confirmation: {_safe(_confirmation_text(confirmation))}",
        f"• Invalidation: <b>{_fmt(invalidation)}</b>",
    ]
    if structural_path:
        lines.append("• Structural Path: " + " → ".join(_fmt(x) for x in structural_path))
    else:
        lines.append("• Structural Path: UNKNOWN")
    if targets:
        target_text = " → ".join(_fmt(x) for x in targets)
        rr_text = " / ".join(f"{x:.2f}R" for x in rr if _n(x) is not None)
        lines.append(f"• Execution Targets (RR ≥ 1R): {target_text}" + (f" · RR {rr_text}" if rr_text else ""))
    else:
        lines.append("• Execution Targets: ยังไม่มีระดับที่ผ่าน RR gate")
    lines.append(
        "<b>ENTRY PERMISSION: ALLOWED</b>"
        if allowed else
        f"<b>ENTRY PERMISSION: BLOCKED</b> · {_safe(gate.get('reason'), 'RISK_GATE_NOT_PASSED')}"
    )
    return lines


def render_scenario_trade_plan(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
    scenarios: dict[str, Any],
) -> str:
    data_gate = scenarios.get("data_truth") == "FRESH" and scenarios.get("price_reference_quality") == "FRESH"
    long = scenarios.get("scenarios", {}).get("long") or {}
    short = scenarios.get("scenarios", {}).get("short") or {}
    decision_state = (scenarios.get("decision") or {}).get("state") or "DATA_INSUFFICIENT"
    lines = [
        "<b>OI BOT — SCENARIO / TRADE PLAN · V4</b>",
        f"🎯 <b>XAUUSD CONDITIONAL TRADE PLAN — {decision.as_of_ict} ICT</b>",
        f"<b>Overall Scenario State:</b> {_safe(decision_state)}",
        f"<b>System Execution Decision:</b> {_safe(decision.action)}",
        "",
        *_scenario_block("LONG SCENARIO", long, data_gate=data_gate),
        "",
        *_scenario_block("SHORT SCENARIO", short, data_gate=data_gate),
        "",
        "<b>EXECUTION POLICY</b>",
        "การเห็นราคาถึง Trigger ยังไม่เท่ากับยืนยันการเข้าเทรด; ต้องผ่าน Confirmation, "
        "Risk Gate, Data Freshness และ Execution Targets ครบทุกข้อ",
        "Entry Permission เป็นผลของ deterministic gates เท่านั้น ไม่ใช่คำสั่งให้ส่งออเดอร์อัตโนมัติ",
        f"<code>{ANALYST_VERSION} · {RENDERER_VERSION}</code>",
    ]
    return "\n".join(lines)


def render_v4_bundle(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
) -> tuple[str, str, str]:
    scenarios = build_v4_scenarios(parsed, ai_result, decision)
    ai_result["_v4_runtime"] = {
        "analyst_version": ANALYST_VERSION,
        "renderer_version": RENDERER_VERSION,
        "scenario_state": scenarios,
    }
    return (
        render_market_read(parsed, ai_result, decision, scenarios),
        render_market_map(parsed, ai_result, decision, scenarios),
        render_scenario_trade_plan(parsed, ai_result, decision, scenarios),
    )

def _narrative_paragraphs(ai_result: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    """Return distinct, plain-text analyst paragraphs in the requested reading order."""
    v3 = ai_result.get("_market_analyst_v3") or {}
    narrative = v3.get("narrative") or {}
    paragraphs: list[str] = []
    seen: set[str] = set()
    for key in keys:
        value = narrative.get(key)
        if not isinstance(value, str):
            continue
        value = value.strip()
        if not value:
            continue
        fingerprint = " ".join(value.casefold().split())
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        paragraphs.append(escape(value, quote=False))
    return paragraphs


def _append_section_paragraphs(report: str, heading: str, paragraphs: list[str]) -> str:
    """Append analyst prose inside an existing report section without new mini-cards."""
    if not paragraphs:
        return report
    marker = f"<b>{heading}</b>"
    marker_at = report.find(marker)
    if marker_at < 0:
        return report
    body_start = marker_at + len(marker)
    next_section = report.find("\n\n<b>", body_start)
    addition = "\n\n" + "\n\n".join(paragraphs)
    if next_section < 0:
        return report.rstrip() + addition
    return report[:next_section] + addition + report[next_section:]


def _companion_items(value: Any, *, limit: int = 4) -> list[str]:
    """Render thesis evidence without leaking Python dict/list representations."""
    if isinstance(value, dict):
        for key in ("items", "points", "values", "confirm", "conditions"):
            if key in value:
                return _companion_items(value.get(key), limit=limit)
        text = " · ".join(
            f"{key}: {val}" for key, val in value.items()
            if val not in (None, "", [], {})
        )
        return [text] if text else []
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for item in value:
            if isinstance(item, dict):
                result.extend(_companion_items(item, limit=1))
            elif str(item or "").strip():
                result.append(str(item).strip())
            if len(result) >= limit:
                break
        return result[:limit]
    text = str(value or "").strip()
    return [text] if text else []


def _companion_text(value: Any, default: str) -> str:
    items = _companion_items(value, limit=1)
    return items[0] if items else default


def render_analyst_companion(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
) -> str:
    """Render the fund-desk Analyst Companion brief.

    This is intentionally not an LLM prose passthrough. The customer report
    must visibly separate observed facts from interpretation and execution
    conditions on every heartbeat.
    """
    state = _state(parsed, ai_result)
    thesis = state.get("thesis") or ai_result.get("thesis") or {}
    thesis = thesis if isinstance(thesis, dict) else {}
    price = _n((state.get("price") or {}).get("cfd")) or _n(parsed.get("cfd_price"))
    levels = state.get("levels") or {}
    low = _n(levels.get("support_current"))
    high = _n(levels.get("resistance_current"))
    technical = state.get("technical") or {}
    trend_text = " / ".join(
        f"{tf.upper()} {str((technical.get(tf) or {}).get('trend') or 'ยังไม่ชัด').upper()}"
        for tf in ("h4", "h1", "m15", "m5")
        if isinstance(technical.get(tf), dict)
    )
    location = (
        f"ราคา {_fmt(price)} อยู่ในกรอบ {_fmt(low)}–{_fmt(high)}"
        if price is not None and low is not None and high is not None and low < price < high
        else f"ราคาอ้างอิงล่าสุดอยู่ที่ {_fmt(price)} และยังไม่มีการยืนยัน acceptance นอกกรอบ"
    )
    observation = _companion_text(
        thesis.get("observation") or thesis.get("primary_thesis"),
        f"{location}; โครงสร้างหลาย timeframe: {trend_text or 'ยังไม่ครบ'}",
    )
    interpretation = _companion_text(
        thesis.get("interpretation") or thesis.get("preferred_action"),
        "ภาพนี้ยังเป็น context มากกว่าสัญญาณเข้า จึงไม่ควรไล่ราคากลางกรอบ",
    )
    evidence_for = _companion_items(thesis.get("evidence") or thesis.get("evidence_for"), limit=4)
    evidence_against = _companion_items(
        thesis.get("contradictions") or thesis.get("evidence_against"), limit=4
    )
    gamma = state.get("gamma") or {}
    flow = state.get("flow") or state.get("order_flow") or {}
    liquidity = state.get("liquidity") or {}
    if not evidence_for:
        if trend_text:
            evidence_for.append(f"โครงสร้าง timeframe: {trend_text}")
        if _n(gamma.get("net_gex")) is not None:
            evidence_for.append(
                f"Gamma / GEX: {_fmt(gamma.get('net_gex'))}; ใช้เป็นบริบท volatility ไม่ใช่ inventory dealer"
            )
        if flow.get("oi_change_put") is not None or flow.get("oi_change_call") is not None:
            evidence_for.append(
                f"ΔOI รอบล่าสุด Put {_fmt(flow.get('oi_change_put'))} · Call {_fmt(flow.get('oi_change_call'))}"
            )
    if not evidence_against:
        if price is not None and low is not None and high is not None and low < price < high:
            evidence_against.append("ราคายังอยู่ในกรอบ จึงยังไม่มี acceptance นอกกรอบ")
        evidence_against.append("OI ไม่สามารถบอก aggressor หรือ dealer inventory ได้โดยตรง")
    change_mind = thesis.get("invalidation") or thesis.get("what_changes_mind")
    change_items = _companion_items(change_mind, limit=4)
    next_observation = _companion_text(
        thesis.get("next_observation") or thesis.get("preferred_action"),
        "รอดูการยืนเหนือ/ต่ำกว่าขอบกรอบและผล retest ก่อนเพิ่มความเสี่ยง",
    )
    action = str(
        ((ai_result.get("trade_plan") or {}).get("execution_plan") or {}).get("trade_permission")
        or decision.action
        or "WAIT"
    ).upper()
    if decision.data_truth != "FRESH":
        action = "NO TRADE"

    def bullet(items: list[str], empty: str) -> str:
        return "\n".join(f"• {_safe(item)}" for item in items) if items else f"• {empty}"

    lines = [
        f"<b>ANALYST COMPANION THESIS:</b> {_safe(thesis.get('market_view') or thesis.get('regime') or decision.market_state)} · <b>Action:</b> {action}",
        "",
        "<b>1) OBSERVATION — สิ่งที่เห็นจากข้อมูล</b>",
        f"• {_safe(observation)}",
        f"• {_safe(location)}{(' · ' + _safe(trend_text)) if trend_text else ''}",
        "",
        "<b>2) INTERPRETATION — การตีความของนักวิเคราะห์</b>",
        f"• {_safe(interpretation)}",
        "",
        "<b>MARKET CONTEXT — บริบทที่ใช้ประกอบการตัดสินใจ</b>",
        f"• Gamma/GEX: {_safe(_fmt(gamma.get('net_gex')))} · IV: {_safe(_fmt((state.get('volatility') or {}).get('iv') or parsed.get('vol')))}",
        "• OI เป็นโครงสร้างประกอบ ไม่ใช่หลักฐานว่าใครเป็นผู้ซื้อ/ผู้ขาย",
        f"• สภาพคล่อง: {_safe(liquidity.get('gate') or 'ยังไม่มี gate ที่ยืนยัน')} · ต้องรอ price reaction ก่อนเพิ่มความเสี่ยง",
        "",
        "<b>3) EVIDENCE FOR — หลักฐานที่สนับสนุน thesis</b>",
        bullet(evidence_for, "ยังไม่มีหลักฐานสนับสนุนที่แยกออกมาได้ชัดเจน"),
        "",
        "<b>4) EVIDENCE AGAINST — หลักฐานที่คัดค้าน thesis</b>",
        bullet(evidence_against, "ยังไม่พบ contradiction ใหม่ แต่ต้องเฝ้าระวังการหลุดกรอบ"),
        "",
        "<b>5) WHAT CHANGES MY MIND — สิ่งที่จะทำให้เปลี่ยนมุมมอง</b>",
        bullet(change_items, "ราคายืนยันทิศทางนอกกรอบและ retest ผ่าน/ไม่ผ่านอย่างชัดเจน"),
        "",
        "<b>6) NEXT OBSERVATION — สิ่งที่ต้องดูต่อใน heartbeat ถัดไป</b>",
        f"• {_safe(next_observation)}",
        "",
        f"<b>EXECUTION:</b> {action} · Analyst Companion ไม่สร้าง Trade Plan ใหม่เพียงเพราะมี heartbeat ใหม่",
    ]
    return sanitize_customer_card("\n".join(lines), card="analysis")


def render_customer_report(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    decision: DecisionObject,
) -> tuple[str, str]:
    """Render the compact V5 customer report and deterministic trade plan."""
    scenarios = build_v4_scenarios(parsed, ai_result, decision)
    telemetry = decision.telemetry or {}
    options = decision.options or {}
    narrative = ((ai_result.get("_market_analyst_v3") or {}).get("narrative") or {})

    def display(value: Any) -> str:
        number = _n(value)
        return f"{number:,.2f}" if number is not None else "—"

    def money_millions(value: Any) -> str:
        number = _n(value)
        if number is None:
            return "—"
        sign = "+" if number >= 0 else "-"
        return f"{sign}$" + f"{abs(number) / 1_000_000:,.2f}M"

    def signed(value: Any) -> str:
        number = _n(value)
        return f"{number:+,.2f}" if number is not None else "—"

    gamma_regime = str(options.get("gamma_regime") or "UNKNOWN").strip()
    gamma_labels = {
        "เร่งการแกว่ง": "NEGATIVE",
        "หน่วงการแกว่ง": "POSITIVE",
        "ไม่ชัด": "UNKNOWN",
        "ยังไม่ชัด": "UNKNOWN",
    }
    gamma_regime = gamma_labels.get(gamma_regime, gamma_regime.upper())
    cfd = telemetry.get("cfd")
    fut = telemetry.get("fut")
    basis = telemetry.get("basis")
    iv = telemetry.get("atm_iv")
    dte = telemetry.get("dte")
    max_pain = options.get("max_pain")
    net_gex = options.get("net_gex")
    put_wall = options.get("put_wall")
    call_wall = options.get("call_wall")

    header = [
        "<b>OI BOT:</b>",
        f"📊 <b>XAUUSD MARKET ANALYSIS — {decision.as_of_ict} น.</b>",
        f"<b>สถานะตลาด:</b> {escape(decision.market_state)} · <b>คุณภาพข้อมูล:</b> {escape(decision.data_truth)}",
        f"CFD: {display(cfd)} | FUT: {display(fut)} | BASIS: {signed(basis)}",
        f"IV: {display(iv)}% | DTE: {display(dte)} วัน | MAX PAIN: {display(max_pain)}",
        f"NET GEX: {money_millions(net_gex)} | GAMMA: {escape(gamma_regime)}",
        f"PUT WALL: {display(put_wall)} | CALL WALL: {display(call_wall)}",
    ]

    # The old narrative.market_analysis path is deliberately not used here.
    # It produced a polished paragraph but collapsed observation, judgment and
    # counter-evidence into one opaque market story.
    analysis = "\n".join(header) + "\n\n" + render_analyst_companion(parsed, ai_result, decision)
    analysis = sanitize_customer_card(analysis, card="analysis")
    if os.environ.get("OI_CARD_STYLE", "desk").strip().lower() != "classic":
        analysis = render_market_analysis_card(decision)


    trade_decision = decision
    if decision.action in {"BUY", "SELL"}:
        side_key = "long" if decision.action == "BUY" else "short"
        scenario = (scenarios.get("scenarios") or {}).get(side_key) or {}
        gate = scenario.get("risk_gate") or {}
        if gate.get("entry_permitted") is not True:
            reason = str(gate.get("reason") or "SCENARIO_GATE_NOT_PASSED")
            trade_decision = replace(
                decision,
                action="WAIT",
                no_trade_reason=(
                    f"Scenario validation ยังไม่อนุญาตให้เปิด {decision.action} "
                    f"({reason})"
                ),
            )

    trade_plan = render_trade_plan_card(trade_decision)
    return analysis, trade_plan
