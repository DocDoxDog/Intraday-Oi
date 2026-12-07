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
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    psych = raw.get("market_psychology") or {}
    price = state.get("price") or {}
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    levels = state.get("levels") or {}
    technical = state.get("technical") or {}
    liquidity = state.get("liquidity") or {}
    thesis = state.get("thesis") or {}

    current = _n(parsed.get("cfd_price")) or _n(price.get("cfd"))
    futures = _n(parsed.get("future_price")) or _n(price.get("futures"))
    basis = _n(parsed.get("basis_diff")) or _n(price.get("basis"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    iv_change = _n(vol.get("iv_change_1h"))
    skew = _n(vol.get("skew"))
    dte = _n(parsed.get("dte")) or _n(price.get("dte"))
    gex = _n(gamma.get("net_gex"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    gamma_flip = _n(gamma.get("gamma_flip")) or _n(gamma.get("gamma_pivot"))
    next_up = _n(levels.get("gamma_wall_up_next"))
    next_down = _n(levels.get("gamma_wall_down_next"))

    technical_m15 = technical.get("m15") or {}
    technical_m5 = technical.get("m5") or {}

    journey = psych.get("price_journey") or {}
    m15_j = (journey.get("timeframes") or {}).get("m15") or {}
    origin = _n(m15_j.get("origin_close"))
    move = _n(m15_j.get("move_from_origin"))

    wall_events = psych.get("wall_events") or []
    last_wall = wall_events[-1] if isinstance(wall_events, list) and wall_events else {}
    last_reaction = str(last_wall.get("reaction") or "").upper()
    last_wall_level = _n(last_wall.get("level"))

    squeeze = psych.get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "NOT_CONFIRMED").upper()
    squeeze_score = _n(squeeze.get("score"))

    positioning_events = psych.get("positioning_events") or []
    builds = [
        x for x in positioning_events
        if isinstance(x, dict)
        and _n(x.get("delta_oi")) is not None
        and _n(x.get("delta_oi")) > 0
    ]
    builds = sorted(
        builds,
        key=lambda x: abs(_n(x.get("delta_oi")) or 0),
        reverse=True,
    )[:2]

    intent = psych.get("positioning_intent") or {}
    market_game = intent.get("market_game") or {}

    flow_put = _n(flow.get("delta_oi_put"))
    flow_call = _n(flow.get("delta_oi_call"))
    if flow_put is None:
        flow_put = _n(flow.get("oi_change_put"))
    if flow_call is None:
        flow_call = _n(flow.get("oi_change_call"))

    evidence_dimensions = sum(bool(x) for x in (
        thesis,
        psych,
        gex is not None,
        iv is not None,
        support is not None or resistance is not None,
        flow,
        liquidity,
    ))
    fallback = str(ai_result.get("market_overview") or ai_result.get("what") or "").strip()
    if evidence_dimensions < 2 and fallback:
        why = str(ai_result.get("why") or "").strip()
        return f"{fallback} {why}".strip()

    paragraphs: list[str] = []

    # 1) One market argument. This replaces the old indicator-by-indicator opening.
    if isinstance(thesis, dict) and thesis.get("primary_thesis"):
        lead = str(thesis.get("primary_thesis")).strip()
        regime = _label_regime(thesis.get("regime"))
        execution = _label_execution(thesis.get("execution_state"))
        action = str(thesis.get("preferred_action") or "").strip()
        line = f"มุมมองหลัก: {lead}"
        line += f" ตอนนี้อยู่ในโหมด{regime} และ{execution}"
        if action:
            line += f" ดังนั้นแผนคือ {action}"
        paragraphs.append(line + ".")
    else:
        legacy_read = str(narrative.get("market_read") or "").strip() if isinstance(narrative, dict) else ""
        if legacy_read:
            paragraphs.append(legacy_read)
        elif current is not None:
            paragraphs.append(f"ตอนนี้ทองอยู่แถว {_f(current)} และกำลังรอให้ระดับสำคัญเป็นตัวเลือกทาง")
        else:
            paragraphs.append("รอบนี้ข้อมูลยังไม่พอสำหรับสรุป thesis หลัก")

    # 2) Explain the tape that actually supports the thesis.
    tape_bits: list[str] = []
    if origin is not None and current is not None and move is not None:
        direction = "ขึ้น" if move > 0 else "ลง" if move < 0 else "แทบไม่เปลี่ยน"
        tape_bits.append(
            f"ราคาทองเดินจาก {_f(origin)} มาที่ {_f(current)} เป็นการลงประมาณ {_f(abs(move))} จุดบน M15"
            if move < 0
            else f"ราคาทองเดินจาก {_f(origin)} มาที่ {_f(current)} เป็นการขึ้นประมาณ {_f(abs(move))} จุดบน M15"
            if move > 0
            else f"ราคาทองแทบไม่เปลี่ยนจาก {_f(origin)} มาที่ {_f(current)} บน M15"
        )
    if last_wall_level is not None and last_reaction:
        tape_bits.append(
            f"ล่าสุดที่ {_f(last_wall_level)} ราคา{_reaction_text(last_reaction)}"
        )
    m5_bos = str(technical_m5.get("bos") or "").strip()
    m15_bos = str(technical_m15.get("bos") or "").strip()
    if m5_bos or m15_bos:
        tape_bits.append(
            f"โครงสร้างสั้น M5={m5_bos or 'ยังไม่ชัด'} / M15={m15_bos or 'ยังไม่ชัด'}"
        )
    if support is not None and resistance is not None:
        tape_bits.append(
            f"โซนตัดสินใจตอนนี้ {_f(support)}–{_f(resistance)}"
        )
    if call_wall is not None or put_wall is not None:
        tape_bits.append(
            "Option Walls จริงอยู่ที่ "
            + (f"Put {_f(put_wall)}" if put_wall is not None else "Put —")
            + " / "
            + (f"Call {_f(call_wall)}" if call_wall is not None else "Call —")
        )
    next_nodes = []
    if next_up is not None and (resistance is None or abs(next_up - resistance) > 1e-9):
        next_nodes.append(f"ด้านบน {_f(next_up)}")
    if next_down is not None and (support is None or abs(next_down - support) > 1e-9):
        next_nodes.append(f"ด้านล่าง {_f(next_down)}")
    if next_nodes:
        tape_bits.append("node ถัดไปคือ " + " / ".join(next_nodes))
    if tape_bits:
        paragraphs.append("สิ่งที่ทำให้มุมมองนี้มีน้ำหนักคือ " + " และ ".join(tape_bits) + ".")

    # 3) Only the options evidence that changes the thesis.
    options_bits: list[str] = []
    if gex is not None:
        if gex > 0:
            options_bits.append(
                f"Gamma ยังเป็นบวก (Net GEX {_f(gex / 1_000_000)}M) ทำให้แรง hedge มีแนวโน้มช่วยชะลอการเร่งของราคา"
            )
        elif gex < 0:
            options_bits.append(
                f"Gamma เป็นลบ (Net GEX {_f(gex / 1_000_000)}M) ทำให้ถ้าราคาหลุดระดับสำคัญแล้วมีแรงตาม การเคลื่อนที่มีโอกาสถูกขยาย"
            )

    if iv is not None:
        iv_text = f"IV {_f(iv)}%"
        if iv_change is not None and iv_change != 0:
            iv_text += f" ({'เพิ่ม' if iv_change > 0 else 'ลด'} {_f(abs(iv_change))} จุดจาก 1H)"
        options_bits.append(iv_text)

    if flow_put is not None or flow_call is not None:
        oi_bits = []
        if flow_put is not None:
            oi_bits.append(f"Put {flow_put:+.0f}")
        if flow_call is not None:
            oi_bits.append(f"Call {flow_call:+.0f}")
        oi_text = "ด้าน OI รอบนี้: " + " / ".join(oi_bits) + " — ความหมายของการเพิ่ม/ลด OI คือ "
        if flow_put is not None and flow_call is not None and flow_put > 0 and flow_call > 0:
            oi_text += "มีการเพิ่มสถานะสองฝั่งพร้อมกัน มากกว่าจะใช้เป็นสัญญาณเลือกทาง"
        else:
            oi_text += "การเปลี่ยนแปลงยังต้องอ่านร่วมกับ price reaction และ IV"
        oi_text += " และ OI เองยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย จึงต้องดูว่าราคาและ IV ตอบสนองต่อระดับเหล่านี้อย่างไร"
        options_bits.append(oi_text)

    if builds:
        hotspots = []
        for item in builds:
            side = "Call" if str(item.get("side")).upper() == "CALL" else "Put"
            hotspots.append(
                f"{side} {_f(item.get('strike'))} ({_f(item.get('delta_oi'), 0)})"
            )
        options_bits.append("จุดที่ OI ขยับเด่นรอบนี้คือ " + ", ".join(hotspots))

    if gamma_flip is not None and current is not None:
        side = "เหนือ" if current >= gamma_flip else "ใต้"
        options_bits.append(f"Gamma Flip อยู่ที่ {_f(gamma_flip)} และราคาอยู่{side}ระดับนี้")

    if isinstance(market_game, dict) and market_game.get("dealer_mechanism"):
        options_bits.append(
            "ในมุม dealer เราอ่านได้แค่กลไกจาก Gamma: "
            + str(market_game.get("dealer_mechanism"))
            + " ไม่ใช่หลักฐานจาก inventory ของ dealer จริง"
        )
    if options_bits:
        paragraphs.append("ฝั่ง options ไม่ได้ให้ทิศทางแยกออกมาเอง แต่ช่วยอธิบายเกมนี้ว่า " + " ".join(options_bits) + ".")

    # 4) Contradiction + what changes the view, rather than a generic "two-sided scenarios" dump.
    contradictions = [
        str(x).strip()
        for x in (thesis.get("contradictions") or [])
        if str(x).strip()
    ]
    change = thesis.get("thesis_change") or {}
    if isinstance(change, dict):
        change_status = str(change.get("status") or "").upper()
        change_headline = str(change.get("headline") or "").strip()
        if change_status in {"VIEW_SHIFT", "REGIME_SHIFT", "EXECUTION_SHIFT"} and change_headline:
            contradictions.insert(0, change_headline)

    invalidation = thesis.get("invalidation") or {}
    bull = (thesis.get("bull_case") or {}).get("confirm") or []
    bear = (thesis.get("bear_case") or {}).get("confirm") or []

    risk_bits: list[str] = []
    if contradictions:
        risk_bits.append("สิ่งที่ยังค้าน thesis คือ " + " / ".join(contradictions[:2]))
    if invalidation.get("condition"):
        risk_bits.append("จุดเปลี่ยนของมุมมองคือ " + str(invalidation.get("condition")))
    if support is not None and resistance is not None:
        bull_text = str(bull[0]) if bull else f"ยืนเหนือ {_f(resistance)} แล้วรีเทสต์รับได้"
        bear_text = str(bear[0]) if bear else f"หลุด {_f(support)} แล้วรีเทสต์ไม่ผ่าน"
        risk_bits.append(f"ฝั่งขึ้นต้องเห็น {bull_text}; ฝั่งลงต้องเห็น {bear_text}")

    liquidity_gate = str(liquidity.get("gate") or "").upper()
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    if preferred_event and liquidity_gate != "SWEEP_DETECTED":
        wait_map = {
            "BUY_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งขาย",
        }
        risk_bits.append(
            wait_map.get(preferred_event, "กำลังรอเหตุการณ์ด้านสภาพคล่อง")
            + " เพื่อดูว่าการเคลื่อนที่ที่ขอบเป็นการรับจริงหรือแค่การกวาดแล้วกลับ"
        )
    elif liquidity and not preferred_event:
        risk_bits.append("สภาพคล่องยังไม่มี sweep ที่ชัดพอ จึงไม่ใช้เป็น trigger เดี่ยว")
    if liquidity_gate == "SWEEP_DETECTED":
        sweep_map = {
            "BUY_SIDE_SWEEP": "เพิ่งกวาด liquidity ฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "เพิ่งกวาด liquidity ฝั่งขาย",
        }
        risk_bits.append(
            sweep_map.get(preferred_event, "เพิ่งเกิด liquidity sweep")
            + " ดังนั้นต้องอ่าน acceptance/rejection หลังการกวาด ไม่ใช่เดาจากแท่งเดียว"
        )
    elif liquidity_gate == "SWEEP_PENDING":
        risk_bits.append("execution ยังรอ liquidity sweep เป็น gate จึงไม่ควรไล่ราคากลางทาง")

    if squeeze_status == "NOT_CONFIRMED" and squeeze_score is not None:
        risk_bits.append(f"Squeeze ยังไม่ยืนยัน ({squeeze_score:.0f}/5) จึงยังไม่ใช้เป็นเหตุผลหลักของการไล่ราคา")
    if squeeze_status in {"DEVELOPING", "CONFIRMED_PROXY", "SQUEEZE_FAILURE"}:
        if squeeze_status == "CONFIRMED_PROXY":
            risk_bits.append("Squeeze เริ่มมีหลักฐานรองรับ แต่ยังต้องดู acceptance ของราคา")
        elif squeeze_status == "DEVELOPING":
            risk_bits.append("Squeeze เริ่มก่อตัว แต่ยังไม่ครบจนใช้เป็นเหตุผลหลัก")
        elif squeeze_status == "SQUEEZE_FAILURE":
            risk_bits.append("Squeeze ก่อนหน้าถูกยกเลิกเพราะราคาไม่ยืนต่อ")
    elif squeeze_score is not None and squeeze_score >= 3:
        risk_bits.append(f"Squeeze evidence {squeeze_score:.0f}/5 เริ่มมีน้ำหนัก")

    if risk_bits:
        paragraphs.append("จุดที่ต้องระวังและสิ่งที่จะทำให้ผมเปลี่ยนมุมมองคือ " + " ".join(risk_bits) + ".")

    # 5) One short analyst conclusion. No repeated indicator summary.
    action = str(thesis.get("preferred_action") or "").strip()
    if not action:
        action = str(narrative.get("action") or "").strip()
    if action:
        paragraphs.append("ดังนั้นตอนนี้ " + action + ".")

    # Keep context at the end so Basis is not mistaken for a directional signal.
    context_bits: list[str] = []
    if basis is not None:
        context_bits.append(f"Basis {basis:+.2f}")
    if dte is not None:
        context_bits.append(f"DTE {_f(dte, 2)} วัน")
    if skew is not None:
        context_bits.append(f"skew {_f(skew)}")
    dex = _n((state.get("dex") or {}).get("net_dex"))
    if dex is not None:
        context_bits.append(f"DEX {_f(dex / 1_000_000)}M")
    if futures is not None and basis is not None:
        context_bits.append(f"FUT {_f(futures)}")
    if context_bits:
        paragraphs.append(
            "บริบทที่ใช้ประกอบ ไม่ใช่ signal แยก: " + " • ".join(context_bits) + "."
        )

    return "\n\n".join(x.strip() for x in paragraphs if x and x.strip())


def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Public presentation contract for the Telegram desk note."""
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
