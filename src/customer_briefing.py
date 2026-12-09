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
    decision = state.get("decision") or {}
    liquidity = state.get("liquidity") or {}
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
    oi_put = _n(flow.get("oi_change_put"))
    oi_call = _n(flow.get("oi_change_call"))

    range_data = state.get("range") or state.get("price_range") or {}
    range_low = _n(
        state.get("range_low")
        if state.get("range_low") is not None
        else range_data.get("low")
        if isinstance(range_data, dict) and range_data.get("low") is not None
        else levels.get("support_current")
    )
    range_high = _n(
        state.get("range_high")
        if state.get("range_high") is not None
        else range_data.get("high")
        if isinstance(range_data, dict) and range_data.get("high") is not None
        else levels.get("resistance_current")
    )

    trends = {
        tf: _trend(((technical.get(tf) or {}).get("trend")))
        for tf in ("h4", "h1", "m15", "m5")
    }

    route_bias = str(
        execution.get("route_bias")
        or decision.get("structural_bias")
        or execution.get("bias")
        or decision.get("tactical_direction")
        or ""
    ).upper()
    if "BULL" in route_bias:
        bias_label = "Bullish Bias"
    elif "BEAR" in route_bias:
        bias_label = "Bearish Bias"
    else:
        bias_label = "Balanced Bias"

    status_label = _direction_label(execution, state)
    execution_state = str(execution.get("state") or "WAIT").upper()
    if execution_state not in {"CONFIRMED", "TRIGGERED", "ENTERED"}:
        status_label = f"{status_label} · {bias_label}"

    # Active-range location is an inference from deterministic levels only.
    upper_test = False
    lower_test = False
    inside_range = False
    if cfd is not None and range_low is not None and range_high is not None and range_high > range_low:
        span = range_high - range_low
        edge_buffer = max(2.0, span * 0.05)
        upper_test = cfd >= range_high - edge_buffer
        lower_test = cfd <= range_low + edge_buffer
        inside_range = range_low < cfd < range_high and not upper_test and not lower_test

    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    liquidity_gate = str(liquidity.get("gate") or "").upper()
    sweep_label = {
        "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
        "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
    }.get(preferred_event)

    if upper_test:
        if liquidity_gate == "SWEEP_DETECTED" and sweep_label:
            structure_read = (
                f"ราคาทองคำขึ้นมาทดสอบขอบบนของกรอบ {_f(range_low)} – {_f(range_high)} "
                f"ที่บริเวณ {_f(cfd)} และมีสัญญาณ{ sweep_label }แล้ว; จุดสำคัญคือดูว่าจะมีแรงยอมรับเหนือขอบกรอบ "
                "หรือราคาจะ reclaim กลับเข้า Value Area เดิม ซึ่งจะทำให้การเบรกมีความเสี่ยงเป็น fakeout."
            )
        else:
            structure_read = (
                f"ราคาทองคำฟื้นตัวขึ้นมาทดสอบขอบบนของกรอบ {_f(range_low)} – {_f(range_high)} "
                f"ที่บริเวณ {_f(cfd)} โดย H1 {trends['h1']} / M5 {trends['m5']} "
                f"ขณะที่ H4 {trends['h4']} จึงเป็นจุดตัดสินระหว่าง Range Acceptance เหนือกรอบ "
                "กับ Liquidity Sweep แล้วตบกลับเข้า Value Area เดิม; ยังไม่ควรไล่ราคาที่ขอบจนกว่า M15 จะปิดยืนยันและรักษาระดับได้."
            )
    elif lower_test:
        structure_read = (
            f"ราคาทองคำกำลังทดสอบขอบล่างของกรอบ {_f(range_low)} – {_f(range_high)} ที่บริเวณ {_f(cfd)} "
            f"โดย H1 {trends['h1']} / M5 {trends['m5']} ขณะที่ H4 {trends['h4']} "
            "จุดตัดสินคือการยอมรับใต้กรอบเพื่อขยายฐานลง หรือเกิด liquidity sweep แล้ว reclaim กลับเข้า Value Area; "
            "จึงควรรอแท่ง M15 ยืนยันก่อนเพิ่มความเสี่ยง."
        )
    elif inside_range:
        structure_read = (
            f"ราคาทองคำยังอยู่ภายในกรอบ {_f(range_low)} – {_f(range_high)} ที่บริเวณ {_f(cfd)} "
            f"โดย H4 {trends['h4']} / H1 {trends['h1']} และระยะสั้น M15 {trends['m15']} / M5 {trends['m5']} "
            "ยังให้ภาพที่ต้องรอการทดสอบขอบกรอบก่อนเลือกฝั่ง; บริเวณกลางกรอบยังไม่มี edge มากพอสำหรับการไล่ราคา และไม่ไล่ราคาในกลางกรอบ."
        )
    else:
        structure_read = (
            f"ราคาทองคำอยู่บริเวณ {_f(cfd)} โดย H4 {trends['h4']} / H1 {trends['h1']} "
            f"และ M15 {trends['m15']} / M5 {trends['m5']}; ให้ใช้ระดับที่ถูกยืนยันใน market state "
            "เป็น decision zone และรอ price acceptance หรือ rejection ก่อนเลือกทาง."
        )

    if net_gex is None:
        gamma_regime = "ยังไม่มีค่า Net Gamma ที่เพียงพอสำหรับระบุ regime ของ hedge behavior."
    elif net_gex > 0:
        gamma_regime = (
            f"Net Gamma อยู่ที่ {_f(net_gex / 1_000_000, 2)}M เป็น Positive Gamma regime "
            "ซึ่งในเชิง model สอดคล้องกับแรง hedge ที่ช่วยลดการไล่ราคาและเอื้อต่อ mean-reversion/pinning "
            "ระหว่าง Put Wall และ Call Wall; นี่เป็น regime hypothesis ไม่ใช่หลักฐานว่า inventory ของ dealer จริงเป็น Long Gamma."
        )
    else:
        gamma_regime = (
            f"Net Gamma อยู่ที่ {_f(net_gex / 1_000_000, 2)}M เป็น Negative Gamma regime "
            "ซึ่งในเชิง model มีโอกาสเพิ่ม feedback ตามการเคลื่อนไหวของราคาและทำให้ volatility ขยายตัวเมื่อหลุดระดับสำคัญ; "
            "ยังไม่ใช่หลักฐานว่า dealer ถือ inventory ฝั่งใด."
        )

    flip_relation = ""
    if gamma_flip is not None and cfd is not None:
        flip_relation = (
            f" ราคาอยู่เหนือ Gamma Flip {_f(gamma_flip)}"
            if cfd > gamma_flip
            else f" ราคาอยู่ใต้ Gamma Flip {_f(gamma_flip)}"
            if cfd < gamma_flip
            else f" ราคาอยู่ตรง Gamma Flip {_f(gamma_flip)}"
        )

    wall_context = ""
    if put_wall is not None and call_wall is not None:
        if put_wall <= cfd <= call_wall:
            wall_context = (
                f" Put Wall {_f(put_wall)} ทำหน้าที่เป็นฐานและ Call Wall {_f(call_wall)} เป็นเพดานของพื้นที่ปะทะปัจจุบัน."
            )
        else:
            wall_context = f" Option Walls หลักคือ Put {_f(put_wall)} และ Call {_f(call_wall)}."

    basis_context = (
        f" Basis {_f(basis)} เป็นบริบทของการ mapping CFD/FUT ไม่ใช่สัญญาณทิศทาง"
        if basis is not None
        else ""
    )
    vol_context = (
        f" IV {_f(iv)}% กับ DTE {_f(dte)} วันบอกระดับ volatility และความไวต่อ expiry"
        if iv is not None and dte is not None
        else f" IV {_f(iv)}% เป็นบริบท volatility"
        if iv is not None
        else ""
    )

    if oi_put is not None or oi_call is not None:
        pieces = []
        if oi_put is not None:
            pieces.append(f"Put {oi_put:+,.0f}")
        if oi_call is not None:
            pieces.append(f"Call {oi_call:+,.0f}")
        oi_context = (
            f" รอบนี้ OI เปลี่ยน {' · '.join(pieces)} ซึ่งบอกว่ามีการเปลี่ยนแปลงสถานะ "
            "แต่ไม่สามารถระบุว่าใครเป็น aggressor หรือ buyer/seller สุทธิได้ จึงใช้เป็น evidence ร่วมกับราคาและตำแหน่ง strike เท่านั้น."
        )
    else:
        oi_context = (
            " ข้อมูล OI ที่เผยแพร่ใช้บอกการเปลี่ยนแปลงสถานะรวม ไม่สามารถระบุ buyer/seller "
            "สุทธิหรือ inventory ของ dealer จริงได้ จึงใช้เป็นบริบทประกอบ ไม่ใช่ direction เดี่ยว."
        )

    options_read = (
        f"{gamma_regime}{flip_relation}.{wall_context}"
        f" {basis_context}.{vol_context}.{oi_context}"
    ).replace("..", ".").strip()

    primary = execution.get("primary_setup") or {}
    if not primary:
        pending_orders = execution.get("pending_orders") or []
        if pending_orders:
            primary = pending_orders[0]

    trigger = _n(primary.get("trigger") if primary.get("trigger") is not None else primary.get("entry"))
    risk_status = str(
        primary.get("risk_status")
        or primary.get("risk_gate")
        or execution.get("risk_status")
        or ""
    ).upper()
    risk_warning = str(
        primary.get("risk_warning")
        or execution.get("risk_warning")
        or ""
    ).strip()

    if upper_test:
        confirmation = (
            f"รอ M15 ปิดเหนือ {_f(range_high)} และยืนรักษาระดับได้; "
            "ถ้าเบรกแล้ว reclaim กลับเข้า range ให้ตีความเป็น failed break และลดความเสี่ยงทันที."
        )
    elif lower_test:
        confirmation = (
            f"รอ M15 ปิดใต้ {_f(range_low)} และยืนต่ำกว่าระดับนั้นได้; "
            "ถ้าเกิด sweep แล้ว reclaim กลับเข้า range ให้ยกเลิกการไล่ตาม breakout."
        )
    elif trigger is not None:
        confirmation = f"ยึด trigger {_f(trigger)} จาก canonical execution plan และรอ price reaction ที่ระดับนั้นก่อนเข้า."
    else:
        confirmation = "ยังไม่มี trigger ที่พร้อมยืนยัน; รอ price reaction ที่ decision zone ก่อนเพิ่มความเสี่ยง."

    if risk_warning:
        risk_clause = f" Risk Gate ระบุว่า {risk_warning}"
    elif risk_status in {"RR_BELOW_MIN", "BLOCKED", "FAIL"}:
        risk_clause = " Risk Gate ยังไม่ผ่าน จึงควรรอจังหวะย่อ/retest หรือปรับขนาดสถานะแทนการไล่ราคา."
    else:
        risk_clause = " Execution ยังต้องให้เงื่อนไขของแผนผ่านก่อนเพิ่มความเสี่ยง."

    execution_read = f"{confirmation}{risk_clause}"

    return "\n\n".join(
        [
            f"<b>GOLD MARKET COMMENTARY — {_observed_local(parsed)} น.</b>\n"
            f"สถานะ: {status_label}\n"
            f"ราคา: CFD {_f(cfd)} · FUT {_f(fut)}"
            + (f" · Basis {_f(basis)}" if basis is not None else "")
            + (f" · IV {_f(iv)}%" if iv is not None else "")
            + (f" · DTE {_f(dte)}d" if dte is not None else ""),
            "<b>โครงสร้างตลาดและพฤติกรรมสภาพคล่อง (Market Structure & Liquidity)</b>\n"
            + structure_read
            + (
                f" จุดสภาพคล่องที่ใช้อ่าน execution ตอนนี้คือ{sweep_label.lower()}."
                if sweep_label and liquidity_gate == "SWEEP_DETECTED"
                else " Liquidity sweep ยังไม่ถือเป็นหลักฐานของ direction จนกว่าจะเห็น price reaction ที่สอดคล้อง."
            ),
            "<b>กลไกตลาดออปชันและภาวะ Gamma (Options Microstructure & Dealer Regime)</b>\n"
            + options_read,
            "<b>กลยุทธ์การเข้าทำและเงื่อนไขความเสี่ยง (Execution Playbook)</b>\n"
            + "<b>กลยุทธ์:</b> "
            + execution_read
            + (
                " เป้าหมายคือให้ execution สอดคล้องกับ thesis ไม่ใช่ให้ข่าวหรือ OI เป็นตัวสร้าง direction แยกจากโครงสร้างราคา."
            ),
        ]
    )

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
    event_state = ((parsed.get("raw_series") or {}).get("news_event") or {})
    action_rows = [
        item for item in (event_state.get("customer_card_alert_actions") or [])
        if isinstance(item, dict)
    ]
    source_rows = action_rows or [
        item for item in (parsed.get("news_context") or [])
        if isinstance(item, dict)
    ]

    rows = []
    for item in source_rows:
        impact = str(item.get("impact_tier") or item.get("impact") or item.get("event_priority") or "").upper()
        if impact not in {"HIGH", "MEDIUM", "CRITICAL"}:
            continue
        if not action_rows and not _news_fresh(item):
            continue
        rows.append(item)
        if len(rows) >= 5:
            break
    if not rows:
        return ""

    lines = ["<b>📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)</b>"]
    for item in rows:
        headline = str(item.get("headline") or item.get("title") or "US event").strip()
        impact = str(item.get("impact_tier") or item.get("impact") or item.get("event_priority") or "MEDIUM").upper()
        phase = str(item.get("event_phase") or item.get("phase") or "ติดตามราคา").strip()
        actual = item.get("actual")
        forecast = item.get("forecast")
        previous = item.get("previous")
        bias = str(item.get("gold_bias") or item.get("direction") or "").upper()
        headline_l = headline.lower()

        if actual not in (None, ""):
            numbers = f"ตัวเลขจริง: {actual}"
            if forecast not in (None, ""):
                numbers += f" (คาดการณ์: {forecast}"
                if previous not in (None, ""):
                    numbers += f" | ก่อนหน้า: {previous}"
                numbers += ")"
            elif previous not in (None, ""):
                numbers += f" | ก่อนหน้า: {previous}"
        elif forecast not in (None, ""):
            numbers = f"คาดการณ์: {forecast}"
            if previous not in (None, ""):
                numbers += f" | ก่อนหน้า: {previous}"
            numbers += " (รอประกาศจริง)"
        elif previous not in (None, ""):
            numbers = f"ก่อนหน้า: {previous} (รอประกาศจริง)"
        else:
            numbers = "ประเภท: ถ้อยแถลง/รายงาน ไม่มีตัวเลขคาดการณ์ล่วงหน้า"

        if re.search(r"speaks|speech|bessent|powell|federal reserve|treasury", headline_l):
            effect = "เป็นถ้อยแถลงหรือสัญญาณนโยบาย ตลาดจะตอบสนองต่อน้ำเสียงและทิศทางบอนด์ยีลด์มากกว่าตัวเลขเศรษฐกิจ."
            guidance = "หลีกเลี่ยงการเปิดสถานะระหว่างแถลง และรอให้ราคา/ยีลด์ยืนยันหลังตลาดรับข้อมูล."
        elif re.search(r"adp|nonfarm|payroll|employment|unemployment|cpi|ppi|pce|inflation", headline_l):
            effect = "ตัวเลขสูงกว่าคาดมักหนุน USD และกดดันทองคำระยะสั้น; ตัวเลขต่ำกว่าคาดมักเป็นแรงหนุนให้ทองคำ."
            guidance = "เทียบตัวเลขจริงกับคาดการณ์ แล้วใช้การตอบสนองของราคาและ Treasury yields เป็นตัวกรอง."
        elif re.search(r"api|crude|oil|inventory|statistical bulletin|energy", headline_l):
            effect = "สะท้อนอุปทานพลังงานและเงินเฟ้อทางอ้อม ผลต่อทองคำมักจำกัด เว้นแต่ข้อมูลจะเปลี่ยนมุมมองเงินเฟ้อหรือทิศทาง USD อย่างมีนัยสำคัญ."
            guidance = "ให้น้ำหนัก USD และ yields หลังตัวเลขมากกว่าข่าวน้ำมันโดยตรง."
        elif "BULL" in bias:
            effect = "หาก USD และ Treasury yields อ่อนลง จะเป็นแรงหนุนต่อทองคำ; ต้องดูการยืนของราคาหลังข่าว."
            guidance = "ใช้การตอบสนองของราคาเป็นตัวกรองก่อนตามแผน."
        elif "BEAR" in bias:
            effect = "หาก USD และ Treasury yields แข็งขึ้น จะกดดันทองคำ; ต้องดูการยอมรับของราคาหลังข่าว."
            guidance = "ใช้การตอบสนองของราคาเป็นตัวกรองก่อนตามแผน."
        else:
            effect = "ผลต่อทองคำขึ้นกับ USD และ Treasury yields หลังข้อมูลจริง จึงยังไม่ควรตีความทิศทางจากข่าวเพียงอย่างเดียว."
            guidance = "ใช้การตอบสนองของราคาเป็นตัวกรองก่อนตามแผน."

        stage_label = {
            "NEW": "ข่าวใหม่",
            "PRE_EVENT": "ใกล้ประกาศ",
            "RELEASED": "ตัวเลขออกแล้ว",
        }.get(phase.upper(), phase)
        lines.append(f"• {headline} [{impact} | {stage_label}]")
        lines.append(f"ข้อมูล: {numbers}")
        lines.append(f"ผลกระทบ: {effect}")
        lines.append(f"แนวทาง: {guidance}")
    return "\n\n".join(lines)


__all__ = ["render_market_commentary", "render_trade_plan", "render_macro_news"]
