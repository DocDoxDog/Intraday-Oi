"""Human desk note for the Gold OI bot.

The writer is deliberately deterministic and source-bound. It turns the
canonical market state into one connected analyst note instead of repeating
every telemetry field or generic AI-style explanation.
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


def _expected_range_context(parsed: dict[str, Any], current: float | None) -> dict[str, float | None]:
    """Return the ATM-IV SD ladder mapped from futures onto the CFD coordinate."""
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    quant = state.get("quant_metrics") or raw.get("quant_metrics") or {}
    volatility = quant.get("volatility") if isinstance(quant, dict) else {}
    expected = volatility.get("expected_range") if isinstance(volatility, dict) else {}
    expected = expected if isinstance(expected, dict) else {}

    width = _n(expected.get("one_sigma"))
    two_width = _n(expected.get("two_sigma")) or (width * 2.0 if width is not None else None)
    three_width = _n(expected.get("three_sigma")) or (width * 3.0 if width is not None else None)

    futures = _n(parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    center_cfd = futures - basis if futures is not None and basis is not None else current
    if center_cfd is None or width is None:
        return {
            "center": center_cfd,
            "width": None,
            "one_low": None,
            "one_high": None,
            "two_low": None,
            "two_high": None,
            "three_low": None,
            "three_high": None,
        }
    return {
        "center": center_cfd,
        "width": width,
        "one_low": center_cfd - width,
        "one_high": center_cfd + width,
        "two_low": center_cfd - two_width if two_width is not None else None,
        "two_high": center_cfd + two_width if two_width is not None else None,
        "three_low": center_cfd - three_width if three_width is not None else None,
        "three_high": center_cfd + three_width if three_width is not None else None,
    }


def _oi_sd_context(parsed: dict[str, Any]) -> dict[str, float | None]:
    """Return the locked OI-weighted SD ladder, kept separate from IV expected move."""
    raw = parsed.get("raw_series") or {}
    chart_state = raw.get("market_story_chart") or {}
    lock = chart_state.get("oi_sd_lock") or chart_state.get("oi_3sd_lock")
    if not isinstance(lock, dict):
        return {
            "mean": None,
            "-3SD": None, "-2SD": None, "-1SD": None,
            "+1SD": None, "+2SD": None, "+3SD": None,
        }
    levels = lock.get("levels") if isinstance(lock.get("levels"), dict) else lock
    mean = _n(lock.get("mean")) or _n(levels.get("mean"))
    std = _n(lock.get("std"))
    if std is None:
        low3 = _n(levels.get("-3SD"))
        high3 = _n(levels.get("+3SD"))
        if low3 is not None and high3 is not None:
            std = abs(high3 - low3) / 6.0
    if mean is None:
        low3 = _n(levels.get("-3SD"))
        high3 = _n(levels.get("+3SD"))
        if low3 is not None and high3 is not None:
            mean = (low3 + high3) / 2.0
    return {
        "mean": mean,
        "-3SD": _n(levels.get("-3SD")) if isinstance(levels, dict) else None,
        "-2SD": _n(levels.get("-2SD")) if isinstance(levels, dict) else None,
        "-1SD": _n(levels.get("-1SD")) if isinstance(levels, dict) else None,
        "+1SD": _n(levels.get("+1SD")) if isinstance(levels, dict) else None,
        "+2SD": _n(levels.get("+2SD")) if isinstance(levels, dict) else None,
        "+3SD": _n(levels.get("+3SD")) if isinstance(levels, dict) else None,
    }


def _level_location(level: float | None, current: float | None, width_1sd: float | None) -> tuple[str, str]:
    if level is None or current is None:
        return "เทียบราคาไม่ได้", "STRUCTURAL"
    distance = abs(level - current)
    relation = "เหนือราคา" if level > current else "ใต้ราคา" if level < current else "ตรงราคา"
    if width_1sd is not None and width_1sd > 0:
        if distance <= width_1sd * 0.35:
            relevance = "NEAR"
        elif distance <= width_1sd:
            relevance = "WITHIN_1SD"
        else:
            relevance = "STRUCTURAL"
    else:
        relevance = "NEAR" if distance <= 15 else "STRUCTURAL"
    return relation, relevance


def _pending_condition(order: dict[str, Any]) -> str:
    order_type = str(order.get("order_type") or "").upper()
    return {
        "BUY_LIMIT": "ย่อถึงขอบล่างแล้วเห็นแรงรับ",
        "SELL_LIMIT": "ขึ้นทดสอบขอบบนแล้วถูกกดกลับ",
        "BUY_STOP": "ทะลุขอบบนแล้วราคายืนเหนือได้",
        "SELL_STOP": "หลุดขอบล่างแล้วราคายืนต่ำได้",
    }.get(order_type, "ต้องผ่านเงื่อนไขของ route ก่อนเข้า")


def _direction_label(value: Any) -> str:
    value = str(value or "").lower()
    return {"bullish": "ขาขึ้น", "bearish": "ขาลง", "mixed": "กลาง"}.get(value, "ยังไม่ชัด")


def _trend(state: dict[str, Any], tf: str) -> str:
    return str(((state.get("technical") or {}).get(tf) or {}).get("trend") or "").lower()


def _bos(state: dict[str, Any], tf: str) -> str:
    return str(((state.get("technical") or {}).get(tf) or {}).get("bos") or "").lower()


def _closest_change_strikes(parsed: dict[str, Any], *, side: str, current: float | None) -> list[tuple[float, float]]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or []
    basis = _n(parsed.get("basis_diff"))
    out: list[tuple[float, float]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = _n(row.get("strike_cfd"))
        if strike is None:
            raw_strike = _n(row.get("strike"))
            strike = raw_strike - basis if raw_strike is not None and basis is not None else raw_strike
        if strike is None:
            continue
        keys = (
            ("oiCallChange", "call_oi_change", "oi_change_call")
            if side == "CALL"
            else ("oiPutChange", "put_oi_change", "oi_change_put")
        )
        change = next((_n(row.get(k)) for k in keys if _n(row.get(k)) is not None), None)
        if change is None or change == 0:
            continue
        out.append((strike, change))
    out.sort(key=lambda x: abs(x[1]), reverse=True)
    return out[:2]


def _oi_psychology(
    parsed: dict[str, Any],
    *,
    current: float | None,
    call_change: float | None,
    put_change: float | None,
    call_wall: float | None,
    put_wall: float | None,
) -> str:
    call_nodes = _closest_change_strikes(parsed, side="CALL", current=current)
    put_nodes = _closest_change_strikes(parsed, side="PUT", current=current)

    if call_change is None and put_change is None:
        return "ด้าน OI รอบนี้ยังไม่มี ΔOI จาก source ที่มากพอให้ใช้เป็นหลักฐานเรื่องการเปลี่ยนสถานะ"

    if call_change is not None and put_change is not None and call_change > 0 and put_change > 0:
        parts = [f"Put +{put_change:,.0f}", f"Call +{call_change:,.0f}"]
        location = []
        if put_nodes:
            location.append(f"Put แถว {_f(put_nodes[0][0])}")
        elif put_wall is not None:
            location.append(f"Put ใกล้ {_f(put_wall)}")
        if call_nodes:
            location.append(f"Call แถว {_f(call_nodes[0][0])}")
        elif call_wall is not None:
            location.append(f"Call ใกล้ {_f(call_wall)}")
        loc_text = " และ ".join(location)
        if loc_text:
            return (
                f"ด้าน OI รอบนี้เพิ่มทั้งสองฝั่ง ({' / '.join(parts)}) โดยจุดที่ตลาดกำลังเพิ่มความสนใจคือ {loc_text}. "
                "ความหมายของการเพิ่ม/ลด OI ต้องอ่านร่วมกับตำแหน่ง strike, price reaction, Gamma และ IV. "
                "ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขายจาก OI อย่างเดียว และเราไม่ได้เห็น inventory ของ dealer จริง. "
                "ในมุม dealer การ hedge จะตอบสนองตาม exposure ที่เกิดขึ้น แต่ไม่ควรเอา hypothesis นี้ไปแทนพฤติกรรมราคาจริง"
            )
        return (
            f"OI เพิ่มทั้งสองฝั่ง ({' / '.join(parts)}) จึงมองเป็นการวางสถานะสองด้านมากกว่าการเลือกทางเดียว. "
            "ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขายจาก OI อย่างเดียว ต้องให้ price reaction และ IV เป็นตัวเฉลย"
        )

    if call_change is not None and call_change > 0:
        target = _n(call_nodes[0][0]) if call_nodes else call_wall
        relation = "เหนือราคา" if current is not None and target is not None and target > current else "ใต้ราคา" if current is not None and target is not None and target < current else "ใกล้ราคาปัจจุบัน"
        return (
            f"ด้าน OI รอบนี้ Call เพิ่ม +{call_change:,.0f} ที่ {_f(target)} ({relation}). "
            "จุดนี้ต้องอ่านต่อว่าราคาเข้าหาแล้วผ่านได้หรือถูกกดกลับ; OI ยังไม่บอกว่าใครเป็นคนซื้อหรือขาย. "
            "สถานะจริงของผู้เล่นแต่ละรายมองไม่เห็น จึงใช้เป็นเพียงสมมติฐาน"
        )

    if put_change is not None and put_change > 0:
        target = _n(put_nodes[0][0]) if put_nodes else put_wall
        relation = "เหนือราคา" if current is not None and target is not None and target > current else "ใต้ราคา" if current is not None and target is not None and target < current else "ใกล้ราคาปัจจุบัน"
        return (
            f"ด้าน OI รอบนี้ Put เพิ่ม +{put_change:,.0f} ที่ {_f(target)} ({relation}). "
            "ถ้าอยู่ใต้ราคาให้ดูเป็นฐานก่อน; ถ้าอยู่เหนือราคาอย่ารีบเรียกว่าแนวรับ ต้องดูว่าราคาจะถูกกดหรือผ่านได้. "
            "เราไม่ได้เห็น inventory ของ dealer จริง จึงมองในมุม dealer เป็นเพียง hypothesis"
        )

    if call_change is not None and put_change is not None:
        return (
            f"รอบนี้ Call {call_change:+,.0f} / Put {put_change:+,.0f}. "
            "การเคลื่อนไหวของสองฝั่งยังไม่ชัดพอจะเลือก direction จาก OI จึงให้น้ำหนักกับ price reaction ก่อน"
        )
    return "OI เปลี่ยนฝั่งเดียว แต่หลักฐานยังไม่พอให้สรุปว่าเป็น directional positioning"


def _oi_effect_story(parsed: dict[str, Any], current: float | None) -> str:
    """Explain what the strongest per-strike OI changes are compatible with."""
    raw = parsed.get("raw_series") or {}
    psychology = raw.get("market_psychology") or {}
    intent = psychology.get("positioning_intent") or {}
    hypotheses = [
        x for x in (intent.get("hypotheses") or [])
        if isinstance(x, dict) and _n(x.get("strike")) is not None and _n(x.get("delta_oi")) not in (None, 0)
    ]
    if not hypotheses:
        strongest = intent.get("strongest")
        if isinstance(strongest, dict):
            hypotheses = [strongest]
    if not hypotheses:
        return ""

    def distance(item: dict[str, Any]) -> float:
        strike = _n(item.get("strike"))
        return abs(strike - current) if current is not None and strike is not None else 1e9

    hypotheses = sorted(
        hypotheses,
        key=lambda item: (-float(item.get("confidence_score") or 0), distance(item)),
    )
    selected = []
    for item in hypotheses:
        strike = _n(item.get("strike"))
        if current is not None and strike is not None and abs(strike - current) <= 35:
            selected.append(item)
        if len(selected) >= 3:
            break
    if not selected:
        selected = hypotheses[:2]

    lines: list[str] = []
    for item in selected:
        side = str(item.get("side") or "").upper()
        strike = _n(item.get("strike"))
        delta = _n(item.get("delta_oi"))
        if side not in {"CALL", "PUT"} or strike is None or delta is None:
            continue

        relation = ""
        if current is not None:
            relation = "เหนือราคา" if strike > current else "ใต้ราคา" if strike < current else "ตรงราคาปัจจุบัน"

        hypothesis = str(item.get("hypothesis") or "")
        if delta > 0:
            sign_text = "เพิ่ม"
            if side == "CALL":
                if relation == "เหนือราคา":
                    if hypothesis in {"CALL_POSITIONING_VALIDATED", "UPSIDE_DEMAND_OR_HEDGE"}:
                        effect = (
                            "เหนือราคา: ผ่านแล้วถือได้ = น้ำหนักขึ้นเพิ่ม; ถูกกดกลับ = ต้าน"
                        )
                    elif hypothesis in {"CALL_BREAKOUT_TRAP_OR_SUPPLY", "CALL_SUPPLY_OR_OVERHEAD_HEDGE"}:
                        effect = (
                            "อยู่เหนือราคาและมีน้ำหนักเป็นฝั่งกด/ต้านมากกว่า; "
                            "ถ้าราคาผ่านแล้วอยู่ได้ ค่อยลดน้ำหนักฝั่งต้าน"
                        )
                    else:
                        effect = "อยู่เหนือราคา จึงต้องดูว่าราคาจะผ่านได้จริงหรือถูกกดกลับ"
                else:
                    effect = (
                        "อยู่ใต้ราคา จึงไม่ควรเรียกเป็นแนวต้านตรง ๆ; "
                        "ให้ดูว่าราคายังยืนเหนือจุดนี้ได้หรือไหลกลับลง"
                    )
            else:
                if relation == "ใต้ราคา":
                    if hypothesis in {"PUT_POSITIONING_VALIDATED", "DOWNSIDE_DEMAND_OR_HEDGE"}:
                        effect = (
                            "อยู่ใต้ราคาและอาจทำหน้าที่เป็นฐานของฝั่งลง/พื้นที่ hedge; "
                            "ถ้าหลุดแล้วอยู่ต่ำได้ น้ำหนักฝั่งลงเพิ่ม"
                        )
                    elif hypothesis in {"PUT_BREAKDOWN_TRAP_OR_SUPPORT", "PUT_SUPPORT_OR_HEDGE"}:
                        effect = (
                            "อยู่ใต้ราคาและมีลักษณะเป็นฐานมากกว่า; "
                            "ถ้ารับอยู่ ราคามีโอกาสเด้งกลับ; ถ้าหลุดแล้วอยู่ต่ำ ความเสี่ยงลงเพิ่ม"
                        )
                    else:
                        effect = "อยู่ใต้ราคา ต้องดูว่ารับอยู่หรือหลุดลงจริง"
                else:
                    effect = (
                        "อยู่เหนือราคา จึงไม่ควรเรียกว่าแนวรับทันที; "
                        "ให้ดูว่าราคาเข้าหาจุดนี้แล้วถูกกดหรือผ่านได้"
                    )
        else:
            if side == "CALL":
                effect = "ต้องดู price reaction ที่ strike นี้ว่าเป็นแรงผ่านหรือแรงกด"
            else:
                effect = "ต้องดู price reaction ที่ strike นี้ว่ารับอยู่หรือหลุด"

        if delta < 0:
            sign_text = "ลด"
            effect = (
                f"{effect} การลด OI รอบนี้หมายถึงสถานะเดิมลดลงบางส่วน แต่ยังไม่ใช่สัญญาณกลับตัวอัตโนมัติ"
            )

        lines.append(f"{side} {sign_text} {abs(delta):,.0f} ที่ {_f(strike)} ({relation or 'เทียบกับราคาไม่ได้'}) → {effect}")

    if not lines:
        return ""
    return (
        "จุดที่การเปลี่ยน OI มีผลต่อเกมตอนนี้คือ " +
        " | ".join(lines) +
        ". เรื่องนี้ใช้เป็นเกณฑ์ประกอบแผนได้ แต่ไม่ใช้ OI อย่างเดียวตัดสินทิศทาง "
        "เพราะเราไม่เห็นว่าการเปลี่ยนนั้นเป็นการซื้อหรือเขียนออปชัน"
    )


def _human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    liquidity = state.get("liquidity") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}

    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    expected_ctx = _expected_range_context(parsed, current)
    one_sigma = _n(expected_ctx.get("width"))
    oi_sd = _oi_sd_context(parsed)
    thesis = state.get("thesis") or {}
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    gex = _n(gamma.get("net_gex"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    iv_change = _n(vol.get("iv_change_1h"))
    next_up = _n(levels.get("gamma_wall_up_next"))
    next_down = _n(levels.get("gamma_wall_down_next"))

    def trend(tf: str) -> str:
        value = str(((technical.get(tf) or {}).get("trend") or "")).lower()
        return {"bullish": "ขาขึ้น", "bearish": "ขาลง", "mixed": "ยังกลาง", "neutral": "ยังกลาง"}.get(value, "ยังไม่ชัด")

    m15 = trend("m15")
    m5 = trend("m5")
    h4 = trend("h4")
    h1 = trend("h1")

    put_change = _n(flow.get("oi_change_put"))
    call_change = _n(flow.get("oi_change_call"))
    if put_change is None:
        put_change = _n(flow.get("delta_oi_put"))
    if call_change is None:
        call_change = _n(flow.get("delta_oi_call"))

    call_nodes = _closest_change_strikes(parsed, side="CALL", current=current)
    put_nodes = _closest_change_strikes(parsed, side="PUT", current=current)

    # 1) Start with the answer the reader actually needs.
    primary_thesis = str(
        thesis.get("primary")
        or thesis.get("primary_thesis")
        or thesis.get("market_read")
        or ""
    ).strip().rstrip(".")
    preferred_action = str(thesis.get("preferred_action") or "").strip()
    if support is not None and resistance is not None and current is not None:
        inside = support < current < resistance
        if inside:
            opening_core = (
                f"ตอนนี้ราคาทองยังอยู่ในกรอบ {_f(support)}–{_f(resistance)} และอยู่แถว {_f(current)}. "
                f"H4 {h4} / H1 {h1} แต่ M15 {m15} / M5 {m5}. "
                f"ระดับที่ต้องดูคือ {_f(resistance)} ด้านบน และ {_f(support)} ด้านล่าง. ตอนนี้ไม่ไล่ราคากลางกรอบ."
            )
        elif current >= resistance:
            opening_core = (
                f"ตอนนี้ทองอยู่เหนือ {_f(resistance)} ที่ราคา {_f(current)}. "
                f"H4 {h4} / H1 {h1} และ M15 {m15} / M5 {m5}. "
                "ต้องดูว่าราคายืนเหนือระดับนี้ได้จริงหรือกลับลงเข้ากรอบ."
            )
        else:
            opening_core = (
                f"ตอนนี้ทองอยู่ต่ำกว่า {_f(support)} ที่ราคา {_f(current)}. "
                f"H4 {h4} / H1 {h1} และ M15 {m15} / M5 {m5}. "
                "ต้องดูว่าราคายืนต่ำกว่าระดับนี้ได้จริงหรือเด้งกลับเข้ากรอบ."
            )
    else:
        opening_core = f"ตอนนี้ทองอยู่แถว {_f(current)}. H4 {h4} / H1 {h1} และ M15 {m15} / M5 {m5}."
    opening = (
        f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ {primary_thesis}. {opening_core}"
        if primary_thesis
        else opening_core
    )
    if preferred_action:
        opening += f" ดังนั้นตอนนี้ {preferred_action}"

    journey = ((raw.get("market_psychology") or {}).get("price_journey") or {}).get("timeframes", {}).get("m15") or {}
    origin_close = _n(journey.get("origin_close"))
    if origin_close is not None and current is not None:
        opening += f" ราคาทองเดินจาก {_f(origin_close)} มาบริเวณ {_f(current)}"

    # 2) Explain OI in plain language and tell the reader what to watch.
    if put_change is not None or call_change is not None:
        put_text = f"Put {put_change:+,.0f}" if put_change is not None else "Put —"
        call_text = f"Call {call_change:+,.0f}" if call_change is not None else "Call —"
        oi_text = (
            f"ด้าน OI รอบนี้เป็น {put_text} / {call_text}. "
            "แปลว่ามีการเพิ่มหรือลดสถานะในออปชัน แต่ OI อย่างเดียวบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย. "
        )
        changed_points = []
        if call_nodes:
            changed_points.append(f"Call {_f(call_nodes[0][0])}")
        if put_nodes:
            changed_points.append(f"Put {_f(put_nodes[0][0])}")
        if changed_points:
            oi_text += "จุดที่ต้องดู price reaction ตอนนี้คือ " + " / ".join(changed_points) + ". "
        oi_text += (
            "อ่าน OI คู่กับตำแหน่ง strike, ราคา, Gamma และ IV; "
            "เราไม่เห็นสถานะจริงของผู้เล่นแต่ละราย จึงไม่สรุปเจตนาจาก OI เพียงตัวเดียว."
        )
    else:
        oi_text = "รอบนี้ยังไม่มี OI ที่เปลี่ยนชัดพอจะใช้เป็นตัวช่วยเลือกฝั่ง."

    oi_effect_text = _oi_effect_story(parsed, current)

    # Keep option walls explicit because they are execution landmarks, not generic support/resistance.
    if put_wall is not None or call_wall is not None:
        wall_parts = []
        for label, level in (("CALL WALL", call_wall), ("PUT WALL", put_wall)):
            if level is None:
                continue
            relation, relevance = _level_location(level, current, one_sigma)
            tag = {
                "NEAR": "ใกล้ราคา",
                "WITHIN_1SD": "อยู่ในกรอบ 1SD",
                "STRUCTURAL": "เชิงโครงสร้าง",
            }.get(relevance, "เชิงโครงสร้าง")
            wall_parts.append(f"{label} {_f(level)} — {relation}, {tag}")
        option_wall_text = (
            "Option Walls จริงอยู่ที่ " + " / ".join(wall_parts) +
            " (กำแพง Call/Put ที่ตลาดต้องตอบสนอง). "
            "Wall เป็นโครงสร้างจาก Options ไม่ใช่แนวรับ/แนวต้านโดยอัตโนมัติ."
        )
    else:
        option_wall_text = ""

    # 3) Explain Gamma/IV without jargon.
    option_bits = [option_wall_text] if option_wall_text else []
    if gex is not None:
        if gex > 0:
            option_bits.append(
                f"Net GEX +{gex/1_000_000:.2f}M → โมเดลอยู่ใน positive-gamma regime "
                "จึงคาดว่าการเคลื่อนที่อาจถูกหน่วงใกล้ระดับสำคัญ; ใช้เป็น regime filter ไม่ใช่หลักฐานว่า dealer กำลังดันราคา"
            )
        elif gex < 0:
            option_bits.append(
                f"Net GEX {gex/1_000_000:.2f}M → โมเดลอยู่ใน negative-gamma regime "
                "จึงต้องเผื่อการขยายตัวของราคาเมื่อหลุดระดับสำคัญ; ยังไม่ใช่หลักฐานเรื่อง inventory ของ dealer"
            )
    if gamma_flip is not None:
        relation, relevance = _level_location(gamma_flip, current, one_sigma)
        tag = "จุดอ้างอิงระยะใกล้" if relevance == "NEAR" else "กรอบ 1SD" if relevance == "WITHIN_1SD" else "จุดอ้างอิงเชิงโครงสร้าง"
        option_bits.append(
            f"Gamma Flip {_f(gamma_flip)} — {relation}, {tag}; ไม่ใช้เป็น trigger เดี่ยว"
        )
    if one_sigma is not None:
        option_bits.append(
            f"1SD WIDTH ±{_f(one_sigma)} | "
            f"IV SD: -1 {_f(expected_ctx.get('one_low'))} / +1 {_f(expected_ctx.get('one_high'))} | "
            f"-2 {_f(expected_ctx.get('two_low'))} / +2 {_f(expected_ctx.get('two_high'))} | "
            f"-3 {_f(expected_ctx.get('three_low'))} / +3 {_f(expected_ctx.get('three_high'))}"
            " โดยเป็น expected move จาก ATM IV ไม่ใช่ forecast ทิศทาง"
        )
    if oi_sd.get("mean") is not None:
        option_bits.append(
            "OI SD: "
            f"-3 {_f(oi_sd.get('-3SD'))} | -2 {_f(oi_sd.get('-2SD'))} | -1 {_f(oi_sd.get('-1SD'))} | "
            f"Mean {_f(oi_sd.get('mean'))} | "
            f"+1 {_f(oi_sd.get('+1SD'))} | +2 {_f(oi_sd.get('+2SD'))} | +3 {_f(oi_sd.get('+3SD'))}. "
            "ชุดนี้เป็น OI-weighted distribution แยกจาก IV expected move"
        )
    futures = _n(parsed.get("future_price"))
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff"))
    dte = _n(parsed.get("dte"))
    if futures is not None and basis is not None:
        option_bits.append(
            f"Basis {basis:+.2f} ใช้เป็นตัวแปลงพิกัด FUT ↔ CFD ไม่ใช่สัญญาณทิศทาง"
        )
    if dte is not None and dte <= 1:
        option_bits.append(
            f"DTE {_f(dte,2)} อยู่ใกล้ expiry จึงให้น้ำหนักกับ strike ใกล้ราคากับ Gamma มากขึ้น แต่ไม่ใช้ DTE เดี่ยว ๆ เลือกฝั่ง"
        )
    if iv is not None:
        if iv_change is not None and abs(iv_change) >= 0.15:
            option_bits.append(f"IV {iv:.2f}% เปลี่ยน {iv_change:+.2f} จุด แปลว่าความคาดหวังเรื่องความแรงของราคาเริ่มเปลี่ยน")
        else:
            option_bits.append(f"IV {iv:.2f}% ยังนิ่ง จึงยังไม่ใช่ตัวเร่งหลัก")
    expiry_intelligence = raw.get("expiry_intelligence") or {}
    roll = ((expiry_intelligence.get("comparison") or {}).get("front_to_next") or {})
    if roll.get("roll_candidate"):
        front_code = roll.get("front_code") or "front"
        next_code = roll.get("next_code") or "next"
        estimated = _n(roll.get("estimated_roll_oi"))
        estimate_text = f" ราว {estimated:,.0f} OI" if estimated is not None else ""
        option_bits.append(
            f"Expiry {front_code} → {next_code}: OI ฝั่ง front ลดและ expiry ถัดไปเพิ่ม จึงมีลักษณะของ possible roll{estimate_text}. "
            "นี่เป็นหลักฐานการกระจาย OI ระหว่าง expiry ไม่ใช่หลักฐานว่าใครซื้อ/ขายและไม่ใช้เป็น direction เดี่ยว"
        )
    if next_up is not None or next_down is not None:
        levels_text = []
        if next_up is not None:
            levels_text.append(f"ด้านบน {_f(next_up)}")
        if next_down is not None:
            levels_text.append(f"ด้านล่าง {_f(next_down)}")
        option_bits.append("ระดับถัดไปคือ " + " / ".join(levels_text))
    squeeze = raw.get("market_psychology", {}).get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").upper()
    if squeeze_status == "TRIGGERED":
        option_bits.append("Squeeze อยู่ในโหมด trigger แต่ยังใช้ price confirmation เป็นตัวตัดสิน ไม่ไล่ราคาเพราะคำว่า Squeeze อย่างเดียว")
    elif squeeze_status == "DEVELOPING":
        option_bits.append("Range กำลังบีบแคบลงและมีโอกาสเร่งตัวเมื่อราคาเลือกทาง แต่ยังไม่ถือว่า breakout")
    elif squeeze_status:
        option_bits.append("ตอนนี้ยังไม่มีหลักฐานพอว่า Squeeze จะเร่งตลาดจริง")
    if str(liquidity.get("gate") or "").upper() in {"WAITING", "SWEEP_PENDING"}:
        preferred = str(liquidity.get("preferred_event") or "").upper()
        wait_event = {
            "BUY_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งขาย",
        }.get(preferred)
        if wait_event:
            option_bits.append(f"ตอนนี้กำลังรอ{wait_event}")
        else:
            option_bits.append("สภาพคล่องยังไม่ส่งสัญญาณเลือกฝั่ง")

    option_text = " ".join(option_bits) if option_bits else "ตอนนี้ราคายังเป็นหลักฐานที่สำคัญที่สุด."

    # 4) The live bot cannot watch every second, so the trade plan must be an order,
    # not a request to wait for another message.
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending_orders = [
        order for order in (execution.get("pending_orders") or [])
        if isinstance(order, dict)
    ]

    # Robust fallback: some callers expose route objects even when the compact
    # pending_orders list was not copied into ai_result. Never manufacture
    # prices here; only reuse source-derived route geometry.
    if not pending_orders:
        for key in ("long_support", "short_rejection", "long_reclaim", "short_breakdown"):
            candidate = execution.get(key)
            if not isinstance(candidate, dict) or not candidate.get("pending_order_ready"):
                continue
            if not candidate.get("worthwhile", True):
                continue
            pending_orders.append({
                "route": candidate.get("route"),
                "order_type": candidate.get("order_type"),
                "entry": candidate.get("trigger") or candidate.get("entry_reference"),
                "stop": candidate.get("stop"),
                "targets": candidate.get("targets") or [],
                "state": candidate.get("state"),
                "risk_status": candidate.get("risk_plan_status"),
                "worthwhile": candidate.get("worthwhile", True),
            })

    if pending_orders:
        wait_range = str(execution.get("preferred_setup") or "").upper() == "WAIT_RANGE"
        order_lines = [
            "TRADE PLAN — WAIT RANGE" if wait_range else "แผนเทรดตอนนี้สามารถวางคำสั่งรอได้เลย:"
        ]
        display_orders = pending_orders[:4] if wait_range else pending_orders[:2]
        shown = 0
        for order in display_orders:
            order_type = str(order.get("order_type") or "").upper()
            entry = _n(order.get("entry"))
            stop = _n(order.get("stop"))
            targets = [_n(x) for x in (order.get("targets") or [])[:4] if _n(x) is not None]
            if entry is None or stop is None:
                continue
            condition = _pending_condition(order)
            line = f"{order_type} {_f(entry)} | SL {_f(stop)}"
            if targets:
                line += " | " + " | ".join(f"TP{i} {_f(tp)}" for i, tp in enumerate(targets, 1))
            line += f" | เงื่อนไข: {condition}"
            order_lines.append(line)
            shown += 1
        if wait_range:
            order_lines.append(
                "ตอนนี้ยังไม่เลือก BUY/SELL เป็นทิศทางหลัก; ทั้ง 4 route เป็น conditional scenario "
                "และให้ใช้ route ที่ trigger ก่อน. ระบบจะเปิดเผยเฉพาะแผนที่มีอย่างน้อย 1R."
            )
        else:
            order_lines.append(
                "เลือกชนิดคำสั่งตามตำแหน่ง: BUY LIMIT=รับขอบล่าง, SELL LIMIT=ขายขอบบน, "
                "BUY STOP=ตามเบรกขึ้น, SELL STOP=ตามหลุดลง. ระบบจะเลือกเฉพาะแผนที่มีอย่างน้อย 1R."
            )
        if shown:
            order_lines.append("เมื่อคำสั่งหนึ่งทำงาน ให้ยกเลิกอีกฝั่ง; ถ้าโครงสร้างถูกยกเลิก ให้ยกเลิกทั้งแผน.")
        execution_text = "\n".join(order_lines)
    else:
        primary = execution.get("primary_setup") or {}
        order_type = str(primary.get("order_type") or "").upper()
        entry = _n(primary.get("trigger") or primary.get("entry_reference"))
        stop = _n(primary.get("stop"))
        targets = [_n(x) for x in (primary.get("targets") or [])[:4] if _n(x) is not None]
        if order_type and entry is not None and stop is not None:
            execution_text = (
                f"แผนเทรด: {order_type} {_f(entry)} | SL {_f(stop)}"
                + (" | " + " | ".join(f"TP{i} {_f(tp)}" for i, tp in enumerate(targets, 1)) if targets else "")
                + "."
            )
        elif support is not None and resistance is not None:
            execution_text = (
                f"ตอนนี้ยังไม่มีจุดที่ควรไล่ราคา. ถ้าทะลุ {_f(resistance)} ให้ตามขึ้น; "
                f"ถ้าหลุด {_f(support)} ให้ตามลง."
            )
        else:
            execution_text = "ตอนนี้ยังไม่มีแผนที่มีจุดเข้าและจุดตัดขาดทุนชัดพอ."

    canonical_evidence_present = any([
        bool(levels),
        bool(gamma),
        bool(flow),
        bool(technical),
        bool(liquidity),
        bool(vol),
    ])
    if not canonical_evidence_present:
        legacy_parts = [
            str(ai_result.get("market_overview") or ai_result.get("what") or "").strip(),
            str(ai_result.get("why") or "").strip(),
        ]
        legacy_parts = [x for x in legacy_parts if x]
        if legacy_parts:
            return "\n\n".join(legacy_parts)

    execution_text += " สิ่งที่จะทำให้ผมเปลี่ยนมุมมองคือราคายืนเหนือ/ใต้ระดับสำคัญแล้วอยู่ได้จริง หรือกลับเข้ากรอบอย่างชัดเจน"
    
    context = []
    futures = _n(parsed.get("future_price"))
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff"))
    dte = _n(parsed.get("dte"))
    if futures is not None:
        context.append(f"FUT {_f(futures)}")
    if basis is not None:
        context.append(f"Basis {basis:+.2f}")
    if dte is not None:
        context.append(f"DTE {_f(dte,2)}")

    footer = "บริบท: " + " • ".join(context) if context else ""
    return "\n\n".join(x for x in (opening, oi_text, oi_effect_text, option_text, execution_text) if x)

def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
