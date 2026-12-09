"""Canonical customer-facing briefing language.

Deterministic presentation only: this module reads the canonical market state and
canonical execution plan. It never recalculates trade direction or invents prices.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import html
import re


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _f(value: Any, digits: int = 2) -> str:
    number = _n(value)
    return f"{number:,.{digits}f}" if number is not None else "-"


def _display(value: Any, digits: int = 2) -> str:
    number = _n(value)
    if number is not None:
        return f"{number:,.{digits}f}"
    return html.escape(str(value or "-"), quote=False)


def _clean_legacy(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"\bบริเวณ\s+UNKNOWN\b", "บริเวณระดับสำคัญ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bUNKNOWN\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bN/?A\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+บริเวณ\s+(?=แล้ว|และ|แต่|ก่อน|หลัง|\.|,|$)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _trend(value: Any) -> str:
    return {
        "bullish": "ขาขึ้น",
        "bearish": "ขาลง",
        "mixed": "กลาง",
        "neutral": "กลาง",
    }.get(str(value or "").lower(), "ยังไม่ชัด")


def _execution(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    plan = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    if plan:
        return plan
    return ((parsed.get("raw_series") or {}).get("canonical_execution_plan") or {})


def _state(parsed: dict[str, Any]) -> dict[str, Any]:
    return ((parsed.get("raw_series") or {}).get("market_state") or {})


def _observed_local(parsed: dict[str, Any]) -> str:
    raw = parsed.get("observed_at") or parsed.get("retrieved_at")
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
        # Customer clock is Thailand time.
        from datetime import timedelta
        dt = dt + timedelta(hours=7)
        return dt.strftime("%H:%M")
    except (TypeError, ValueError):
        return "--:--"


def _direction_label(execution: dict[str, Any], state: dict[str, Any]) -> str:
    status = str(execution.get("state") or "").upper()
    permission = str(execution.get("trade_permission") or "").upper()
    if status in {"CONFIRMED", "TRIGGERED"} and permission == "ENTER_CONDITION_SATISFIED":
        return "พร้อมตามเงื่อนไข"
    if str(execution.get("route_bias") or "").upper() in {"BULLISH", "BULLISH_TACTICAL_BREACH"}:
        return "รอยืนยันฝั่งขึ้น"
    if str(execution.get("route_bias") or "").upper() in {"BEARISH", "BEARISH_TACTICAL_BREACH"}:
        return "รอยืนยันฝั่งลง"
    if str(execution.get("preferred_setup") or "").upper() == "WAIT_RANGE":
        return "รอยืนยันกรอบ"
    return "รอยืนยันทิศทาง"


def render_market_commentary(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    state = _state(parsed)
    levels = state.get("levels") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}
    gamma = state.get("gamma") or state.get("gex") or {}
    volatility = state.get("volatility") or {}
    flow = state.get("flow") or state.get("order_flow") or {}
    execution = _execution(parsed, ai_result)

    cfd = _n(parsed.get("cfd_price"))
    fut = _n(parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    dte = _n(parsed.get("dte"))
    net_gex = _n(gamma.get("net_gex"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))

    trends = {tf: _trend(((technical.get(tf) or {}).get("trend"))) for tf in ("h4", "h1", "m15", "m5")}
    status = _direction_label(execution, state)

    lines = [
        f"<b>GOLD MARKET COMMENTARY — {_observed_local(parsed)} น.</b>",
        f"สถานะ: {status} | ราคา: CFD {_f(cfd)} · FUT {_f(fut)} (Basis {basis:+.2f}) | IV {_f(iv)}% | DTE {_f(dte)}" if basis is not None else f"สถานะ: {status} | ราคา: CFD {_f(cfd)} · FUT {_f(fut)} | IV {_f(iv)}% | DTE {_f(dte)}",
        "",
        "<b>โครงสร้างราคาและโมเมนตัม</b>",
    ]
    if support is not None and resistance is not None and cfd is not None:
        if support < cfd < resistance:
            location = f"ตอนนี้ราคาทองยังอยู่ในกรอบ {_f(support)}–{_f(resistance)} และยังอยู่กลางกรอบที่ {_f(cfd)}"
        elif cfd >= resistance:
            location = f"ราคาอยู่เหนือขอบบน {_f(resistance)} ที่ {_f(cfd)}"
        else:
            location = f"ราคาอยู่ต่ำกว่าขอบล่าง {_f(support)} ที่ {_f(cfd)}"
    else:
        location = f"ราคาปัจจุบันอยู่แถว {_f(cfd)}"

    lines.append(
        f"{location} | H4 {trends['h4']} / H1 {trends['h1']} / M15 {trends['m15']} / M5 {trends['m5']}. "
        "การเปิดสถานะบริเวณกลางกรอบจึงเสียเปรียบเชิงโครงสร้าง และควรรอให้ราคายืนยันที่ระดับตัดสินก่อน."
    )

    lines.extend(["", "<b>มุมมองออปชันและสถานะคงค้าง (OI)</b>"])
    oi_put = _n(flow.get("oi_change_put"))
    oi_call = _n(flow.get("oi_change_call"))
    oi_text = []
    if oi_put is not None:
        oi_text.append(f"Put {oi_put:+,.0f}")
    if oi_call is not None:
        oi_text.append(f"Call {oi_call:+,.0f}")
    if oi_text:
        lines.append("การเปลี่ยนแปลง OI รอบนี้: " + " · ".join(oi_text) + ".")
    metrics = []
    if net_gex is not None:
        metrics.append(f"Net Gamma {net_gex / 1_000_000:+.2f}M")
    if iv is not None:
        metrics.append(f"IV {_f(iv, 2)}%")
    if dte is not None:
        metrics.append(f"DTE {_f(dte, 2)}")
    if gamma_flip is not None:
        metrics.append(f"Gamma Flip {_f(gamma_flip)}")
    if metrics:
        lines.append(" | ".join(metrics) + ".")
    walls = []
    if put_wall is not None:
        walls.append(f"Put Wall {_f(put_wall)}")
    if call_wall is not None:
        walls.append(f"Call Wall {_f(call_wall)}")
    if walls:
        lines.append("ระดับที่ต้องดู: " + " · ".join(walls) + ".")
    lines.append("ข้อมูล OI บอกเพียงการเปลี่ยนแปลงสถานะรวม ไม่สามารถระบุฝั่งซื้อหรือขายสุทธิ จึงใช้ประกอบการดูพฤติกรรมราคาเท่านั้น.")
    if net_gex is not None:
        if net_gex < 0:
            lines.append("Gamma เป็นลบ จึงควรระวังแรงเร่งเมื่อราคาหลุดระดับสำคัญ.")
        elif net_gex > 0:
            lines.append("Gamma เป็นบวก จึงควรระวังแรงชะลอใกล้ระดับสำคัญ.")

    liquidity = state.get("liquidity") or {}
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    liquidity_gate = str(liquidity.get("gate") or "").upper()
    wait_event = {
        "BUY_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งซื้อ",
        "SELL_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งขาย",
    }.get(preferred_event)
    if wait_event and liquidity_gate in {"WAITING", "SWEEP_PENDING"}:
        lines.append(f"ตอนนี้กำลังรอ{wait_event}ก่อนยืนยันทางเข้า.")
    elif wait_event and liquidity_gate == "SWEEP_DETECTED":
        lines.append(f"เกิด{wait_event}แล้ว ให้ดูการตอบสนองของราคาต่อระดับสำคัญก่อน.")

    lines.extend(["", "<b>กลยุทธ์:</b>"])
    action = str(execution.get("preferred_action") or "").strip()
    if action:
        lines.append(action.rstrip(".") + ".")
    pending = execution.get("pending_orders") or []
    if pending:
        order = pending[0] if isinstance(pending[0], dict) else {}
        entry = _n(order.get("entry"))
        stop = _n(order.get("stop"))
        targets = [x for x in (order.get("targets") or []) if _n(x) is not None]
        order_type = str(order.get("order_type") or "").replace("_", " ")
        side = "BUY" if str(order.get("side") or "").upper().startswith("LONG") else "SELL"
        if entry is not None:
            line = f"แผนหลัก: Pending {side} {_f(entry)}"
            if stop is not None:
                line += f" | SL {_f(stop)}"
            if targets:
                line += f" | TP {_f(targets[0])}"
            lines.append(line)
        event = str(order.get("preferred_liquidity_event") or "").upper()
        event_label = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(event)
        if event_label:
            lines.append(f"ก่อนเข้าให้เห็น{event_label}ตามเงื่อนไขของแผน.")
        if str(order.get("risk_status") or "").upper() == "WARNING":
            lines.append("Risk Gate ยังไม่ผ่าน จึงใช้เป็นแผนรอและยังไม่ควรส่งคำสั่งจริง.")
    else:
        primary = execution.get("primary_setup") or {}
        primary_trigger = _n(primary.get("trigger") or primary.get("entry_reference") or primary.get("entry"))
        primary_state = str(primary.get("state") or "").upper()
        if primary_trigger is not None and primary_state not in {"WAIT", "NO_TRADE", "DATA_INSUFFICIENT"}:
            route = str(primary.get("route") or "").upper()
            action_text = {
                "SELL_REJECTION": "รอราคาทดสอบแนวต้านแล้วไม่ผ่าน",
                "SELL_BREAKDOWN": "รอราคาหลุดแนวรับและยืนยันการลงต่อ",
                "BUY_BREAKOUT": "รอราคาทะลุแนวต้านและยืนได้",
                "LONG_RECLAIM": "รอราคาทะลุแนวต้านและรีเทสต์ยืนได้",
                "LONG_SUPPORT": "รอราคาแตะแนวรับแล้วมีแรงตอบสนอง",
            }.get(route, "")
            primary_side = "BUY" if str(primary.get("side") or "").upper().startswith("LONG") else "SELL"
            primary_stop = _n(primary.get("stop"))
            primary_targets = [x for x in (primary.get("targets") or []) if _n(x) is not None]
            line = f"แผนหลัก: Pending {primary_side} {_f(primary_trigger)}"
            if primary_stop is not None:
                line += f" | SL {_f(primary_stop)}"
            if primary_targets:
                line += f" | TP {_f(primary_targets[0])}"
            lines.append(line)
            if action_text:
                lines.append(action_text + " ก่อนพิจารณาเปิดสถานะ.")
        else:
            action = str(execution.get("preferred_action") or ai_result.get("preferred_action") or "").strip()
            lines.append(
                action.rstrip(".") + "."
                if action
                else "แผน: รอเงื่อนไขจาก execution plan ก่อนเลือกฝั่ง; ไม่ไล่ราคากลางกรอบ."
            )
    return "\n".join(lines)


def _valid_until(parsed: dict[str, Any]) -> str:
    try:
        from src.market_state import desk_note_schedule
        return str(
            desk_note_schedule(parsed.get("observed_at") or parsed.get("retrieved_at"))
            .get("valid_until_label")
            or "-"
        )
    except Exception:
        return "-"


def render_trade_plan(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    execution = _execution(parsed, ai_result)
    pending = [x for x in (execution.get("pending_orders") or []) if isinstance(x, dict)]
    primary = execution.get("primary_setup")
    if not isinstance(primary, dict):
        routes = [x for x in (execution.get("routes") or []) if isinstance(x, dict)]
        bias = str(ai_result.get("structural_bias") or ai_result.get("bias") or "").upper()
        preferred_side = "SHORT" if bias in {"BEARISH", "SELL"} else "LONG" if bias in {"BULLISH", "BUY"} else ""
        primary = next(
            (route for route in routes if str(route.get("side") or "").upper().startswith(preferred_side)),
            routes[0] if routes else {},
        )
    state = str(
        execution.get("state")
        or primary.get("state")
        or "WAIT"
    ).upper()
    if (
        not pending
        and str(primary.get("state") or "").upper() not in {"NO_TRADE", "DATA_INSUFFICIENT"}
        and primary.get("trigger") is not None
        and primary.get("stop") is not None
    ):
        primary_targets = [x for x in (primary.get("targets") or []) if x is not None][:4]
        if primary_targets:
            primary_side = str(primary.get("side") or "").upper()
            route = str(primary.get("route") or "").upper()
            if primary_side.startswith("LONG"):
                inferred_order_type = "BUY_LIMIT" if route == "LONG_SUPPORT" else "BUY_STOP"
            elif primary_side.startswith("SHORT"):
                inferred_order_type = "SELL_LIMIT" if route == "SELL_REJECTION" else "SELL_STOP"
            else:
                inferred_order_type = ""
            pending = [{
                "role": "PRIMARY",
                "side": primary.get("side"),
                "order_type": primary.get("order_type") or inferred_order_type,
                "entry": primary.get("trigger") or primary.get("entry_reference") or primary.get("entry"),
                "stop": primary.get("stop"),
                "targets": primary_targets,
                "rr": list(primary.get("rr") or [])[:4],
                "risk_status": primary.get("risk_plan_status"),
                "risk_warning": primary.get("risk_plan_warning"),
                "preferred_liquidity_event": primary.get("preferred_liquidity_event"),
            }]
    state_label = {
        "WAIT": "รอยืนยันกรอบ",
        "ARMED": "เข้าใกล้จุดเข้า — ยังไม่ครบเงื่อนไข",
        "TRIGGERED": "แตะระดับแล้ว — รอยืนยัน",
        "TRIGGERED_WAIT_CONFIRMATION": "แตะระดับแล้ว — รอพฤติกรรมราคาที่ระดับ",
        "PENDING_LIQUIDITY_SWEEP": "รอการกวาดสภาพคล่อง",
        "WAIT_LIQUIDITY_SWEEP": "รอการกวาดสภาพคล่อง",
        "CONFIRMED": "พร้อมตามเงื่อนไข",
        "NO_TRADE": "พร้อมวาง Pending แต่ยังไม่ควรเข้าเทรด",
        "COUNTERTREND_ROUTE_CONFIRMED": "สวนโครงสร้างหลัก — รอเพิ่มหลักฐาน",
    }.get(state, "รอยืนยัน")
    risk_warning = ""
    for order in pending:
        if str(order.get("risk_status") or "").upper() == "WARNING":
            reason = str(order.get("risk_warning") or "").upper()
            rr = list(order.get("rr") or [])
            rr1 = _n(rr[0]) if rr else None
            if "RR_BELOW_MIN" in reason and rr1 is not None:
                risk_warning = f"R:R1 ต่ำกว่าเกณฑ์ ({rr1:.2f})"
            else:
                risk_warning = str(order.get("risk_warning") or "Risk Gate ยังไม่ผ่าน")
            break
    header = [
        "<b>🎯 TRADE PLAN — XAUUSD</b>",
        f"สถานะ: {state_label} ({state}) · ⚠️ Risk Gate: {risk_warning}" if risk_warning else f"สถานะ: {state_label} ({state})",
        f"ใช้ได้ถึง: {_valid_until(parsed)}",
    ]
    if not pending:
        header.append("ยังไม่มี Pending Order ที่ผ่าน geometry contract; รอระดับตัดสินถัดไป.")
        return "\n".join(header)

    for idx, order in enumerate(pending[:2]):
        side = str(order.get("side") or "").upper()
        title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else side
        emoji = "🟢" if title == "BUY" else "🔴" if title == "SELL" else "⚪"
        order_type = str(order.get("order_type") or "").replace("_", " ")
        entry = _n(order.get("entry"))
        stop = _n(order.get("stop"))
        risk = abs(entry - stop) if entry is not None and stop is not None else None
        display_entry = _display(order.get("entry"))
        display_order_type = order_type or f"{title} STOP"
        header.append(f"{emoji} <b>{display_order_type} : {display_entry}</b>")
        header.append(f"• SL : {_display(stop)}" + (f" ({risk:.1f} จุด)" if risk is not None else ""))
        targets = list(order.get("targets") or [])[:4]
        rr = list(order.get("rr") or [])
        tp_text = []
        for i, target in enumerate(targets, 1):
            value = _n(target)
            r = _n(rr[i - 1]) if i - 1 < len(rr) else None
            tp_text.append(f"{_display(value)} ({r:.2f}R)" if r is not None else _display(value))
        if tp_text:
            header.append("• TP : " + " · ".join(tp_text))
        event = str(order.get("preferred_liquidity_event") or "").upper()
        event_label = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(event)
        if event_label:
            header.append(f"• ก่อนเข้า: ต้องเห็น{event_label}ตามเงื่อนไขของแผน")

        if str(order.get("risk_status") or "").upper() == "WARNING":
            header.append("• ⚠️ Risk Gate ยังไม่ผ่าน แผนนี้เป็น Pending scenario เท่านั้น")
        barriers = [
            item for item in (order.get("intervening_levels") or [])
            if isinstance(item, dict) and item.get("price") is not None
        ]
        if barriers:
            barrier_text = " · ".join(
                f"{str(item.get('role') or 'ระดับสำคัญ')} {_f(item.get('price'))}"
                for item in barriers[:3]
            )
            header.append(f"• ระหว่างทาง: {barrier_text} — ให้เผื่อแรงชะลอก่อน TP1")
        if idx == 0 and len(pending) > 1:
            header.append("—")
    header.extend([
        "กฎการบริหารออเดอร์:",
        "• ตั้ง SL ทันทีหลังเปิดสถานะ และยกเลิกแผนเมื่อโครงสร้างที่ใช้เป็นเงื่อนไขถูกยกเลิก",
        "• หากยังไม่ยืนยัน ให้รอราคาปิด M15 ตามเงื่อนไขของแผนก่อนเพิ่มความเสี่ยง",
    ])
    return "\n".join(header)


def _news_fresh(item: dict[str, Any]) -> bool:
    freshness = str(item.get("freshness") or item.get("novelty") or "").upper()
    return freshness not in {"STALE", "EXPIRED"}


def render_macro_news(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    rows = []
    for item in parsed.get("news_context") or []:
        if not isinstance(item, dict):
            continue
        impact = str(item.get("impact_tier") or item.get("impact") or "").upper()
        if impact not in {"HIGH", "MEDIUM", "CRITICAL"} or not _news_fresh(item):
            continue
        rows.append(item)
        if len(rows) >= 5:
            break
    if not rows:
        return ""
    lines = ["<b>📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)</b>"]
    for item in rows:
        headline = str(item.get("headline") or item.get("title") or "US event").strip()
        impact = str(item.get("impact_tier") or item.get("impact") or "MEDIUM").upper()
        phase = str(item.get("event_phase") or item.get("phase") or "ติดตามราคา").strip()
        bias = str(item.get("gold_bias") or item.get("direction") or "").upper()
        headline_l = headline.lower()
        if re.search(r"speaks|speech|bessent|powell", headline_l):
            effect = "เป็นถ้อยแถลงสด ไม่มีตัวเลขคาดการณ์ล่วงหน้า ตลาดจะตอบสนองต่อน้ำเสียงเชิงนโยบายและทิศทางบอนด์ยีลด์."
            guidance = "ควรเลี่ยงการเปิดสถานะระหว่างแถลง และรอให้ราคายืนยันหลังตลาดรับข้อมูล."
        elif re.search(r"adp|nonfarm|payroll|cpi|ppi|pce", headline_l):
            effect = "หากตัวเลขจริงสูงกว่าคาด มักหนุน USD และกดดันทองคำระยะสั้น; หากต่ำกว่าคาดจะเป็นแรงหนุนให้ทองคำดีดตัว."
            guidance = "ใช้ตัวเลขจริงเทียบคาดการณ์ แล้วรอการยืนยันของราคาและ Treasury yields ก่อนตามแผน."
        elif re.search(r"api|crude|oil|inventory|statistical bulletin", headline_l):
            effect = "สะท้อนภาวะอุปทานพลังงานและเงินเฟ้อทางอ้อม ผลกระทบต่อทองคำมักจำกัด เว้นแต่ข้อมูลจะเปลี่ยนมุมมองเงินเฟ้อหรือทิศทาง USD อย่างมีนัยสำคัญ."
            guidance = "ให้น้ำหนักการตอบสนองของ USD และ yields มากกว่าข่าวน้ำมันโดยตรง."
        elif "BULL" in bias:
            effect = "หาก USD และ Treasury yields อ่อนลง จะเป็นแรงหนุนต่อทองคำ; ต้องดูการยืนของราคาหลังข่าว."
            guidance = "ใช้การตอบสนองของราคาเป็นตัวกรองก่อนตามแผน."
        elif "BEAR" in bias:
            effect = "หาก USD และ Treasury yields แข็งขึ้น จะกดดันทองคำ; ต้องดูว่าราคายอมรับการเคลื่อนไหวใต้ระดับสำคัญหรือไม่."
            guidance = "ใช้การตอบสนองของราคาเป็นตัวกรองก่อนตามแผน."
        else:
            effect = "ผลต่อทองคำขึ้นกับ USD และ Treasury yields หลังข้อมูลจริง จึงยังไม่ควรตีความทิศทางจากข่าวเพียงอย่างเดียว."
            guidance = "ใช้การตอบสนองของราคาเป็นตัวกรองก่อนตามแผน."
        lines.append(f"• {headline} [{impact} | {phase}]")
        lines.append(f"ผลกระทบ: {effect}")
        lines.append(f"แนวทาง: {guidance}")
    return "\n".join(lines)


__all__ = ["render_market_commentary", "render_trade_plan", "render_macro_news"]
