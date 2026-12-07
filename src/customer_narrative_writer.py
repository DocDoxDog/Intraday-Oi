"""Deterministic human desk article for the Gold OI bot.

The customer note is thesis-first. It does not print every available metric.
It selects only the evidence that materially supports or challenges the current
market thesis, then ends with the condition that would change the view and the
preferred action.
"""
from __future__ import annotations

from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _f(value: Any, digits: int = 2) -> str:
    n = _n(value)
    return f"{n:,.{digits}f}" if n is not None else "—"


def _label_execution(value: Any) -> str:
    return {
        "CONFIRMED": "ยืนยันจังหวะแล้ว",
        "WAIT_CONFIRMATION": "รอการยืนยันจากราคา",
        "WAIT_LIQUIDITY": "รอ liquidity gate",
        "WAIT_TRIGGER": "รอ trigger",
        "WAIT": "รอดู",
    }.get(str(value or "").upper(), "รอดู")


def _label_regime(value: Any) -> str:
    return {
        "RANGE": "กรอบ",
        "TREND": "เทรนด์",
        "TRANSITION": "เปลี่ยนผ่าน",
        "EXPANSION": "กำลังขยายตัว",
    }.get(str(value or "").upper(), "ตลาดยังไม่ชัด")


def _reaction_text(reaction: str) -> str:
    return {
        "ACCEPT_UP": "ยอมรับเหนือระดับ",
        "REJECT_UP": "ขึ้นไปทดสอบแล้วถูกกดกลับ",
        "ACCEPT_DOWN": "ยอมรับต่ำกว่าระดับ",
        "REJECT_DOWN": "หลุดไปทดสอบแล้วมีแรงรับกลับ",
    }.get(reaction, "มีปฏิกิริยาที่ระดับ")


def _human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Synthesize one connected desk thesis from price, options, psychology and execution evidence."""
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    psych = state.get("psychology") or state.get("market_psychology") or raw.get("market_psychology") or {}
    thesis = state.get("thesis") or {}
    price_state = state.get("price") or {}
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}
    liquidity = state.get("liquidity") or {}
    decision = state.get("decision") or {}
    squeeze_plan = state.get("squeeze_playbook") or raw.get("squeeze_playbook") or {}

    current = _n(parsed.get("cfd_price")) or _n(price_state.get("cfd"))
    futures = _n(parsed.get("future_price")) or _n(price_state.get("futures"))
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff")) or _n(price_state.get("basis"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    iv_change = _n(vol.get("iv_change_1h"))
    skew = _n(vol.get("skew"))
    dte = _n(parsed.get("dte")) or _n(price_state.get("dte"))
    gex = _n(gamma.get("net_gex"))
    dex = _n((state.get("dex") or {}).get("net_dex"))
    gamma_flip = _n(gamma.get("gamma_flip")) or _n(gamma.get("gamma_pivot"))
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    next_up = _n(levels.get("gamma_wall_up_next"))
    next_down = _n(levels.get("gamma_wall_down_next"))

    m15 = technical.get("m15") or {}
    m5 = technical.get("m5") or {}
    h4 = technical.get("h4") or {}
    h1 = technical.get("h1") or {}
    m15_trend = str(m15.get("trend") or "").lower()
    m5_trend = str(m5.get("trend") or "").lower()
    h4_trend = str(h4.get("trend") or "").lower()
    h1_trend = str(h1.get("trend") or "").lower()
    m15_bos = str(m15.get("bos") or "").lower()
    m5_bos = str(m5.get("bos") or "").lower()
    m15_sweep = str(m15.get("sweep") or "").lower()
    m5_sweep = str(m5.get("sweep") or "").lower()
    m15_rsi = _n(m15.get("rsi14"))
    m5_rsi = _n(m5.get("rsi14"))

    journey = psych.get("price_journey") or {}
    m15_journey = (journey.get("timeframes") or {}).get("m15") or {}
    origin = _n(m15_journey.get("origin_close"))
    move = _n(m15_journey.get("move_from_origin"))
    wall_events = psych.get("wall_events") or []
    last_wall = wall_events[-1] if wall_events else {}
    reaction = str(last_wall.get("reaction") or "").upper()
    reaction_level = _n(last_wall.get("level"))

    put_change = _n(flow.get("delta_oi_put"))
    call_change = _n(flow.get("delta_oi_call"))
    put_change = put_change if put_change is not None else _n(flow.get("oi_change_put"))
    call_change = call_change if call_change is not None else _n(flow.get("oi_change_call"))

    squeeze = psych.get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "NOT_CONFIRMED").upper()
    squeeze_score = _n(squeeze.get("score"))
    squeeze_plan_status = str(squeeze_plan.get("status") or "").upper()
    squeeze_action = str(squeeze_plan.get("action") or "").upper()
    squeeze_zone = squeeze_plan.get("retest_zone") or {}

    positioning = psych.get("positioning_events") or []
    builds = sorted(
        [x for x in positioning if isinstance(x, dict) and (_n(x.get("delta_oi")) or 0) != 0],
        key=lambda x: abs(_n(x.get("delta_oi")) or 0),
        reverse=True,
    )[:2]

    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    dealer_mechanism = str(((psych.get("positioning_intent") or {}).get("market_game") or {}).get("dealer_mechanism") or "").strip()

    # One thesis: identify the level currently controlling price before reading indicators.
    primary = str(
        thesis.get("primary")
        or thesis.get("primary_thesis")
        or thesis.get("market_read")
        or ""
    ).strip()
    if not primary:
        primary = str(narrative.get("market_read") or ai_result.get("market_overview") or ai_result.get("what") or "").strip()
    if not primary:
        primary = "ตลาดยังไม่มีหลักฐานมากพอให้เลือกฝั่งเดียว"

    level_text = ""
    if reaction_level is not None and reaction:
        level_text = f"ระดับ {_f(reaction_level)} มีปฏิกิริยาล่าสุดคือ{_reaction_text(reaction)}"
    elif current is not None and resistance is not None and abs(current - resistance) <= max(_n(m15.get("atr14")) or 0.0, 1.0) * 0.35:
        level_text = f"ราคากำลังชนต้าน {_f(resistance)}"
    elif current is not None and support is not None and abs(current - support) <= max(_n(m15.get("atr14")) or 0.0, 1.0) * 0.35:
        level_text = f"ราคากำลังทดสอบรับ {_f(support)}"
    elif support is not None and resistance is not None:
        level_text = f"ราคายังอยู่ในกรอบ {_f(support)}–{_f(resistance)}"

    trend_text = ""
    if h4_trend and h1_trend and h4_trend != h1_trend:
        trend_text = f"H4 {h4_trend} แต่ H1 {h1_trend} ทำให้ภาพใหญ่ยังค้านกัน"
    elif m15_trend:
        trend_text = f"M15 {m15_trend} และ M5 {m5_trend or 'unknown'} เป็นตัวบอกจังหวะระยะสั้น"

    opening = f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ {primary.rstrip('.')}."
    if level_text:
        opening += f" {level_text}"
    if trend_text:
        opening += f" {trend_text}."

    # Price journey comes first; options explain the reaction rather than lead it.
    journey_bits = []
    if origin is not None and current is not None and move is not None:
        direction = "ขึ้น" if move > 0 else "ลง" if move < 0 else "แทบไม่เปลี่ยน"
        journey_bits.append(f"ราคาทองเดินจาก {_f(origin)} มาที่ {_f(current)} เป็นการ{direction}ประมาณ {_f(abs(move))} จุดบน M15")
    if m15_bos or m5_bos:
        m15_label = {"bullish_bos":"BOS ขึ้น","bearish_bos":"BOS ลง","none":"ยังไม่มี BOS"}.get(m15_bos, "ยังไม่มี BOS")
        m5_label = {"bullish_bos":"BOS ขึ้น","bearish_bos":"BOS ลง","none":"ยังไม่มี BOS"}.get(m5_bos, "ยังไม่มี BOS")
        journey_bits.append(f"M15 {m15_label} / M5 {m5_label}")
    sweeps = []
    if m15_sweep not in {"", "none"}:
        sweeps.append(f"M15 sweep {m15_sweep.replace('_',' ')}")
    if m5_sweep not in {"", "none"}:
        sweeps.append(f"M5 sweep {m5_sweep.replace('_',' ')}")
    if sweeps:
        journey_bits.append(" และ ".join(sweeps))

    option_bits = []
    if call_change is not None or put_change is not None:
        flow_parts = []
        if put_change is not None:
            flow_parts.append(f"Put {put_change:+.0f}")
        if call_change is not None:
            flow_parts.append(f"Call {call_change:+.0f}")
        if put_change is not None and call_change is not None:
            if put_change > 0 and call_change > 0:
                oi_meaning = "สองฝั่งเพิ่มพร้อมกัน จึงอ่านเป็นการเพิ่ม exposure สองฝั่งมากกว่าจะรีบตีความเป็นซื้อหรือขาย"
            elif put_change < 0 and call_change < 0:
                oi_meaning = "สองฝั่งลดพร้อมกัน จึงเห็นการลด exposure มากกว่าจะใช้ชี้ทิศทางเดี่ยว"
            else:
                oi_meaning = "สองฝั่งเคลื่อนไหวคนละทาง จึงต้องดูตำแหน่ง strike และ price reaction ประกอบ"
            option_bits.append("ด้าน OI รอบนี้ " + " / ".join(flow_parts) + f" ซึ่ง {oi_meaning}")
            option_bits.append("ความหมายของการเพิ่ม/ลด OI ต้องอ่านร่วมกับตำแหน่ง strike, price reaction, Gamma และ IV ไม่ใช่ใช้ OI เดี่ยวเพื่อบอกทิศทาง")
        else:
            option_bits.append("OI รอบนี้ " + " / ".join(flow_parts) + " แต่ข้อมูลยังไม่ครบพอจะสรุป aggressor")

    if gex is not None:
        if gex > 0:
            option_bits.append(f"Gamma บวก {gex/1_000_000:+.2f}M ช่วยกดความเร็วเมื่อราคาเข้าใกล้ wall")
        elif gex < 0:
            option_bits.append(f"Gamma ลบ {gex/1_000_000:+.2f}M ทำให้เมื่อหลุดระดับสำคัญแล้ว move มีโอกาสขยาย")

    if gamma_flip is not None and current is not None:
        option_bits.append(f"Gamma Flip {_f(gamma_flip)} และราคาปัจจุบันอยู่ {'เหนือ' if current >= gamma_flip else 'ใต้'} ระดับนี้")

    if call_wall is not None and put_wall is not None:
        option_bits.append(f"Option Walls จริงอยู่ที่ Put {_f(put_wall)} / Call {_f(call_wall)}")

    if iv is not None:
        if iv_change is not None and iv_change > 0.15:
            option_bits.append(f"IV {iv:.2f}% กำลังขยาย จึงมี volatility เข้ามาช่วยเร่ง")
        elif iv_change is not None and iv_change < -0.15:
            option_bits.append(f"IV {iv:.2f}% กำลังลด จึงยังไม่มี volatility มาช่วยเร่ง")
        else:
            option_bits.append(f"IV {iv:.2f}% ยังไม่เปลี่ยนแรงพอจะเป็นตัวเร่งหลัก")

    if skew is not None and abs(skew) > 0.5:
        option_bits.append(f"Skew {skew:+.2f} บอกว่าความเสี่ยงสองฝั่งเริ่มไม่สมดุล แต่ไม่ใช้เดี่ยวเป็น trigger")

    if dex is not None and abs(dex) > 1:
        option_bits.append(f"DEX {dex/1_000_000:+.2f}M ใช้ยืนยันแรง delta flow แต่ไม่แทน price confirmation")

    if builds:
        hotspots = []
        for item in builds:
            side = "Call" if str(item.get("side") or "").upper() == "CALL" else "Put"
            strike = _n(item.get("strike"))
            delta_oi = _n(item.get("delta_oi"))
            if strike is not None and delta_oi is not None:
                hotspots.append(f"{side} {_f(strike)} ({delta_oi:+.0f})")
        if hotspots:
            option_bits.append("จุดที่ OI ขยับเด่นคือ " + " และ ".join(hotspots))

    if next_up is not None:
        option_bits.append(f"ถ้าผ่านระดับต้านนี้ node ถัดไปอยู่ที่ {_f(next_up)}")
    if next_down is not None:
        option_bits.append(f"ถ้าหลุดระดับรับนี้ node ถัดไปอยู่ที่ {_f(next_down)}")
    if dealer_mechanism:
        option_bits.append(f"ในมุม dealer มีสมมติฐานว่า{dealer_mechanism} แต่ไม่ถือเป็นหลักฐาน inventory ของ dealer จริง")

    mechanism = "ภาพจากราคาคือ " + ("; ".join(journey_bits) if journey_bits else "ยังไม่มี price-path evidence เพิ่มเติม") + "."
    if option_bits:
        mechanism += " ฝั่ง options สนับสนุนภาพนี้ว่า " + " ; ".join(option_bits) + "."
        mechanism += " OI/ΔOI ใช้บอกการเปลี่ยนแปลงของสถานะ; ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขายจาก OI เพียงอย่างเดียว."
    if squeeze_plan_status in {"TRIGGERED", "DEVELOPING", "FAILED"}:
        mechanism += f" Squeeze engine อ่านสถานะเป็น {squeeze_plan_status.lower()} และให้ action {squeeze_action or 'WAIT'} ไม่ได้แปลว่าเกิด squeeze แล้วต้องไล่ราคา."

    # Conflict + liquidity + squeeze are treated as one execution gate.
    conflicts = [str(x).strip() for x in (thesis.get("contradictions") or []) if str(x).strip()]
    if not conflicts and h4_trend and h1_trend and h4_trend != h1_trend:
        conflicts.append(f"H4 {h4_trend} กับ H1 {h1_trend} ยังไม่ตรงกัน")
    gate = str(liquidity.get("gate") or "").upper()
    preferred = str(liquidity.get("preferred_event") or "").upper()
    gate_text = ""
    if gate in {"WAITING", "SWEEP_PENDING", "WAIT_LIQUIDITY"}:
        if preferred == "SELL_SIDE_SWEEP":
            gate_text = "กำลังรอการกวาดสภาพคล่องฝั่งขาย แล้วค่อยดู acceptance/rejection"
        elif preferred == "BUY_SIDE_SWEEP":
            gate_text = "กำลังรอการกวาดสภาพคล่องฝั่งซื้อ แล้วค่อยดู acceptance/rejection"
        else:
            gate_text = "สภาพคล่องยังไม่ผ่าน execution gate จึงไม่ควรไล่ราคากลางทาง"
    elif gate == "SWEEP_DETECTED":
        gate_text = "เกิด liquidity sweep แล้ว แต่ต้องดู acceptance/rejection ต่อก่อนถือว่าทางนั้นชนะ"

    squeeze_text = ""
    if squeeze_status not in {"", "NOT_CONFIRMED"}:
        squeeze_text = f"squeeze อยู่สถานะ {squeeze_status.replace('_',' ').lower()}"
        if squeeze_score is not None:
            squeeze_text += f" ({squeeze_score:.0f}/5)"
    else:
        squeeze_text = "squeeze ยังไม่ยืนยัน"

    invalidation = thesis.get("invalidation") or {}
    invalidation_text = str(invalidation.get("condition") or "").strip()
    if not invalidation_text:
        if support is not None and resistance is not None:
            invalidation_text = f"ยืนเหนือ {_f(resistance)} แล้วรีเทสต์ไม่หลุด หรือหลุด {_f(support)} แล้วรีเทสต์ไม่ผ่าน"
        else:
            invalidation_text = "M5 ทำโครงสร้างตรงข้ามกับ thesis"

    conflict_text = ""
    if conflicts:
        conflict_text = " สิ่งที่ยังค้านคือ " + " / ".join(conflicts[:2]) + "."
    squeeze_playbook_text = ""
    if squeeze_plan_status == "TRIGGERED":
        if squeeze_action == "MOMENTUM_ENTRY":
            squeeze_playbook_text = "Squeeze ผ่านเงื่อนไขพอสำหรับตาม momentum ได้ แต่ห้ามไล่เมื่อราคาห่างจากจุด break เกิน chase limit"
        elif isinstance(squeeze_zone, dict) and _n(squeeze_zone.get("low")) is not None and _n(squeeze_zone.get("high")) is not None:
            squeeze_playbook_text = (
                f"Squeeze ผ่านฝั่ง momentum แล้วแต่จุดที่ปลอดภัยกว่าคือรอ retest "
                f"{str(squeeze_zone.get('type') or 'RETEST')} {_f(_n(squeeze_zone.get('low')))}–{_f(_n(squeeze_zone.get('high')))}"
            )
    elif squeeze_plan_status == "DEVELOPING":
        if isinstance(squeeze_zone, dict) and _n(squeeze_zone.get("low")) is not None and _n(squeeze_zone.get("high")) is not None:
            squeeze_playbook_text = (
                f"Squeeze กำลังก่อตัว; ยังไม่กดตามทันที ให้รอ retest {str(squeeze_zone.get('type') or 'RETEST')} "
                f"{_f(_n(squeeze_zone.get('low')))}–{_f(_n(squeeze_zone.get('high')))} หรือรอ M5 acceptance เพิ่ม"
            )
        else:
            squeeze_playbook_text = "Squeeze กำลังก่อตัว; รอ M5 acceptance และ wall retest ก่อน"
    elif squeeze_plan_status == "FAILED":
        squeeze_playbook_text = "Squeeze ก่อนหน้าถือว่าล้มเหลวเพราะราคากลับเข้าฝั่งเดิมของระดับ break"
    risk_text = f"{conflict_text} Execution gate: {gate_text or 'รอให้ราคาแสดง acceptance/rejection ที่ระดับสำคัญ'}. {squeeze_text.capitalize()}."
    if squeeze_playbook_text:
        risk_text += " " + squeeze_playbook_text + "."
    risk_text += f" สิ่งที่จะทำให้ผมเปลี่ยนมุมมองคือ {invalidation_text}."

    action = str(thesis.get("preferred_action") or narrative.get("action") or decision.get("preferred_action") or "").strip()
    if not action:
        if current is not None and support is not None and resistance is not None and support < current < resistance:
            action = "รอขอบกรอบ — ไม่ไล่ราคากลางกรอบ"
        else:
            action = "รอให้ราคาเลือกทางแล้วค่อยตาม confirmation"
    conclusion = f"ดังนั้น {action.rstrip('.')}."

    context = []
    if basis is not None:
        context.append(f"Basis {basis:+.2f}")
    if futures is not None:
        context.append(f"FUT {_f(futures)}")
    if iv is not None:
        context.append(f"IV {iv:.2f}%")
    if dte is not None:
        context.append(f"DTE {_f(dte,2)}")
    footer = "บริบท: " + " • ".join(context) if context else ""

    return "\n\n".join(x for x in (opening, mechanism, risk_text, conclusion, footer) if x)
def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Public presentation contract for the Telegram desk note."""
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
