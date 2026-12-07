"""Human-readable desk article assembled from deterministic customer evidence.

# presentation-v2: natural desk-note voice, two-sided map, source-bound evidence.

This module changes presentation only. It never creates prices, signals, targets,
or causal claims that are not already present in the canonical state.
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


def _trend(state: dict[str, Any], tf: str) -> str:
    return str(((state.get("technical") or {}).get(tf) or {}).get("trend") or "").lower()


def _thai_trend(value: str) -> str:
    return {
        "bullish": "ขาขึ้น",
        "bull": "ขาขึ้น",
        "up": "ขาขึ้น",
        "bearish": "ขาลง",
        "bear": "ขาลง",
        "down": "ขาลง",
    }.get(value, "ยังไม่ชัด")


def _legacy_fallback(ai_result: dict[str, Any]) -> str:
    """Keep legacy analyst evidence when the canonical state is too sparse."""
    parts = []
    for key in ("market_overview", "what", "why"):
        value = str(ai_result.get(key) or "").strip()
        if value:
            parts.append(value)
    if not parts:
        value = str(ai_result.get("liquidity_story") or "").strip()
        if value:
            parts.append(value)
    text = " | ".join(parts)
    if not text:
        return ""
    text = text.replace("บริเวณ UNKNOWN", "").replace("UNKNOWN", "—")
    text = text.replace("BUY_SIDE_SWEEP", "กวาดสภาพคล่องฝั่งซื้อ")
    text = text.replace("SELL_SIDE_SWEEP", "กวาดสภาพคล่องฝั่งขาย")
    return " ".join(text.split()).strip()



def _market_story_article(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str | None:
    """Customer-facing market story driven by the deterministic psychology packet."""
    raw = parsed.get("raw_series") or {}
    psychology = raw.get("market_psychology") or {}
    if not psychology or psychology.get("status") not in {"VALID", "PARTIAL"}:
        return None

    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or {}
    levels = state.get("levels") or {}
    current = _n(parsed.get("cfd_price")) or _n((state.get("price") or {}).get("cfd"))
    if current is None:
        return None

    market_map = ai_result.get("market_map") if isinstance(ai_result.get("market_map"), dict) else {}
    supports = [_n(x) for x in (market_map.get("structural_support_nodes") or []) if _n(x) is not None]
    resistances = [_n(x) for x in (market_map.get("structural_resistance_nodes") or []) if _n(x) is not None]

    def below(values: list[float]) -> float | None:
        xs = [x for x in values if x < current]
        return max(xs) if xs else None

    def above(values: list[float]) -> float | None:
        xs = [x for x in values if x > current]
        return min(xs) if xs else None

    support = below(supports)
    resistance = above(resistances)
    if support is None:
        x = _n(levels.get("support_current"))
        support = x if x is not None and x < current else None
    if resistance is None:
        x = _n(levels.get("resistance_current"))
        resistance = x if x is not None and x > current else None

    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    wall_cluster = (
        put_wall is not None and call_wall is not None
        and abs(put_wall - call_wall) < 0.25
    )

    journey = psychology.get("price_journey") or {}
    m15 = (journey.get("timeframes") or {}).get("m15") or {}
    m5 = (journey.get("timeframes") or {}).get("m5") or {}
    wall_events = psychology.get("wall_events") or []
    last_wall = wall_events[-1] if wall_events else {}
    structure = psychology.get("structure_events") or []
    positioning = psychology.get("positioning_events") or []
    dealer = psychology.get("dealer") or {}
    players = psychology.get("players") or {}
    squeeze = psychology.get("squeeze") or {}
    h4 = _thai_trend(_trend(state, "h4"))
    h1 = _thai_trend(_trend(state, "h1"))
    iv = _n(parsed.get("vol")) or _n((state.get("volatility") or {}).get("iv"))
    dte = _n(parsed.get("dte"))

    story: list[str] = []

    origin = _n(m15.get("origin_close")) or _n(m5.get("origin_close"))
    high = _n(m15.get("recent_high")) or _n(m5.get("recent_high"))
    low = _n(m15.get("recent_low")) or _n(m5.get("recent_low"))
    move = _n(m15.get("move_from_origin")) if m15 else _n(m5.get("move_from_origin"))
    if origin is not None and move is not None:
        direction = "ขึ้น" if move > 0 else "ลง" if move < 0 else "ทรงตัว"
        text = f"PRICE JOURNEY — ราคามาจาก {_f(origin)} และตอนนี้อยู่ {_f(current)} เป็นการเดินทางฝั่ง{direction}ประมาณ {_f(abs(move))}"
        if low is not None and high is not None:
            text += f" โดยช่วงที่ตลาดเพิ่งเดินผ่านคือ {_f(low)}–{_f(high)}"
        text += f" | H4 {h4} / H1 {h1}"
        story.append(text)

    if last_wall:
        reaction = str(last_wall.get("reaction") or "")
        level = _n(last_wall.get("level"))
        reaction_text = {
            "ACCEPT_UP": "เบรกแล้วปิดเหนือระดับ",
            "REJECT_UP": "ทดสอบแล้วถูกปฏิเสธ",
            "ACCEPT_DOWN": "หลุดแล้วปิดต่ำกว่าระดับ",
            "REJECT_DOWN": "ทดสอบด้านล่างแล้วมีแรงรับ",
            "CROSS_UP": "ตัดผ่านขึ้น",
            "CROSS_DOWN": "ตัดผ่านลง",
        }.get(reaction, "มีการตอบสนอง")
        response = str(last_wall.get("response_direction") or "")
        outcome = _n(last_wall.get("response_3bars"))
        if level is not None:
            text = f"WALL RESPONSE — {_f(level)}: {reaction_text}"
            if response in {"UP", "DOWN"}:
                text += f" แล้วราคาตอบสนองต่อ{'ขึ้น' if response == 'UP' else 'ลง'}"
            if outcome is not None:
                text += f" ก่อนปิดที่ {_f(outcome)} ในช่วงถัดมา"
            story.append(text)
    elif structure:
        labels = [f"{x.get('event')} {x.get('timeframe')}" for x in structure[-2:] if x.get("event")]
        if labels:
            story.append("STRUCTURE — " + " → ".join(labels))

    option_bits = []
    if wall_cluster:
        option_bits.append(f"Wall Cluster {_f((put_wall + call_wall) / 2)}")
    else:
        if put_wall is not None:
            option_bits.append(f"Put Wall {_f(put_wall)}")
        if call_wall is not None:
            option_bits.append(f"Call Wall {_f(call_wall)}")
    if support is not None:
        option_bits.append(f"S {_f(support)}")
    if resistance is not None:
        option_bits.append(f"R {_f(resistance)}")
    if iv is not None:
        option_bits.append(f"IV {_f(iv)}%")
    if option_bits:
        story.append("OPTIONS MAP — " + " | ".join(option_bits) + ". Wall คือ positioning node; S/R คือ reaction boundary จึงไม่ควรใช้แทนกัน")

    pos_bits = []
    for event in positioning[:4]:
        side = str(event.get("side") or "")
        strike = _n(event.get("strike"))
        delta = _n(event.get("delta_oi"))
        if strike is None or delta is None:
            continue
        action = "BUILD" if delta > 0 else "UNWIND"
        pos_bits.append(f"{side} {action} {_f(strike)} ({'+' if delta > 0 else ''}{_f(delta, 0)})")
    if pos_bits:
        story.append("POSITIONING — " + " • ".join(pos_bits) + ". OI บอกว่ามี positioning เปลี่ยน แต่ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย; price/IV/reaction เป็นตัวแยกสมมติฐาน")

    mechanism = str(dealer.get("mechanism") or "")
    squeeze_status = str(squeeze.get("status") or "")
    if mechanism:
        mech = f"MECHANISM — {mechanism}"
        if squeeze_status:
            mech += f" Squeeze proxy: {squeeze_status}"
            if squeeze.get("direction") in {"UP", "DOWN"}:
                mech += f" / {'UP' if squeeze.get('direction') == 'UP' else 'DOWN'}"
        story.append(mech)

    call_read = str((players.get("call") or {}).get("read") or "")
    put_read = str((players.get("put") or {}).get("read") or "")
    counter = str(players.get("counter_game") or "")
    if call_read or put_read:
        parts = []
        if call_read:
            parts.append("Call-side: " + call_read)
        if put_read:
            parts.append("Put-side: " + put_read)
        if counter:
            parts.append("Counter-game: " + counter)
        story.append("PSYCHOLOGY — " + " ".join(parts))

    scenarios = []
    if resistance is not None:
        target = _n(market_map.get("R2")) or _n(levels.get("gamma_wall_up_next"))
        scenarios.append(f"เหนือ {_f(resistance)} แล้วรับกลับได้" + (f" → มอง {_f(target)}" if target is not None and target > resistance else ""))
    if support is not None:
        target = _n(market_map.get("S2")) or _n(levels.get("gamma_wall_down_next"))
        scenarios.append(f"ใต้ {_f(support)} แล้ว reclaim ไม่ได้" + (f" → มอง {_f(target)}" if target is not None and target < support else ""))
    if scenarios:
        story.append("DECISION — " + " | ".join(scenarios) + ". ถ้ายังกลับเข้ากลางกรอบ ให้ถือว่า thesis ยังไม่ถูกยืนยัน")

    primary = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {}).get("primary_setup") or {}
    ready = bool(primary.get("execution_ready"))
    permission = str(((ai_result.get("trade_plan") or {}).get("execution_plan") or {}).get("trade_permission") or "").upper()
    side = str(primary.get("side") or "").upper()
    if ready and permission == "ENTER_CONDITION_SATISFIED" and side in {"LONG", "SHORT"}:
        entry = _n(primary.get("trigger") or primary.get("entry_reference"))
        stop = _n(primary.get("stop"))
        targets = [_n(x) for x in (primary.get("targets") or []) if _n(x) is not None]
        if entry is not None and stop is not None and targets:
            story.append(f"EXECUTION — {'BUY' if side == 'LONG' else 'SELL'} {_f(entry)} | SL {_f(stop)} | TP {_f(targets[0])}")
    else:
        story.append("EXECUTION — ยังไม่ไล่ราคา; รอ acceptance/rejection + M5 structure + Risk Gate ให้ครบ")

    if dte is not None and dte <= 1:
        story.append(f"TIME RISK — DTE {_f(dte)} วัน: ให้ weight กับ snapshot ล่าสุดมากกว่าข้อมูลเก่า")

    return "\n\n".join(story)


def _human_article(parsed: dict[str, Any], narrative: dict[str, Any], ai_result: dict[str, Any]) -> str:
    market_story = _market_story_article(parsed, ai_result)
    if market_story:
        return market_story

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    price = state.get("price") or {}
    gamma = state.get("gamma") or {}
    levels = state.get("levels") or {}
    flow = state.get("flow") or {}
    vol = state.get("volatility") or {}
    liquidity = state.get("liquidity") or {}
    decision = state.get("decision") or {}

    current = _n(parsed.get("cfd_price")) or _n(price.get("cfd"))

    # Reaction boundaries are not the same thing as option walls.  In
    # particular, a call/put wall can collide at one strike; that is a
    # positioning cluster, not two executable boundaries at the same price.
    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    market_map = ai_result.get("market_map") if isinstance(ai_result.get("market_map"), dict) else {}
    support_nodes = [
        _n(x) for x in (market_map.get("structural_support_nodes") or [])
        if _n(x) is not None
    ]
    resistance_nodes = [
        _n(x) for x in (market_map.get("structural_resistance_nodes") or [])
        if _n(x) is not None
    ]

    def _nearest_below(values: list[float]) -> float | None:
        xs = [x for x in values if current is not None and x < current]
        return max(xs) if xs else None

    def _nearest_above(values: list[float]) -> float | None:
        xs = [x for x in values if current is not None and x > current]
        return min(xs) if xs else None

    support = _nearest_below(support_nodes)
    resistance = _nearest_above(resistance_nodes)
    if support is None:
        candidate = _n(levels.get("support_current"))
        support = candidate if candidate is not None and (current is None or candidate < current) else None
    if resistance is None:
        candidate = _n(levels.get("resistance_current"))
        resistance = candidate if candidate is not None and (current is None or candidate > current) else None

    # Only fall back to the actual option wall when it is on the correct side
    # of spot. Never reuse one wall as both support and resistance.
    if support is None and put_wall is not None and (current is None or put_wall < current):
        support = put_wall
    if resistance is None and call_wall is not None and (current is None or call_wall > current):
        resistance = call_wall

    next_up = _nearest_above(resistance_nodes)
    next_down = _nearest_below(support_nodes)
    if next_up is None:
        next_up = _n(levels.get("gamma_wall_up_next"))
    if next_down is None:
        next_down = _n(levels.get("gamma_wall_down_next"))
    gex = _n(gamma.get("net_gex"))
    gex_change = _n(((state.get("history") or {}).get("1h") or {}).get("gex"))
    price_change = _n(((state.get("history") or {}).get("1h") or {}).get("price"))
    iv = _n(vol.get("iv")) or _n(parsed.get("vol"))
    iv_change = _n(vol.get("iv_change_1h"))
    dte = _n(parsed.get("dte"))

    structural = str(decision.get("structural_bias") or ai_result.get("structural_bias") or "MIXED").upper()
    h4 = _thai_trend(_trend(state, "h4"))
    h1 = _thai_trend(_trend(state, "h1"))

    evidence_present = any([
        support is not None,
        resistance is not None,
        put_wall is not None,
        call_wall is not None,
        gex is not None,
        _n(vol.get("iv")) is not None,
        any(_trend(state, tf) for tf in ("h4", "h1", "m15", "m5")),
    ])
    if not evidence_present:
        fallback = _legacy_fallback(ai_result)
        if fallback:
            return fallback

    primary = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {}).get("primary_setup") or {}
    side = str(primary.get("side") or "").upper()
    trigger = _n(primary.get("trigger"))
    stop = _n(primary.get("stop"))
    targets = [_n(x) for x in (primary.get("targets") or []) if _n(x) is not None]
    ready = bool(primary.get("execution_ready"))

    paragraphs: list[str] = []

    # 1) Human opening: where price is and what matters right now.
    if current is not None and support is not None and resistance is not None:
        if current < support:
            location = f"ตอนนี้ราคาทองอยู่ใต้แนวรับใกล้สุด {_f(support)}"
        elif current > resistance:
            location = f"ตอนนี้ราคาทองอยู่เหนือแนวต้านใกล้สุด {_f(resistance)}"
        else:
            location = f"ตอนนี้ราคาทองยังอยู่ในกรอบ {_f(support)}–{_f(resistance)}"
    elif current is not None:
        location = f"ตอนนี้ราคาทองอยู่แถว {_f(current)}"
    else:
        location = "ตอนนี้ยังระบุตำแหน่งราคาปัจจุบันจากข้อมูลชุดนี้ไม่ได้"

    gamma_word = "Gamma เป็นลบ" if gex is not None and gex < 0 else "Gamma เป็นบวก" if gex is not None and gex > 0 else "Gamma ยังไม่ชัด"
    if current is not None:
        opening = f"{location} และสิ่งที่คุมเกมตอนนี้คือ {gamma_word}"
        if h4 != "ยังไม่ชัด" or h1 != "ยังไม่ชัด":
            opening += f" ขณะที่ภาพใหญ่ H4 อยู่ฝั่ง{h4} และ H1 อยู่ฝั่ง{h1}"
        if support is not None and resistance is not None and support < current < resistance:
            opening += " เพราะฉะนั้นยังไม่ใช่จุดที่ได้เปรียบจากการไล่ราคา ต้องดูว่าราคาจะเลือกขอบไหนก่อน"
    else:
        opening = str(narrative.get("market_read") or "ข้อมูลรอบนี้ยังไม่พอสำหรับเล่าโครงสร้างราคา")
    paragraphs.append(opening)

    # 2) What changed, with only the evidence that actually exists.
    changes: list[str] = []
    if price_change is not None:
        changes.append(f"ราคาเปลี่ยนจากประมาณ 1 ชั่วโมงก่อน {_f(price_change, 2)}")
    if gex_change is not None:
        direction = "ดีขึ้น" if gex_change > 0 else "แย่ลง" if gex_change < 0 else "แทบไม่เปลี่ยน"
        signed = f"{'+' if gex_change > 0 else ''}{_f(gex_change / 1_000_000, 2)}M"
        changes.append(f"Gamma {direction} {signed}" if gex_change != 0 else "Gamma แทบไม่เปลี่ยน")
    if iv is not None:
        iv_text = f"IV {_f(iv)}%"
        if iv_change is not None:
            iv_text += f" ({'+' if iv_change > 0 else ''}{_f(iv_change, 2)} จุดในราว 1H)"
        changes.append(iv_text)
    put_change = _n(flow.get("oi_change_put"))
    call_change = _n(flow.get("oi_change_call"))
    if put_change is not None and call_change is not None:
        changes.append(f"ΔOI Put {_f(put_change, 0)} / Call {_f(call_change, 0)}")
    if changes:
        paragraphs.append("สิ่งที่เปลี่ยนไปคือ " + " • ".join(changes) + " ซึ่งต้องอ่านรวมกัน ไม่ควรหยิบตัวเลขใดตัวเลขหนึ่งมาตัดสินทิศทาง")
    elif narrative.get("flow_statement"):
        paragraphs.append(str(narrative["flow_statement"]))

    # 2.5) Price journey: this is the core of the new market-story format.
    # Tell the reader where price came from, what it touched, and what happened
    # after the touch. This is deliberately separate from indicator telemetry.
    psychology = raw.get("market_psychology") or {}
    journey = psychology.get("price_journey") or {}
    journey_lines: list[str] = []
    for tf in ("m15", "m5"):
        row = (journey.get("timeframes") or {}).get(tf) or {}
        if not row:
            continue
        origin = _n(row.get("origin_close"))
        move = _n(row.get("move_from_origin"))
        high = _n(row.get("recent_high"))
        low = _n(row.get("recent_low"))
        expansion = _n(row.get("range_expansion"))
        if origin is None or move is None:
            continue
        direction = "ขึ้น" if move > 0 else "ลง" if move < 0 else "ทรงตัว"
        line = f"{tf.upper()} ราคาเดินจาก {_f(origin)} มาที่ {_f(current)} ({direction} {_f(abs(move))})"
        if low is not None and high is not None:
            line += f" โดยช่วงล่าสุดอยู่ในกรอบ {_f(low)}–{_f(high)}"
        if expansion is not None and expansion >= 1.25:
            line += f" และ range ขยายประมาณ {expansion:.1f}x"
        journey_lines.append(line)

    wall_events = psychology.get("wall_events") or []
    last_wall = wall_events[-1] if wall_events else {}
    if last_wall:
        wall_name = str(last_wall.get("wall") or "").replace("_", " ")
        reaction = str(last_wall.get("reaction") or "")
        level = _n(last_wall.get("level"))
        response = str(last_wall.get("response_direction") or "")
        response_end = _n(last_wall.get("response_3bars"))
        reaction_th = {
            "ACCEPT_UP": "เบรกและปิดเหนือระดับ",
            "REJECT_UP": "ขึ้นไปทดสอบแต่ถูกปฏิเสธ",
            "ACCEPT_DOWN": "หลุดและปิดต่ำกว่าระดับ",
            "REJECT_DOWN": "ลงไปทดสอบแต่มีแรงรับ",
            "CROSS_UP": "ตัดผ่านขึ้น",
            "CROSS_DOWN": "ตัดผ่านลง",
        }.get(reaction, reaction or "มีการแตะระดับ")
        if level is not None:
            wall_story = f"เหตุการณ์ล่าสุดที่อ่านได้จากราคา: {wall_name} {_f(level)} — {reaction_th}"
            if response and response != "FLAT":
                wall_story += f" แล้ว {response.lower()} ต่อในช่วงถัดไป"
            if response_end is not None:
                wall_story += f" (ปิดหลังเหตุการณ์ {_f(response_end)})"
            journey_lines.append(wall_story)

    structure_events = psychology.get("structure_events") or []
    if structure_events:
        labels = []
        for event in structure_events[-3:]:
            label = str(event.get("event") or "")
            tf = str(event.get("timeframe") or "")
            value = str(event.get("value") or "")
            if label:
                labels.append(f"{label} {tf}" + (f" {value}" if value and value.lower() != "none" else ""))
        if labels:
            journey_lines.append("โครงสร้างที่เพิ่งเกิด: " + " → ".join(labels))

    if journey_lines:
        paragraphs.append(
            "PRICE JOURNEY — สิ่งสำคัญไม่ใช่แค่ราคายืนตรงไหน แต่คือราคามาจากไหนและตอบสนองต่อ node อย่างไร: "
            + " ".join(journey_lines)
        )

    positioning = psychology.get("positioning_events") or []
    if positioning:
        top = positioning[:3]
        pos_lines = []
        for event in top:
            side = str(event.get("side") or "")
            strike = _n(event.get("strike"))
            delta = _n(event.get("delta_oi"))
            if strike is None or delta is None:
                continue
            action = "เพิ่ม OI" if delta > 0 else "ลด OI"
            near = " ใกล้ wall" if event.get("near_wall") else ""
            pos_lines.append(f"{side} {_f(strike)} {action} {_f(abs(delta), 0)}{near}")
        if pos_lines:
            paragraphs.append(
                "POSITIONING — จุดที่ต้องจับตาคือ " + " • ".join(pos_lines)
                + " แต่ยังระบุไม่ได้จาก OI อย่างเดียวว่าเป็นการซื้อหรือขาย option; สิ่งที่ใช้แยกสมมติฐานคือ price response, IV และการยืน/หลุดระดับ"
            )

    dealer = psychology.get("dealer") or {}
    squeeze = psychology.get("squeeze") or {}
    if dealer.get("mechanism"):
        dealer_line = f"DEALER MECHANISM — {dealer.get('mechanism')}"
        if squeeze.get("status"):
            dealer_line += f" Squeeze proxy ตอนนี้ {squeeze.get('status')}"
            if squeeze.get("direction") and squeeze.get("direction") != "MIXED":
                dealer_line += f" ฝั่ง{('ขึ้น' if squeeze.get('direction') == 'UP' else 'ลง')}"
        paragraphs.append(dealer_line)

    players = psychology.get("players") or {}
    call_read = str((players.get("call") or {}).get("read") or "")
    put_read = str((players.get("put") or {}).get("read") or "")
    counter = str(players.get("counter_game") or "")
    if call_read or put_read:
        player_bits = []
        if call_read:
            player_bits.append("Call: " + call_read)
        if put_read:
            player_bits.append("Put: " + put_read)
        if counter:
            player_bits.append("Counter-game: " + counter)
        paragraphs.append("PLAYER / COUNTER-GAME — " + " ".join(player_bits))

    # 3) Mechanism: explain Gamma/OI/liquidity in plain language.
    mechanism: list[str] = []
    if gex is not None:
        if gex < 0:
            mechanism.append("Gamma ลบหมายความว่าเมื่อราคาออกจากระดับสำคัญ การเคลื่อนไหวมีโอกาสถูกขยายมากกว่าปกติ")
        elif gex > 0:
            mechanism.append("Gamma บวกมีแนวโน้มช่วยให้ราคาดูดซับแรงและแกว่งรอบระดับสำคัญได้มากกว่า")
    if support is not None and resistance is not None:
        mechanism.append(f"โซนที่ตลาดต้องตอบคำถามคือแนวรับใกล้สุด {_f(support)} กับแนวต้านใกล้สุด {_f(resistance)}")
    if put_wall is not None and call_wall is not None and put_wall != call_wall:
        mechanism.append(f"Option Walls จริงอยู่ที่ Put {_f(put_wall)} / Call {_f(call_wall)}")
    if liquidity:
        gate = str(liquidity.get("gate") or "").upper()
        preferred = str(liquidity.get("preferred_event") or "").upper()
        if gate == "SWEEP_DETECTED":
            sweep_text = {
                "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
                "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
            }.get(preferred, "กวาดสภาพคล่อง")
            mechanism.append(
                f"ตรวจพบ{sweep_text}แล้ว จึงให้น้ำหนักกับพฤติกรรมราคาหลังเหตุการณ์มากกว่าการไล่ตามแท่ง"
            )
        elif preferred == "SELL_SIDE_SWEEP":
            mechanism.append("ฝั่งขึ้นยังต้องการการกวาดสภาพคล่องฝั่งขายก่อน เพื่อดูว่าราคาจะรับระดับได้จริงหรือไม่")
        elif preferred == "BUY_SIDE_SWEEP":
            mechanism.append("ฝั่งลงยังต้องการการกวาดสภาพคล่องฝั่งซื้อก่อน เพื่อดูว่าการเด้งเป็นแค่การเก็บสภาพคล่องหรือเป็นการกลับตัวจริง")
    if put_change is not None and call_change is not None and put_change > 0 and call_change > 0:
        mechanism.append("OI เพิ่มทั้ง Put และ Call พร้อมกัน จึงเป็นการเพิ่มกิจกรรมทั้งสองฝั่ง ไม่ใช่หลักฐานตรง ๆ ว่าตลาดเลือกขึ้นหรือลง")
    if mechanism:
        paragraphs.append("ตัวที่ต้องอ่านให้ถูกคือกลไก ไม่ใช่แค่ตัวเลข: " + " ".join(mechanism))

    why_text = str(ai_result.get("why") or "")
    if "H4/H1 bearish" in why_text:
        paragraphs.append(
            "ภาพหลักยังเป็นขาลง แต่ระยะสั้นอาจเด้งสวนได้ จึงแยกโครงสร้างหลักออกจากจังหวะเข้าเทรด"
        )
    elif why_text and "H4/H1" in why_text and why_text not in " ".join(paragraphs):
        paragraphs.append(_legacy_fallback({"why": why_text}))

    # 4) Two-sided map: make the article useful even when there is no trade.
    paths: list[str] = []
    if resistance is not None:
        upper = f"ถ้ายืนเหนือ {_f(resistance)} ได้จริง"
        if next_up is not None:
            upper += f" เป้าหมายโครงสร้างถัดไปอยู่แถว {_f(next_up)}"
        else:
            upper += " ให้มองระดับด้านบนถัดไปจากโครงสร้างที่มี"
        paths.append(upper)
    if support is not None:
        lower = f"ถ้าหลุด {_f(support)} แล้วรีเทสต์ไม่ผ่าน"
        if next_down is not None:
            lower += f" จะเปิดทางลงหา {_f(next_down)}"
        else:
            lower += " จะเปิดทางไปหาระดับถัดลงจากโครงสร้าง"
        paths.append(lower)
    if paths:
        paragraphs.append("ภาพสองทางตอนนี้: " + " ขณะเดียวกัน ".join(paths) + " ส่วนถ้าราคายังเด้งกลับเข้าไปในกรอบทุกครั้ง ก็ยังมองเป็นตลาดที่ต้องเล่นตามขอบ ไม่ใช่กลางกรอบ")

    # 5) Trade translation: concrete only when the deterministic gate is ready.
    if ready and side in {"LONG", "SHORT"} and trigger is not None and stop is not None and targets:
        action = "BUY" if side == "LONG" else "SELL"
        paragraphs.append(
            f"ถ้าจะเทรด แผนที่ผ่าน Risk Gate ตอนนี้คือ {action} แถว {_f(trigger)} | SL {_f(stop)} | TP {_f(targets[0])} "
            "โดยใช้ระดับนี้เป็นโซนอ้างอิง ไม่ใช่คำสั่งให้ไล่ราคา"
        )
    else:
        permission = str(((ai_result.get("trade_plan") or {}).get("execution_plan") or {}).get("trade_permission") or "").upper()
        if permission in {"WAIT_CONFIRMATION", "WAIT_RISK", "WAIT_NO_ZONE"}:
            paragraphs.append("สรุปฝั่งเทรด: ตอนนี้ยังไม่มีเหตุผลพอให้กดตามราคา การได้เปรียบจะเกิดเมื่อราคาทำพฤติกรรมตามเงื่อนไขที่ระดับสำคัญแล้ว Risk Gate ผ่าน")
        else:
            paragraphs.append("สรุปฝั่งเทรด: ยังไม่จำเป็นต้องมีสถานะทุกจังหวะ รอให้ตลาดเลือกทางและให้ Risk Gate เปิดก่อน")

    # 6) News/context, at most one concise sentence.
    news = parsed.get("news_context") or []
    for item in news:
        if not isinstance(item, dict):
            continue
        fresh = str(item.get("freshness") or "").upper() in {"FRESH", "RECENT"}
        relevant = str(item.get("relevance") or "").upper() in {"HIGH", "CRITICAL"}
        headline = str(item.get("headline") or "").strip()
        if fresh and relevant and headline:
            paragraphs.append(f"อีกตัวที่ต้องเฝ้าคือข่าว: {headline} ถ้าข่าวทำให้ volatility ขยาย การยืนยันจากราคาจะสำคัญกว่าการอ่าน OI เพียงด้านเดียว")
            break

    if dte is not None and dte <= 1:
        paragraphs.append(f"หมายเหตุเรื่องเวลา: เหลือ DTE ประมาณ {_f(dte, 2)} วัน ดังนั้นระดับและ Gamma สามารถเปลี่ยนเร็ว ควรให้น้ำหนักกับข้อมูลล่าสุดมากกว่าภาพเก่า")

    return "\n\n".join(p.strip() for p in paragraphs if p and p.strip())


def build_human_article(parsed: dict[str, Any], narrative: dict[str, Any], ai_result: dict[str, Any]) -> str:
    """Public presentation contract for the Telegram desk note."""
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
