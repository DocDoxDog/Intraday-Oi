"""Deterministic human desk article for the Gold OI bot.

The article is deliberately written as a market note, not a telemetry dump.
It connects price -> structure -> gamma -> IV -> OI -> liquidity -> squeeze ->
psychology, while keeping participant identity as a hypothesis rather than a fact.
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


def _trend(value: Any) -> str:
    v = str(value or "").lower()
    return {"bullish": "ขาขึ้น", "bull": "ขาขึ้น", "up": "ขาขึ้น",
            "bearish": "ขาลง", "bear": "ขาลง", "down": "ขาลง"}.get(v, "ยังไม่ชัด")


def _first(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ""):
            return value
    return None


def _wall_name(level: float | None, current: float | None) -> str:
    if level is None or current is None:
        return "ระดับสำคัญ"
    return "ต้าน" if level > current else "รับ"


def _human_article(parsed: dict[str, Any], narrative: dict[str, Any], ai_result: dict[str, Any]) -> str:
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
    dex = state.get("dex") or {}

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

    h4 = _trend((technical.get("h4") or {}).get("trend"))
    h1 = _trend((technical.get("h1") or {}).get("trend"))
    m15 = technical.get("m15") or {}
    m5 = technical.get("m5") or {}

    journey = psych.get("price_journey") or {}
    m15_j = (journey.get("timeframes") or {}).get("m15") or {}
    origin = _n(m15_j.get("origin_close"))
    move = _n(m15_j.get("move_from_origin"))
    recent_high = _n(m15_j.get("recent_high"))
    recent_low = _n(m15_j.get("recent_low"))

    squeeze = psych.get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "NOT_CONFIRMED")
    squeeze_score = _n(squeeze.get("score"))
    squeeze_direction = str(squeeze.get("direction") or "MIXED").lower()

    # Thesis-first customer layer. The deep evidence below remains available,
    # but readers now see one argument + action before the indicator detail.
    thesis = state.get("thesis") or {}

    wall_events = list(psych.get("wall_events") or [])
    last_wall = wall_events[-1] if wall_events else {}
    last_reaction = str(last_wall.get("reaction") or "")
    last_wall_level = _n(last_wall.get("level"))

    positioning = list(psych.get("positioning_events") or [])
    builds = [x for x in positioning if _n(x.get("delta_oi")) is not None and _n(x.get("delta_oi")) > 0]
    builds = sorted(builds, key=lambda x: abs(_n(x.get("delta_oi")) or 0), reverse=True)[:4]

    dealer = psych.get("dealer") or {}
    dealer_regime = str(dealer.get("regime") or "")
    trapped = str((psych.get("players") or {}).get("trapped_side") or "UNKNOWN")

    # Sparse-data fallback: keep a clean analyst overview when the deterministic
    # packet contains fewer than two independent evidence dimensions. Do not
    # fabricate structure just because a current price exists.
    evidence_dimensions = sum(bool(x) for x in (
        psych,
        gex is not None,
        iv is not None,
        support is not None or resistance is not None,
        flow,
        liquidity,
    ))
    fallback_overview = str(ai_result.get("market_overview") or ai_result.get("what") or "").strip()
    if evidence_dimensions < 2 and fallback_overview:
        fallback_why = str(ai_result.get("why") or "").strip()
        if fallback_why and fallback_why not in fallback_overview:
            return fallback_overview + " " + fallback_why
        return fallback_overview

    # 1. Start with the tape, not the indicator.
    if current is not None and origin is not None and move is not None:
        direction = "ขึ้น" if move > 0 else "ลง" if move < 0 else "แทบไม่เปลี่ยน"
        opening = (
            f"รอบนี้ราคาทองเดินจาก {_f(origin)} มาที่ {_f(current)} "
            f"เป็นการเดินทางฝั่ง{direction}ประมาณ {_f(abs(move))} จุดบน M15"
        )
    elif current is not None:
        if support is not None and resistance is not None and support < current < resistance:
            opening = f"ตอนนี้ราคาทองยังอยู่ในกรอบ {_f(support)}–{_f(resistance)}"
        elif resistance is not None and current > resistance:
            opening = f"ตอนนี้ราคาทองอยู่เหนือแนวต้านใกล้สุด {_f(resistance)}"
        elif support is not None and current < support:
            opening = f"ตอนนี้ราคาทองอยู่ใต้แนวรับใกล้สุด {_f(support)}"
        else:
            opening = f"ตอนนี้ราคาทองอยู่แถว {_f(current)}"
    else:
        opening = "รอบนี้ข้อมูลราคายังไม่พอสำหรับเล่าเส้นทางของตลาด"

    if h4 != "ยังไม่ชัด" or h1 != "ยังไม่ชัด":
        opening += f" โดย H4 ยังอยู่ฝั่ง{h4} ส่วน H1 อยู่ฝั่ง{h1}"
    if recent_low is not None and recent_high is not None:
        opening += f" ช่วงที่เพิ่งผ่านอยู่ประมาณ {_f(recent_low)}–{_f(recent_high)}"
    paragraphs = []
    if isinstance(thesis, dict) and thesis.get("primary_thesis"):
        primary = str(thesis.get("primary_thesis")).strip()
        execution_key = str(thesis.get("execution_state") or "WAIT").upper().strip()
        regime_key = str(thesis.get("regime") or "").upper().strip()
        execution_labels = {
            "CONFIRMED": "ยืนยันจังหวะแล้ว",
            "WAIT_CONFIRMATION": "รอการยืนยันจากราคา",
            "WAIT_LIQUIDITY": "รอ liquidity gate",
            "WAIT_TRIGGER": "รอ trigger",
            "WAIT": "รอดู",
        }
        regime_labels = {
            "RANGE": "กรอบ",
            "TREND": "เทรนด์",
            "TRANSITION": "เปลี่ยนผ่าน",
            "EXPANSION": "กำลังขยายตัว",
        }
        execution = execution_labels.get(execution_key, "รอดู")
        regime = regime_labels.get(regime_key)
        action = str(thesis.get("preferred_action") or "").strip()
        lead = f"มุมมองหลัก: {primary}"
        if regime:
            lead += f" ตอนนี้อยู่ในโหมด{regime}"
        lead += f" และ{execution}"
        if action:
            lead += f" แผนคือ {action}"
        paragraphs.append(lead + ".")
        contradictions = [str(x).strip() for x in (thesis.get("contradictions") or []) if str(x).strip()]
        invalidation = thesis.get("invalidation") or {}
        if contradictions:
            paragraphs.append("สิ่งที่ยังขัดกับมุมมองนี้: " + " / ".join(contradictions[:2]) + ".")
        if isinstance(invalidation, dict) and invalidation.get("condition"):
            paragraphs.append("จุดเปลี่ยนของมุมมอง: " + str(invalidation.get("condition")) + ".")
    paragraphs.append(opening + ".")

    # 2. Explain why the current area matters.
    structure = []
    if support is not None and resistance is not None:
        if current is not None and current > resistance:
            structure.append(f"ราคาขึ้นเหนือแนวต้านใกล้สุด {_f(resistance)} แล้ว")
        elif current is not None and current < support:
            structure.append(f"ราคาหลุดแนวรับใกล้สุด {_f(support)} แล้ว")
        else:
            structure.append(f"กรอบที่ตลาดกำลังตัดสินใจคือ {_f(support)}–{_f(resistance)}")
    elif call_wall is not None or put_wall is not None:
        structure.append(
            "Option Wall ที่เห็นตอนนี้คือ "
            + (f"Put {_f(put_wall)}" if put_wall is not None else "Put —")
            + " / "
            + (f"Call {_f(call_wall)}" if call_wall is not None else "Call —")
        )
    if gamma_flip is not None:
        side = "เหนือ" if current is not None and current >= gamma_flip else "ใต้"
        structure.append(f"Gamma Flip อยู่ที่ {_f(gamma_flip)} และราคาอยู่{side}ระดับนี้")
    if last_wall_level is not None and last_reaction:
        reaction_text = {
            "ACCEPT_UP": "ทดสอบแล้วปิดเหนือระดับ",
            "REJECT_UP": "ขึ้นไปทดสอบแต่ถูกกดกลับ",
            "ACCEPT_DOWN": "หลุดแล้วปิดต่ำกว่าระดับ",
            "REJECT_DOWN": "ลงไปทดสอบแต่มีแรงรับกลับ",
        }.get(last_reaction, "มีปฏิกิริยาที่ระดับ")
        structure.append(f"ล่าสุดที่ {_f(last_wall_level)} ราคา{reaction_text}")
    if structure:
        paragraphs.append("จุดสำคัญไม่ได้อยู่ที่ตัวเลขตัวเดียว แต่อยู่ที่ว่าราคาทำอะไรเมื่อเจอระดับเหล่านี้: " + " ".join(structure) + ".")
    if call_wall is not None or put_wall is not None:
        wall_text = (
            "Option Walls จริงอยู่ที่ "
            + (f"Put {_f(put_wall)}" if put_wall is not None else "Put —")
            + " / "
            + (f"Call {_f(call_wall)}" if call_wall is not None else "Call —")
        )
        paragraphs.append(wall_text + " ส่วนแนวรับ/แนวต้านสำหรับการตัดสินใจยังใช้ reaction boundaries แยกกัน")

    # 3. Gamma is the mechanism, not a directional signal.
    gex_change_1h = _n(((state.get("history") or {}).get("1h") or {}).get("gex"))
    if gex is not None:
        if gex > 0:
            gamma_text = (
                f"ตอนนี้ Gamma อยู่ฝั่งบวก (Net GEX {_f(gex/1_000_000)}M) "
                "จึงมีแนวโน้มที่การ hedge จะช่วยต้านการเร่งของราคา ทำให้การเด้งกลับเข้าหาระดับกลางหรือการแกว่งรอบ Wall เกิดได้ง่ายกว่า"
            )
        else:
            gamma_text = (
                f"ตอนนี้ Gamma อยู่ฝั่งลบ (Net GEX {_f(gex/1_000_000)}M) "
                "ดังนั้นถ้าราคาหลุดระดับสำคัญแล้วมีแรงตาม การ hedge มีโอกาสซ้ำเติมทิศทาง ทำให้ระยะวิ่งขยายเร็วขึ้น"
            )
        paragraphs.append(gamma_text + ".")
    if gex_change_1h is not None and gex_change_1h != 0:
        change_word = "ดีขึ้น" if gex_change_1h > 0 else "ลดลง"
        paragraphs.append(f"Gamma {change_word} {_f(gex_change_1h / 1_000_000):s}M จากราว 1 ชั่วโมงก่อน")
    if dealer_regime:
        dealer_phrase = {
            "POSITIVE_GAMMA": "ภาพนี้สอดคล้องกับตลาดที่มีแรงดูดกลับมากกว่าการไล่ราคา",
            "NEGATIVE_GAMMA": "ภาพนี้สอดคล้องกับตลาดที่ถ้าหลุดแล้วมีโอกาสวิ่งต่อแรงขึ้น",
        }.get(dealer_regime, "")
        if dealer_phrase:
            paragraphs.append(dealer_phrase + " แต่ Net GEX เป็นแบบจำลอง positioning ไม่ใช่การเห็น inventory ของ dealer จริง.")

    # 4. IV tells whether the market is paying for movement.
    if iv is not None:
        iv_sentence = f"IV อยู่ที่ {_f(iv)}%"
        if iv_change is not None:
            if iv_change > 0:
                iv_sentence += f" และเพิ่มขึ้นประมาณ {_f(iv_change)} จุดจากราว 1 ชั่วโมงก่อน"
            elif iv_change < 0:
                iv_sentence += f" และลดลงประมาณ {_f(abs(iv_change))} จุดจากราว 1 ชั่วโมงก่อน"
            else:
                iv_sentence += " และแทบไม่เปลี่ยนจากรอบก่อน"
        if skew is not None:
            iv_sentence += f" ขณะที่ skew อยู่ที่ {_f(skew)}"
        iv_sentence += " สิ่งที่ต้องดูต่อคือราคาเดินไปพร้อมกับ IV หรือไม่: ถ้าราคาเบรกและ IV ขยาย แรงของการเคลื่อนที่น่าเชื่อกว่าการเบรกที่เกิดพร้อม IV ยุบ"
        paragraphs.append(iv_sentence + ".")

    # 5. OI is positioned as a map, then resolved with price response.
    put_change = _n(flow.get("delta_oi_put"))
    call_change = _n(flow.get("delta_oi_call"))
    if put_change is None:
        put_change = _n(flow.get("oi_change_put"))
    if call_change is None:
        call_change = _n(flow.get("oi_change_call"))
    if put_change is not None or call_change is not None:
        parts = []
        if put_change is not None:
            parts.append(f"Put {put_change:+.0f}")
        if call_change is not None:
            parts.append(f"Call {call_change:+.0f}")
        oi_sentence = "ด้าน OI รอบนี้ " + " / ".join(parts)
        if put_change is not None and call_change is not None and put_change > 0 and call_change > 0:
            oi_sentence += " เพิ่มพร้อมกัน จึงเห็นการวางสถานะสองฝั่งมากกว่าจะเรียกว่าตลาดเลือกทางใดทางหนึ่ง"
        oi_sentence += " ตัวเลขนี้บอกว่าจุดไหนกำลังมีการเปลี่ยน positioning แต่ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขายจาก OI ตัวมันเอง ต้องใช้ price reaction และ IV มาช่วยแยกสมมติฐาน"
        paragraphs.append(oi_sentence + ".")

    if builds:
        labels = []
        for item in builds:
            side = "Call" if str(item.get("side")) == "CALL" else "Put"
            strike = _f(item.get("strike"))
            delta = _n(item.get("delta_oi"))
            labels.append(f"{side} {_f(strike)} ({delta:+.0f})")
        paragraphs.append("จุดที่น่าจับตาจากการเพิ่ม OI คือ " + ", ".join(labels) + " เพราะอยู่ใกล้ระดับที่ราคากำลังตัดสินใจ." )

    intent_packet = psych.get("positioning_intent") or {}
    strongest_intent = intent_packet.get("strongest") or {}
    market_game = intent_packet.get("market_game") or {}
    if market_game.get("read"):
        game_text = str(market_game.get("read"))
        if strongest_intent.get("strike") is not None and strongest_intent.get("hypothesis"):
            game_text += f" จุดที่เด่นสุดคือ {str(strongest_intent.get('side') or '').title()} {_f(strongest_intent.get('strike'))} ({str(strongest_intent.get('hypothesis')).replace('_', ' ').lower()})"
        if market_game.get("our_action"):
            game_text += " ดังนั้นวิธีเล่นคือ " + str(market_game.get("our_action"))
        paragraphs.append("ความหมายของการเพิ่ม/ลด OI รอบนี้: " + game_text + ".")
    if strongest_intent.get("dealer_mechanism"):
        paragraphs.append(
            "ในมุม dealer เราอ่านได้แค่กลไกจาก Gamma: " + str(strongest_intent.get("dealer_mechanism"))
            + " ไม่ใช่หลักฐานว่า dealer ตั้งใจดันหรือกดราคา"
        )

    # 6. Squeeze: separate confirmed proxy from a real tape read.
    if squeeze_status == "CONFIRMED_PROXY":
        sq = "ตอนนี้เงื่อนไข squeeze ในเชิงโครงสร้างค่อนข้างครบ"
    elif squeeze_status == "DEVELOPING":
        sq = "ตอนนี้เริ่มมีลักษณะ squeeze แต่ยังไม่ครบพอจะเรียกว่ากำลังเกิดเต็มตัว"
    elif squeeze_status == "SQUEEZE_FAILURE":
        sq = "มีสัญญาณว่าแรง squeeze ที่เกิดก่อนหน้าถูกยกเลิก เพราะราคาไม่สามารถรักษาการเบรกไว้ได้"
    else:
        sq = "ตอนนี้ยังไม่เห็นหลักฐานมากพอสำหรับ squeeze"
    if squeeze_score is not None:
        sq += f" (คะแนนหลักฐาน {squeeze_score:.0f}/5"
        if squeeze_direction in {"up", "down"}:
            sq += f", เอนทาง{('ขึ้น' if squeeze_direction == 'up' else 'ลง')}"
        sq += ")"
    sq += " โดยระบบใช้ Gamma + การขยายของช่วงราคา + โครงสร้าง M5/M15 + การผ่าน Wall เป็นตัวประกอบ; มันไม่ใช่การเห็น forced buying/selling โดยตรง"
    paragraphs.append(sq + ".")

    # 7. Liquidity and psychology: describe the game, not imaginary actors.
    liquidity_paragraph_added = False
    if liquidity.get("preferred_event") and str(liquidity.get("gate") or "").upper() != "SWEEP_DETECTED":
        preferred = str(liquidity.get("preferred_event") or "").upper()
        waiting_text = {
            "BUY_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งขาย",
        }.get(preferred, "กำลังรอเหตุการณ์ด้านสภาพคล่อง")
        paragraphs.append(waiting_text + " เพื่อดูว่าการเคลื่อนที่ที่ขอบเป็นการรับจริงหรือแค่การเก็บสภาพคล่อง")
        liquidity_paragraph_added = True

    if str(liquidity.get("gate") or "").upper() == "SWEEP_DETECTED":
        sweep_text = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(str(liquidity.get("preferred_event") or "").upper(), "กวาดสภาพคล่อง")
        paragraphs.append(
            f"ช่วงสั้นมีการ{sweep_text}แล้ว จุดสำคัญหลังจากนั้นคือดูว่าราคายืนต่อได้หรือถูกดึงกลับเข้าโซนเดิม"
        )
        liquidity_paragraph_added = True

    if liquidity and not liquidity_paragraph_added:
        paragraphs.append(
            "ตัวกรองสภาพคล่องรอบนี้ยังไม่มีเหตุการณ์ sweep ที่ชัดพอ "
            "จึงใช้ price + Wall response เป็นตัวตัดสินก่อนเลือกทาง"
        )

    m5_bos = str(m5.get("bos") or "")
    m15_bos = str(m15.get("bos") or "")
    liquidity_gate = str(liquidity.get("gate") or "").upper()
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    if liquidity_gate == "SWEEP_DETECTED":
        sweep_text = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(preferred_event, "กวาดสภาพคล่อง")
        paragraphs.append(
            f"ช่วงสั้นมีการ{sweep_text}แล้ว จุดสำคัญหลังจากนั้นคือดูว่าราคายืนต่อได้หรือถูกดึงกลับเข้าโซนเดิม"
        )

    m5_sweep = str(m5.get("sweep") or "")
    if m5_sweep.lower() not in {"", "none"}:
        paragraphs.append(
            f"M5 เพิ่งให้ข้อมูลเรื่องสภาพคล่องว่า {m5_sweep.replace('_', ' ')}; "
            "หลังการกวาด จุดสำคัญไม่ใช่แท่งที่กวาด แต่คือราคายืนต่อได้หรือถูกดึงกลับเข้าโซนเดิม"
        )
        liquidity_paragraph_added = True
    if m5_bos.lower() not in {"", "none"} or m15_bos.lower() not in {"", "none"}:
        paragraphs.append(
            f"โครงสร้างระยะสั้นตอนนี้ M5 = {m5_bos or 'ยังไม่ชัด'} และ M15 = {m15_bos or 'ยังไม่ชัด'} "
            "จึงใช้โครงสร้างนี้เป็นตัวกรองว่าการเคลื่อนที่จาก Wall เป็นการเดินหน้าจริงหรือแค่ไส้เทียน"
        )

    if trapped == "POSSIBLE_CALL_TRAP":
        paragraphs.append("ถ้าฝั่ง Call ถูกทดสอบแล้วราคากลับลงต่ำกว่า node เดิม ภาพที่ต้องระวังคือคนที่ตาม breakout ติดอยู่ด้านบน; จุดแก้เกมคือการ reclaim ให้ได้อีกครั้ง ไม่ใช่เดาว่าใครเป็นคนซื้อ Call.")
    elif trapped == "POSSIBLE_PUT_TRAP":
        paragraphs.append("ถ้าฝั่ง Put ถูกทดสอบแล้วราคากลับขึ้นเหนือ node เดิม ภาพที่ต้องระวังคือคนที่ตาม breakdown ติดอยู่ด้านล่าง; จุดแก้เกมคือการ reclaim ให้ได้อีกครั้ง ไม่ใช่เดาว่าใครเป็นคนซื้อ Put.")

    # 8. Two-sided conclusion, written like an analyst rather than a signal generator.
    paths = []
    if call_wall is not None:
        up_target = next_up
        text = f"ด้านบน ถ้าราคายืนเหนือ {_f(call_wall)} และการรีเทสต์รับอยู่"
        if up_target is not None:
            text += f" เป้าหมายถัดไปคือ {_f(up_target)}"
        text += " ซึ่งจะทำให้ฝั่งขึ้นมีหลักฐานเพิ่ม"
        paths.append(text)
    if put_wall is not None:
        down_target = next_down
        text = f"ด้านล่าง ถ้าราคาหลุด {_f(put_wall)} แล้วรีเทสต์ไม่ผ่าน"
        if down_target is not None:
            text += f" เป้าหมายถัดไปคือ {_f(down_target)}"
        text += " ซึ่งจะเปลี่ยนภาพเป็นการยอมรับราคาที่ต่ำกว่า"
        paths.append(text)
    if paths:
        paragraphs.append("ดังนั้นเกมตอนนี้มีสองด้าน: " + " ขณะเดียวกัน ".join(paths) + ". ถ้าทั้งสองฝั่งยังถูกปฏิเสธและราคากลับเข้ากลางกรอบซ้ำ ๆ ตลาดยังอยู่ในโหมดแกว่ง ไม่ใช่โหมดไล่เทรนด์.")

    # 9. Basis / DEX / expiry are context, not separate signals.
    context_bits = []
    if basis is not None and futures is not None:
        context_bits.append(f"Basis {basis:+.2f}")
    if _n(dex.get("net_dex")) is not None:
        context_bits.append(f"DEX {_f(dex.get('net_dex')/1_000_000)}M")
    if dte is not None:
        context_bits.append(f"DTE {_f(dte, 2)} วัน")
    if context_bits:
        paragraphs.append(
            "บริบทเพิ่มเติมคือ " + " • ".join(context_bits) +
            " โดยเฉพาะเมื่อ DTE เหลือน้อย ระดับจาก options สามารถเปลี่ยนเร็ว จึงให้น้ำหนัก snapshot ล่าสุดมากกว่าภาพเก่า"
        )

    return "\n\n".join(x.strip() for x in paragraphs if x and x.strip())


def build_human_article(parsed: dict[str, Any], narrative: dict[str, Any], ai_result: dict[str, Any]) -> str:
    """Public presentation contract for the Telegram desk note."""
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
