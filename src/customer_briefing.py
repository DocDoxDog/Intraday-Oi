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


def _market_condition_label(
    state: dict[str, Any],
    cfd: float | None,
    range_low: float | None,
    range_high: float | None,
    net_gex: float | None,
    gamma_flip: float | None,
) -> str:
    """Map deterministic state into one customer-facing market condition."""
    liquidity = state.get("liquidity") or {}
    psychology = ((state.get("psychology") or {}) if isinstance(state.get("psychology"), dict) else {})
    squeeze = ((state.get("squeeze_playbook") or {}) if isinstance(state.get("squeeze_playbook"), dict) else {})
    thesis = ((state.get("thesis") or {}) if isinstance(state.get("thesis"), dict) else {})
    gate = str(liquidity.get("gate") or "").upper()
    psych_state = str(psychology.get("state") or "").upper()
    squeeze_status = str(squeeze.get("status") or "").upper()
    regime = str(thesis.get("regime") or "").upper()

    if "SQUEEZE" in squeeze_status or "SQUEEZE" in psych_state:
        return "ผันผวนเร่งตัว"
    if gate == "SWEEP_DETECTED" or "SWEEP" in psych_state or "SWEEP" in regime:
        return "กวาดสภาพคล่องแล้วรอดูแรงดึงกลับ"
    if cfd is not None and range_low is not None and range_high is not None and range_low < cfd < range_high:
        if net_gex is not None and net_gex > 0:
            return "แกว่งในกรอบ"
    if (
        cfd is not None
        and range_low is not None
        and range_high is not None
        and ((cfd > range_high) or (cfd < range_low))
    ):
        return "รอการยอมรับนอกกรอบ"
    if gamma_flip is not None and cfd is not None and net_gex is not None and net_gex < 0 and cfd < gamma_flip:
        return "ผันผวนเร่งตัว"
    return "แกว่งในกรอบ" if net_gex is not None and net_gex > 0 else "รอการยอมรับนอกกรอบ"


def _customer_copy_filter(text: str) -> str:
    """Last-mile guard against internal implementation vocabulary leaking to customers."""
    replacements = (
        (r"\bcanonical execution plan\b", "แผนการเข้าทำ"),
        (r"\bcanonical\b", "แผนหลัก"),
        (r"\bregime hypothesis\b", "ภาวะตลาด"),
        (r"\bmapping CFD/FUT\b", "การเทียบราคา CFD กับ Futures"),
        (r"\baggressor\b", "ผู้ที่เป็นฝ่ายเร่งซื้อขาย"),
        (r"\bevidence\b", "ข้อมูลประกอบ"),
        (r"\bthesis\b", "มุมมองหลัก"),
    )
    out = str(text or "")
    for pattern, replacement in replacements:
        out = re.sub(pattern, replacement, out, flags=re.IGNORECASE)
    out = re.sub(r"\bไม่ไล่ราคาในกลางกรอบ\.\s*ไม่ไล่ราคาในกลางกรอบ\.", "ไม่ไล่ราคาในกลางกรอบ.", out)
    out = re.sub(r"\s*สถานะตลาด:\s*[^.。]+[.。]", "", out)
    out = re.sub(r"\s*ส่วนต่าง\s+Futures-CFD\s+[+\-\d,\.]+\s*(?:ใช้เทียบระดับราคาสองตลาด)?[.。]?", "", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out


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
    raw_series = parsed.get("raw_series") or {}
    psychology = raw_series.get("market_psychology") or {}
    psychology_players = psychology.get("players") or {}
    strongest_hypothesis = psychology_players.get("strongest") or {}
    market_game = psychology_players.get("market_game") or {}
    squeeze = psychology.get("squeeze") or {}
    auction = state.get("auction") or raw_series.get("auction") or {}
    market_flow = state.get("market_flow") or state.get("flow_engine") or raw_series.get("market_flow") or {}
    expiry = raw_series.get("expiry_intelligence") or {}
    ai_thesis = ai_result.get("thesis") or {}
    ai_psychology = ai_result.get("psychology") or ai_result.get("crowd_trap") or {}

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
        tf: _trend((technical.get(tf) or {}).get("trend"))
        for tf in ("h4", "h1", "m15", "m5")
    }
    route_bias = str(
        execution.get("route_bias")
        or decision.get("structural_bias")
        or execution.get("bias")
        or decision.get("tactical_direction")
        or ""
    ).upper()
    bias_label = "Bullish Bias" if "BULL" in route_bias else "Bearish Bias" if "BEAR" in route_bias else "Balanced Bias"
    status_label = _direction_label(execution, state)
    execution_state = str(execution.get("state") or "WAIT").upper()
    if execution_state not in {"CONFIRMED", "TRIGGERED", "ENTERED"}:
        status_label = f"{status_label} · {bias_label}"

    upper_test = lower_test = inside_range = False
    if cfd is not None and range_low is not None and range_high is not None and range_high > range_low:
        span = range_high - range_low
        edge_buffer = max(2.0, span * 0.05)
        upper_test = cfd >= range_high - edge_buffer
        lower_test = cfd <= range_low + edge_buffer
        inside_range = range_low < cfd < range_high and not upper_test and not lower_test

    sweep_event = str(liquidity.get("preferred_event") or "").upper()
    sweep_label = {
        "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
        "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
    }.get(sweep_event)

    if upper_test:
        sweep_clause = f" มีการ{ sweep_label }แล้ว." if sweep_label and str(liquidity.get("gate") or "").upper() == "SWEEP_DETECTED" else ""
        structure_read = (
            f"ราคาทองคำขึ้นมาทดสอบขอบบนของกรอบ {_f(range_low)} – {_f(range_high)} "
            f"ที่ {_f(cfd)} โดย H1 {trends['h1']} / M5 {trends['m5']} ขณะที่ H4 {trends['h4']} "
            f"จุดตัดสินคือการยอมรับเหนือกรอบ (Range Acceptance) หรือการแหย่กวาดสภาพคล่อง (Liquidity Sweep) แล้วดึงกลับเข้าในกรอบ.{sweep_clause} "
            "จึงรอแท่ง M15 ปิดยืนเหนือขอบบนก่อนตามฝั่งซื้อ"
        )
    elif lower_test:
        structure_read = (
            f"ราคาทองคำกำลังทดสอบขอบล่างของกรอบ {_f(range_low)} – {_f(range_high)} ที่ {_f(cfd)} "
            f"โดย H1 {trends['h1']} / M5 {trends['m5']} ขณะที่ H4 {trends['h4']} "
            "จุดตัดสินคือการยอมรับใต้กรอบ หรือการกวาดสภาพคล่องแล้วดึงกลับเข้าในกรอบ "
            "จึงรอแท่ง M15 ปิดต่ำกว่าขอบล่างก่อนเพิ่มความเสี่ยง"
        )
    elif inside_range:
        structure_read = (
            f"ราคาทองคำยังอยู่ในกรอบ {_f(range_low)} – {_f(range_high)} ที่ {_f(cfd)} "
            f"โดย H4 {trends['h4']} / H1 {trends['h1']} และ M15 {trends['m15']} / M5 {trends['m5']} "
            "ตอนนี้ยังอยู่ในพื้นที่สะสม จึงให้น้ำหนักกับการทดสอบขอบกรอบมากกว่าการเลือกฝั่งจากราคากลาง; กลางกรอบยังไม่มี edge มากพอ จึงไม่ไล่ราคาในกลางกรอบ"
        )
    else:
        sweep_tail = f" ตอนนี้มี{ sweep_label }เป็นจุดที่ต้องติดตาม." if sweep_label and str(liquidity.get("gate") or "").upper() == "SWEEP_DETECTED" else ""
        structure_read = (
            f"ราคาทองคำอยู่ที่ {_f(cfd)} โดย H4 {trends['h4']} / H1 {trends['h1']} "
            f"และ M15 {trends['m15']} / M5 {trends['m5']} ให้รอการยอมรับหรือการปฏิเสธที่ระดับสำคัญก่อนเพิ่มความเสี่ยง.{sweep_tail}"
        )

    if net_gex is None:
        gamma_read = "ยังไม่มีค่า Net Gamma ที่เพียงพอสำหรับระบุภาวะตลาดจาก Gamma"
    elif net_gex > 0:
        gamma_read = (
            f"Net Gamma +{_f(net_gex / 1_000_000, 2)}M เป็น Positive Gamma "
            "จึงมักช่วยให้ราคาแกว่งกลับเข้าใกล้โซนสมดุลและชะลอการวิ่งแรง โดย Put Wall ทำหน้าที่เป็นฐาน "
            "และ Call Wall เป็นเพดานเมื่อราคาอยู่ระหว่างสองระดับ"
        )
    else:
        gamma_read = (
            f"Net Gamma {_f(net_gex / 1_000_000, 2)}M เป็น Negative Gamma "
            "จึงมีโอกาสขยายการเคลื่อนไหวเมื่อราคาหลุดระดับสำคัญ โดยเฉพาะเมื่อราคาอยู่ใต้ Gamma Flip"
        )

    flip_read = ""
    if gamma_flip is not None and cfd is not None:
        relation = "เหนือ" if cfd > gamma_flip else "ใต้" if cfd < gamma_flip else "ตรงกับ"
        flip_read = f" ราคาอยู่{relation} Gamma Flip {_f(gamma_flip)}"

    wall_read = ""
    if put_wall is not None and call_wall is not None:
        if put_wall <= cfd <= call_wall:
            wall_read = f" กรอบปะทะหลักคือ Put Wall {_f(put_wall)} – Call Wall {_f(call_wall)}"
        else:
            wall_read = f" ระดับสำคัญคือ Put Wall {_f(put_wall)} และ Call Wall {_f(call_wall)}"
    elif put_wall is not None:
        wall_read = f" Put Wall {_f(put_wall)} เป็นระดับรับหลัก"
    elif call_wall is not None:
        wall_read = f" Call Wall {_f(call_wall)} เป็นระดับต้านหลัก"

    basis_read = (
        f" ส่วนต่าง Futures-CFD {_f(basis)} ใช้เทียบระดับราคาสองตลาด"
        if basis is not None else ""
    )
    vol_read = ""
    if iv is not None:
        vol_read = f" IV {_f(iv)}%"
        if dte is not None:
            vol_read += f" และ DTE {_f(dte)} วัน ทำให้ต้องเผื่อความผันผวนและเวลาที่เหลือก่อนหมดอายุ"

    oi_parts = []
    if oi_put is not None:
        oi_parts.append(f"Put {oi_put:+,.0f}")
    if oi_call is not None:
        oi_parts.append(f"Call {oi_call:+,.0f}")
    oi_note = (
        "ข้อมูล OI เป็นยอดสะสมที่เผยแพร่ ใช้ประเมินแนวปะทะร่วมกับพฤติกรรมราคาเท่านั้น"
    )
    if oi_parts:
        oi_read = f" รอบนี้ OI เปลี่ยน {' · '.join(oi_parts)}. {oi_note}"
    else:
        oi_read = f" {oi_note}"

    news_rows = [
        item for item in (parsed.get("news_context") or [])
        if isinstance(item, dict)
        and str(item.get("impact_tier") or item.get("impact") or "").upper() in {"HIGH", "CRITICAL"}
        and _news_fresh(item)
    ]
    macro_clause = ""
    if news_rows:
        macro_clause = (
            f" ข่าวแรงที่ยัง active คือ {str(news_rows[0].get('headline') or news_rows[0].get('title') or 'US event').strip()} "
            "จึงไม่ควรตีความการ breakout จากราคาอย่างเดียว"
        )

    flow_read = ""
    flow_state = market_flow.get("state") or market_flow.get("bias") or auction.get("state") or auction.get("phase")
    if flow_state:
        flow_read = f" ภาพแรงซื้อขายระยะสั้นอยู่ในภาวะ {str(flow_state).replace('_', ' ')}."
    squeeze_status = str(squeeze.get("status") or "").upper()
    if squeeze_status and squeeze_status not in {"UNKNOWN", "NOT_CONFIRMED"}:
        squeeze_read = f" สัญญาณการเร่งตัวตอนนี้คือ {squeeze_status.replace('_', ' ').lower()}."
    else:
        squeeze_read = ""
    expiry_roll = ((expiry.get("comparison") or {}).get("front_to_next") or {})
    if expiry_roll.get("roll_candidate"):
        expiry_read = " มีหลักฐานการย้าย OI จากสัญญาหน้าไปสัญญาถัดไป จึงให้น้ำหนักกับสัญญาถัดไปมากขึ้นเมื่อสัญญาหน้าใกล้หมดอายุ."
    elif str((raw_series.get("expiration_rollover") or {}).get("active")).lower() == "true":
        expiry_read = " สัญญาหลักใกล้หมดอายุแล้ว จึงใช้สัญญาถัดไปเป็นตัวอ้างอิงหลักเพื่อไม่ให้ Gamma ช่วงท้ายสัญญาบิดเบือน."
    else:
        expiry_read = ""
    options_read = f"{gamma_read}.{flip_read}.{wall_read}.{vol_read}.{oi_read}{flow_read}{squeeze_read}{expiry_read}{macro_clause}".replace("..", ".").strip()

    psychology_state = str(psychology.get("state") or "").upper()
    if upper_test and net_gex is not None and net_gex > 0:
        psychology_read = (
            f"ราคากำลังจ่อ {_f(range_high)} และ Positive Gamma ยังเป็นแรงหน่วง "
            "จุดนี้มักกระตุ้น FOMO ให้ไล่ซื้อก่อนเห็น acceptance; ระวัง Liquidity Sweep เหนือขอบบนแล้วกลับเข้ากรอบ. "
            f"ถ้า M15 ปิดและยืนเหนือ {_f(range_high)} ได้จริง ฝั่งที่ชอร์ตสวน breakout มีโอกาสต้องปิดสถานะ ทำให้เกิด Short-Covering Pain Trade ไปหา node ถัดไป"
        )
    elif lower_test and net_gex is not None and net_gex > 0:
        psychology_read = (
            f"ราคากำลังจ่อขอบล่าง {_f(range_low)}; อย่ารีบ short จากความกลัวเพียงอย่างเดียว "
            "เพราะ Positive Gamma ยังมีโอกาสช่วยให้เกิดแรงเด้งและ stop hunt ใต้กรอบ. "
            f"ถ้า M15 ปิดต่ำกว่า {_f(range_low)} และรับราคาด้านล่างได้จริง จึงค่อยให้น้ำหนักกับแรงตามน้ำ"
        )
    elif strongest_hypothesis.get("read"):
        psychology_read = (
            f"ภาพจิตวิทยาที่เด่นสุดคือ {str(strongest_hypothesis.get('hypothesis') or 'POSITIONING_UNRESOLVED')}: "
            f"{str(strongest_hypothesis.get('read'))}. "
            f"เงื่อนไขยืนยันคือ {str(strongest_hypothesis.get('confirm_with') or 'price + IV + wall response')}; "
            f"เงื่อนไขยกเลิกคือ {str(strongest_hypothesis.get('invalidate_with') or 'ข้อมูลไม่สอดคล้อง')}"
        )
    elif market_game.get("read"):
        psychology_read = (
            f"{str(market_game.get('read'))}. "
            f"วิธีเล่นของระบบคือ {str(market_game.get('our_action') or 'รอ price reaction ก่อนเลือกฝั่ง')}"
        )
    elif ai_psychology:
        psychology_read = str(ai_psychology.get("read") or ai_psychology.get("summary") or ai_psychology).strip()
    elif psychology_state:
        psychology_read = f"สถานะ crowd/market psychology ตอนนี้คือ {psychology_state.replace('_', ' ')}; ใช้ price reaction เป็นตัวตัดสิน ไม่ไล่ตามอารมณ์ตลาด"
    else:
        psychology_read = "ยังไม่มีหลักฐานด้าน crowd psychology ที่แข็งแรงพอ จึงไม่เดา FOMO หรือ pain trade จาก OI อย่างเดียว"
    if ai_thesis:
        thesis_text = ai_thesis.get("summary") or ai_thesis.get("read") or ai_thesis.get("thesis")
        if thesis_text and not psychology_read.startswith(str(thesis_text).strip()):
            psychology_read = f"{str(thesis_text).strip()} {psychology_read}"

    condition = _market_condition_label(state, cfd, range_low, range_high, net_gex, gamma_flip)

    primary = execution.get("primary_setup") or {}
    if not primary:
        pending = execution.get("pending_orders") or []
        primary = pending[0] if pending else {}

    trigger = _n(primary.get("trigger") if primary.get("trigger") is not None else primary.get("entry"))
    risk_status = str(primary.get("risk_status") or primary.get("risk_gate") or execution.get("risk_status") or "").upper()
    if upper_test:
        confirmation = f"รอแท่ง M15 ปิดเหนือ {_f(range_high)} เพื่อยืนยันการเบรกกรอบบน; หากปิดไม่ผ่านและราคากลับเข้าในกรอบ ให้ยกเลิกฝั่งซื้อ"
        invalidation = f"ยกเลิกเมื่อราคากลับเข้าใต้ {_f(range_high)} หลังการเบรก"
    elif lower_test:
        confirmation = f"รอแท่ง M15 ปิดใต้ {_f(range_low)} เพื่อยืนยันการหลุดกรอบล่าง; หาก reclaim กลับเข้าในกรอบ ให้ยกเลิกฝั่งขาย"
        invalidation = f"ยกเลิกเมื่อราคากลับขึ้นเหนือ {_f(range_low)} หลังการหลุด"
    elif trigger is not None:
        confirmation = f"รอราคาแตะ {_f(trigger)} แล้วให้ M15 ยืนยันพฤติกรรมราคาที่ระดับนั้น"
        invalidation = "ยกเลิกเมื่อโครงสร้างที่ใช้เป็นจุดเข้าไม่อยู่แล้ว"
    else:
        confirmation = "ยังไม่มีจุดเข้าที่พร้อมยืนยัน จึงรอ price reaction ที่ระดับสำคัญ"
        invalidation = "ยกเลิกเมื่อกรอบหรือระดับตัดสินถูกทำลาย"

    risk_clause = (
        "แผนยังอยู่ในสถานะรอ เพราะ R:R แรกไม่ผ่านเกณฑ์"
        if risk_status in {"RR_BELOW_MIN", "BLOCKED", "FAIL"}
        else "เมื่อเงื่อนไขผ่านจึงค่อยเพิ่มขนาดความเสี่ยง"
    )

    result = "\n\n".join(
        [
            f"<b>GOLD MARKET COMMENTARY — {_observed_local(parsed)} น.</b>\n"
            f"สถานะ: {status_label}\n"
            f"ราคา: CFD {_f(cfd)} · FUT {_f(fut)}"
            + (f" · Basis {_f(basis)}" if basis is not None else "")
            + (f" · IV {_f(iv)}%" if iv is not None else "")
            + (f" · DTE {_f(dte)}d" if dte is not None else ""),
            "<b>โครงสร้างราคาและสภาพคล่อง</b>\n"
            + structure_read,
            "<b>มุมมองออปชันและภาวะ Gamma</b>\n"
            + options_read,
            "<b>จิตวิทยาตลาดและกับดักรายย่อย</b>\n"
            + psychology_read,
            "<b>กลยุทธ์การเข้าทำและเงื่อนไขความเสี่ยง</b>\n"
            + f"<b>กลยุทธ์:</b> {confirmation}. {invalidation}. {risk_clause}. "
            "วินัย: ไม่ chase แท่งแรกหลัง breakout; รอ acceptance/retest ก่อนเพิ่มความเสี่ยง",
        ]
    )
    return _customer_copy_filter(result)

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


def _wall_tag(target: float | None, gamma: dict[str, Any]) -> str:
    if target is None:
        return ""
    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    if call_wall is not None and abs(target - call_wall) <= 0.25:
        return " · Call Wall"
    if put_wall is not None and abs(target - put_wall) <= 0.25:
        return " · Put Wall"
    return ""


def render_trade_plan(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    execution = _execution(parsed, ai_result)
    active = execution.get("active_trade_state") or (parsed.get("raw_series") or {}).get("active_trade_state") or {}
    if isinstance(active, dict) and str(active.get("status") or "").upper() in {"RUNNING", "TP1_SECURED", "TRAILING"}:
        side = str(active.get("side") or "").upper()
        title = "BUY" if side.startswith("LONG") else "SELL"
        emoji = "🟢" if title == "BUY" else "🔴"
        entry = _n(active.get("entry"))
        current = _n(active.get("current_price") or parsed.get("cfd_price"))
        original_stop = _n(active.get("original_stop"))
        active_stop = _n(active.get("active_stop"))
        unrealized_points = _n(active.get("unrealized_points"))
        unrealized_r = _n(active.get("unrealized_r"))
        hit_tps = [int(x) for x in (active.get("hit_tps") or []) if str(x).isdigit()]
        targets = list(active.get("targets") or [])[:4]
        rr = list(active.get("rr") or [])[:4]
        lines = [
            "<b>🔄 ACTIVE TRADE UPDATE — XAUUSD</b>",
            f"สถานะ: {str(active.get('status')).replace('_', ' ')}"
            + (f" · {unrealized_r:+.2f}R" if unrealized_r is not None else "")
            + (f" · แผนต้นฉบับรอบ: {_observed_local({'observed_at': active.get('origin_as_of')})} น." if active.get("origin_as_of") else ""),
            f"{emoji} <b>{title} @ <code>{_display(entry)}</code></b>"
            + (f" · ราคาปัจจุบัน <code>{_display(current)}</code>" if current is not None else "")
            + (f" · {unrealized_points:+.1f} จุด" if unrealized_points is not None else ""),
            f"• Original SL : <code>{_display(original_stop)}</code>"
            + (f" → Updated SL : <code>{_display(active_stop)}</code>" if active_stop is not None else ""),
        ]
        for i, target in enumerate(targets, 1):
            rr_text = f" ({_n(rr[i-1]):.2f}R)" if i-1 < len(rr) and _n(rr[i-1]) is not None else ""
            marker = " ✅ HIT" if i in hit_tps else " ⏳"
            lines.append(f"• TP{i} : <code>{_display(target)}</code>{rr_text}{marker}")
        if active.get("early_exit"):
            lines.append(f"⚠️ EARLY EXIT / TRAIL SL: {str(active.get('early_exit_reason') or 'โครงสร้างสวนทาง')} ")
        elif 1 in hit_tps and active_stop == entry:
            lines.append("• จัดการออเดอร์: TP1 ถูกแตะแล้ว — SL เลื่อนมาที่ Breakeven เพื่อถือลุ้น TP ต่อ")
        else:
            lines.append("• จัดการออเดอร์: ถือแผนเดิมต่อ ตราบใดที่ Active SL และโครงสร้างยังไม่ถูกทำลาย")
        return "\n".join(lines)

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

    state = str(execution.get("state") or primary.get("state") or "WAIT").upper()
    if (
        not pending
        and str(primary.get("state") or "").upper() not in {"NO_TRADE", "DATA_INSUFFICIENT"}
        and primary.get("trigger") is not None
        and primary.get("stop") is not None
    ):
        targets = [x for x in (primary.get("targets") or []) if x is not None][:4]
        if targets:
            side = str(primary.get("side") or "").upper()
            route = str(primary.get("route") or "").upper()
            order_type = (
                "BUY_LIMIT" if route == "LONG_SUPPORT"
                else "BUY_STOP" if side.startswith("LONG")
                else "SELL_LIMIT" if route == "SELL_REJECTION"
                else "SELL_STOP"
            )
            pending = [{
                "role": "PRIMARY",
                "side": primary.get("side"),
                "order_type": primary.get("order_type") or order_type,
                "entry": primary.get("trigger") or primary.get("entry_reference") or primary.get("entry"),
                "stop": primary.get("stop"),
                "targets": targets,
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
        rr = list(order.get("rr") or [])
        rr1 = _n(rr[0]) if rr else None
        risk_state = str(order.get("risk_status") or "").upper()
        if risk_state in {"WARNING", "RR_BELOW_MIN", "BLOCKED", "FAIL"}:
            reason = str(order.get("risk_warning") or risk_state).upper()
            if "RR_BELOW_MIN" in reason and rr1 is not None:
                risk_warning = f"R:R1 = {rr1:.2f} (ต่ำกว่าเกณฑ์)"
            elif rr1 is not None and rr1 < 1.0:
                risk_warning = f"R:R1 = {rr1:.2f} (ต่ำกว่าเกณฑ์)"
            else:
                risk_warning = str(order.get("risk_warning") or "เงื่อนไขความเสี่ยงยังไม่ผ่าน")
            break

    header = [
        "<b>🎯 TRADE PLAN — XAUUSD</b>",
        f"สถานะ: {state_label} ({state})" + (f" · ⚠️ {risk_warning}" if risk_warning else ""),
        f"ใช้ได้ถึง: {_valid_until(parsed)}",
    ]
    if not pending:
        header.append("ยังไม่มี Pending Order ที่พร้อมใช้งาน; รอระดับตัดสินถัดไป")
        return "\n".join(header)

    gamma = (_state(parsed).get("gamma") or _state(parsed).get("gex") or {})
    for idx, order in enumerate(pending[:2]):
        side = str(order.get("side") or "").upper()
        title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else side
        emoji = "🟢" if title == "BUY" else "🔴" if title == "SELL" else "⚪"
        order_type = str(order.get("order_type") or "").replace("_", " ")
        entry = _n(order.get("entry"))
        stop = _n(order.get("stop"))
        risk = abs(entry - stop) if entry is not None and stop is not None else None
        entry_display = _display(order.get("entry"))
        stop_display = _display(order.get("stop"))
        header.append(f"{emoji} <b>{order_type or f'{title} STOP'} : <code>{entry_display}</code></b>")
        header.append(f"• SL : <code>{stop_display}</code>" + (f" ({risk:.1f} จุด)" if risk is not None else ""))
        targets = list(order.get("targets") or [])[:4]
        rr = list(order.get("rr") or [])
        for i, target in enumerate(targets, 1):
            value = _n(target)
            reward = _n(rr[i - 1]) if i - 1 < len(rr) else None
            reward_text = f" ({reward:.2f}R" if reward is not None else " ("
            reward_text += _wall_tag(value, gamma) + ")" if reward is not None else ")"
            if reward is None:
                reward_text = _wall_tag(value, gamma)
            header.append(
                f"• TP{i} : <code>{_display(value)}</code>"
                + (reward_text if reward_text.strip(" ()") else "")
            )
        event = str(order.get("preferred_liquidity_event") or "").upper()
        event_label = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(event)
        if event_label:
            header.append(f"• ก่อนเข้า: ต้องเห็น{event_label}ตามเงื่อนไขของแผน")
        barriers = [
            item for item in (order.get("intervening_levels") or [])
            if isinstance(item, dict) and item.get("price") is not None
        ]
        if barriers:
            barrier_text = " · ".join(
                f"{str(item.get('role') or 'ระดับสำคัญ')} {_f(item.get('price'))}"
                for item in barriers[:3]
            )
            header.append(f"• ระหว่างทาง: {barrier_text}")

        if idx == 0 and len(pending) > 1:
            header.append("—")

    header.extend([
        "เงื่อนไขบริหารออเดอร์:",
        "• ตั้ง SL ทันทีที่เปิดสถานะ และเลื่อน SL มาจุดเข้าเมื่อถึง TP1",
        "• ยกเลิกแผนเมื่อโครงสร้างที่ใช้เป็นเงื่อนไขถูกยกเลิก",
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
    seen_news: set[tuple[str, str]] = set()
    for item in source_rows:
        impact = str(item.get("impact_tier") or item.get("impact") or item.get("event_priority") or "").upper()
        if impact not in {"HIGH", "MEDIUM", "CRITICAL"}:
            continue
        if not action_rows and not _news_fresh(item):
            continue
        currency = str(item.get("currency") or item.get("ccy") or item.get("country") or "").strip().upper()
        headline = str(item.get("headline") or item.get("title") or "").strip()
        normalized_headline = re.sub(r"[^a-z0-9ก-๙]+", " ", headline.lower()).strip()
        news_key = (currency, normalized_headline)
        if not normalized_headline or news_key in seen_news:
            continue
        seen_news.add(news_key)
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
