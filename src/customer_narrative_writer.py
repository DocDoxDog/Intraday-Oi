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
                "ΔOI แสดงการเปลี่ยนยอดคงค้าง แต่ไม่ระบุว่าฝั่งที่เพิ่มเป็นผู้ซื้อหรือผู้เขียนสัญญา จึงต้องอ่านร่วมกับ price reaction และ IV"
            )
        return (
            f"OI เพิ่มทั้งสองฝั่ง ({' / '.join(parts)}) จึงมองเป็นการวางสถานะสองด้านมากกว่าการเลือกทางเดียว. "
            "ความหมายของการเพิ่ม/ลด OI ต้องอ่านร่วมกับ price reaction, strike location, Gamma และ IV; "
            "ΔOI แสดงการเปลี่ยนยอดคงค้าง แต่ไม่ระบุว่าฝั่งที่เพิ่มเป็นผู้ซื้อหรือผู้เขียนสัญญา"
        )

    if call_change is not None and call_change > 0:
        target = _n(call_nodes[0][0]) if call_nodes else call_wall
        relation = "เหนือราคา" if current is not None and target is not None and target > current else "ใต้ราคา" if current is not None and target is not None and target < current else "ใกล้ราคาปัจจุบัน"
        return (
            f"ด้าน OI รอบนี้ Call เพิ่ม +{call_change:,.0f} ที่ {_f(target)} ({relation}). "
            "จุดนี้ต้องอ่านต่อว่าราคาเข้าหาแล้วผ่านได้หรือถูกกดกลับ; ΔOI ไม่ได้ระบุว่าฝั่งที่เพิ่มเป็นผู้ซื้อหรือผู้เขียน"
        )

    if put_change is not None and put_change > 0:
        target = _n(put_nodes[0][0]) if put_nodes else put_wall
        relation = "เหนือราคา" if current is not None and target is not None and target > current else "ใต้ราคา" if current is not None and target is not None and target < current else "ใกล้ราคาปัจจุบัน"
        return (
            f"ด้าน OI รอบนี้ Put เพิ่ม +{put_change:,.0f} ที่ {_f(target)} ({relation}). "
            "ถ้าอยู่ใต้ราคาให้ดูเป็นฐานก่อน; ถ้าอยู่เหนือราคาอย่ารีบเรียกว่าแนวรับ ต้องดูว่าราคาจะถูกกดหรือผ่านได้"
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
                            "อยู่เหนือราคาและกำลังเป็นจุดที่ต้องพิสูจน์: ถ้าผ่านแล้วอยู่ได้ น้ำหนักฝั่งขึ้นเพิ่ม; "
                            "ถ้าชนแล้วโดนกดกลับ จุดนี้มีโอกาสทำหน้าที่เป็นต้าน"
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


def _pending_condition(order: dict[str, Any]) -> str:
    """Render the execution gate for a pending route without inventing conditions."""
    if not isinstance(order, dict):
        return "รอเงื่อนไขจาก execution plan"

    event = str(
        order.get("event_required")
        or order.get("preferred_liquidity_event")
        or ""
    ).strip().upper()
    event_map = {
        "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อแล้วดู rejection/acceptance",
        "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขายแล้วดู rejection/acceptance",
        "BUY_SIDE_LIQUIDITY": "ทดสอบสภาพคล่องฝั่งซื้อแล้วดู price reaction",
        "SELL_SIDE_LIQUIDITY": "ทดสอบสภาพคล่องฝั่งขายแล้วดู price reaction",
    }

    confirmation = order.get("confirmation") or order.get("conditions") or []
    if isinstance(confirmation, str):
        confirmation_items = [confirmation]
    elif isinstance(confirmation, (list, tuple)):
        confirmation_items = [str(x).strip() for x in confirmation if str(x).strip()]
    else:
        confirmation_items = []

    action = str(order.get("action") or "").strip()
    if action:
        return action

    if event in event_map and confirmation_items:
        return f"{event_map[event]}; " + " → ".join(confirmation_items[:2])
    if event in event_map:
        return event_map[event]
    if confirmation_items:
        return " → ".join(confirmation_items[:2])

    route = str(order.get("route") or order.get("strategy") or "").strip()
    route_map = {
        "LONG_RECLAIM": "เบรกขึ้นแล้ว retest ยืนได้",
        "BUY_BREAKOUT": "เบรกขึ้นแล้ว retest ยืนได้",
        "LONG_SUPPORT": "แตะรับแล้วมีแรงตอบสนองขึ้น",
        "BUY_SUPPORT": "แตะรับแล้วมีแรงตอบสนองขึ้น",
        "SHORT_REJECTION": "ทดสอบต้านแล้ว rejection",
        "SELL_REJECTION": "ทดสอบต้านแล้ว rejection",
        "SHORT_BREAKDOWN": "หลุดแนวรับแล้ว retest ไม่ผ่าน",
        "SELL_BREAKDOWN": "หลุดแนวรับแล้ว retest ไม่ผ่าน",
    }
    return route_map.get(route.upper(), "รอเงื่อนไขตาม execution plan")



def _news_tail(parsed: dict[str, Any]) -> str:
    """Render a compact, source-bound news section at the bottom of the analyst note."""
    raw = parsed.get("raw_series") or {}
    intelligence = raw.get("news_intelligence") or {}
    state = raw.get("news_state") or {}
    context_present = (
        "news_context" in parsed
        or "news_intelligence" in raw
        or "news_state" in raw
    )
    if not context_present:
        return ""

    candidates = (
        intelligence.get("primary_stories")
        or state.get("announcement_candidates")
        or parsed.get("news_context")
        or []
    )
    if not isinstance(candidates, list):
        candidates = []

    selected: list[dict[str, Any]] = []
    seen_clusters: set[str] = set()
    for row in candidates:
        if not isinstance(row, dict):
            continue
        freshness = str(row.get("freshness") or "").upper()
        novelty = str(row.get("novelty") or "").upper()
        age = _n(row.get("story_age_hours"))
        if freshness == "STALE" or (age is not None and age > 72):
            continue
        cluster = str(row.get("story_cluster_id") or row.get("external_id") or row.get("headline") or "")
        if cluster in seen_clusters:
            continue
        seen_clusters.add(cluster)
        selected.append(row)
        if len(selected) >= 2:
            break

    event_actions = ((raw.get("news_event") or {}).get("alert_actions") or [])
    for row in event_actions:
        if not isinstance(row, dict):
            continue
        if row.get("event_phase") and all(
            str(row.get("headline") or "") != str(x.get("headline") or "")
            for x in selected
            if isinstance(x, dict)
        ):
            selected.insert(0, row)
            break
    selected = selected[:2]

    if not selected:
        return "📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)\n• รอบนี้ยังไม่พบข่าว USD ใหม่ที่มีน้ำหนักต่อทอง"

    lines = ["📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)"]
    for row in selected:
        headline = str(row.get("headline") or "").strip()
        if len(headline) > 150:
            headline = headline[:147].rstrip() + "..."
        impact = str(row.get("impact_tier") or "").upper()
        novelty = str(row.get("novelty") or "").upper()
        phase = str(row.get("event_phase") or "").upper()
        bias = str(row.get("gold_bias") or "").upper()
        bias_text = {
            "BULLISH": "หนุนทอง",
            "POSITIVE": "หนุนทอง",
            "POTENTIALLY_POSITIVE": "อาจหนุนทอง",
            "POTENTIALLY_SUPPORTIVE": "อาจหนุนทอง",
            "BEARISH": "กดดันทอง",
            "NEGATIVE": "กดดันทอง",
            "POTENTIALLY_NEGATIVE": "อาจกดดันทอง",
        }.get(bias, "ยังไม่ชัด")
        status_parts = [x for x in (impact if impact else None, novelty if novelty else None, phase if phase else None) if x]
        status = " / ".join(status_parts)
        why = str(row.get("why_it_matters") or row.get("summary") or "").strip()
        if len(why) > 180:
            why = why[:177].rstrip() + "..."
        line = f"• {headline}"
        if status:
            line += f" [{status}]"
        line += f"\n  ผลกระทบ: {bias_text}"
        if why:
            line += f" — {why}"
        phase_text = {
            "PRE": "รอแถลงสด/ตัวเลขจริง",
            "RELEASE": "ใช้ตัวเลขจริงเป็นตัวเร่ง ไม่เข้าเทรดจากการคาดการณ์",
            "POST": "รอให้ตลาดย่อยข้อมูลแล้วดูการปิดแท่ง M15",
        }.get(phase)
        if phase_text:
            line += f"\n  แนวทาง: {phase_text}"
        lines.append(line)
    return "\n".join(lines)



def _human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Render the existing deterministic analysis as a trading-first desk note.

    This function deliberately does not recalculate market state or alter trade
    authority. It only changes ordering, wording, and repetition so the reader
    can answer: where is price, what level matters, what invalidates the idea,
    and what should I do now?
    """
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    liquidity = state.get("liquidity") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}

    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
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
        return {
            "bullish": "ขาขึ้น",
            "bearish": "ขาลง",
            "mixed": "กลาง",
            "neutral": "กลาง",
        }.get(value, "ยังไม่ชัด")

    h4, h1, m15, m5 = trend("h4"), trend("h1"), trend("m15"), trend("m5")

    put_change = _n(flow.get("oi_change_put"))
    call_change = _n(flow.get("oi_change_call"))
    if put_change is None:
        put_change = _n(flow.get("delta_oi_put"))
    if call_change is None:
        call_change = _n(flow.get("delta_oi_call"))

    call_nodes = _closest_change_strikes(parsed, side="CALL", current=current)
    put_nodes = _closest_change_strikes(parsed, side="PUT", current=current)

    primary_thesis = str(
        thesis.get("primary")
        or thesis.get("primary_thesis")
        or thesis.get("market_read")
        or ""
    ).strip().rstrip(".")
    preferred_action = str(thesis.get("preferred_action") or "").strip()

    psychology = raw.get("market_psychology") or {}
    positioning_intent = psychology.get("positioning_intent") or {}
    market_game = positioning_intent.get("market_game") or {}
    players = psychology.get("players") or {}
    strongest_player = players.get("strongest") or {}
    fresh_wall_events = psychology.get("fresh_wall_events") or []

    # Price location and timeframe structure.
    if support is not None and resistance is not None and current is not None:
        if support < current < resistance:
            location = (
                f"ราคายังเคลื่อนไหวในกรอบ {_f(support)}–{_f(resistance)} ที่ {_f(current)} "
                f"โดย H4 {h4} / H1 {h1} / M15 {m15} / M5 {m5}"
            )
        elif current >= resistance:
            location = (
                f"ราคาอยู่เหนือขอบบน {_f(resistance)} ที่ {_f(current)} "
                f"โดย H4 {h4} / H1 {h1} / M15 {m15} / M5 {m5}"
            )
        else:
            location = (
                f"ราคาอยู่ต่ำกว่าขอบล่าง {_f(support)} ที่ {_f(current)} "
                f"โดย H4 {h4} / H1 {h1} / M15 {m15} / M5 {m5}"
            )
    else:
        location = f"ราคาอยู่บริเวณ {_f(current)} โดย H4 {h4} / H1 {h1} / M15 {m15} / M5 {m5}"

    state_line = f"ภาพราคาปัจจุบัน: {location}."
    if primary_thesis:
        state_line = f"ข้อสังเกตหลักคือ {primary_thesis}. {state_line}"
    if preferred_action:
        state_line += f" เงื่อนไขที่ต้องรอคือ {preferred_action}"

    levels_lines: list[str] = []
    if resistance is not None:
        levels_lines.append(f"ขอบบน {_f(resistance)}")
    if support is not None:
        levels_lines.append(f"ขอบล่าง {_f(support)}")
    if gamma_flip is not None:
        relation = "เหนือ" if current is not None and current >= gamma_flip else "ใต้"
        levels_lines.append(f"Gamma Flip {_f(gamma_flip)} (ราคาปัจจุบันอยู่{relation})")
    if put_wall is not None:
        levels_lines.append(f"Put Wall {_f(put_wall)}")
    if call_wall is not None:
        levels_lines.append(f"Call Wall {_f(call_wall)}")
    if next_up is not None or next_down is not None:
        next_levels = []
        if next_up is not None:
            next_levels.append(f"บน {_f(next_up)}")
        if next_down is not None:
            next_levels.append(f"ล่าง {_f(next_down)}")
        levels_lines.append("โซนถัดไป " + " / ".join(next_levels))

    # Institutional / leveraged-portfolio incentives are described as mechanisms,
    # then checked against the observed price path rather than asserted as positions.
    institutional_parts: list[str] = []
    game_read = str(market_game.get("read") or "").strip()
    dealer_mechanism = str(market_game.get("dealer_mechanism") or "").strip()
    game_action = str(market_game.get("our_action") or "").strip()
    if game_read:
        institutional_parts.append(game_read)
    if dealer_mechanism:
        institutional_parts.append(
            "ในเชิงกลไกการ hedge: " + dealer_mechanism
        )
    if strongest_player.get("read"):
        institutional_parts.append(strongest_player.get("read"))
    if game_action:
        institutional_parts.append("สิ่งที่ต้องเห็นจากราคาต่อไปคือ " + game_action)

    if current is not None and gamma_flip is not None:
        if current < gamma_flip:
            institutional_parts.append(
                f"ราคายังอยู่ใต้ Gamma Flip {_f(gamma_flip)}; ในแบบจำลองนี้แรง hedge มีโอกาสขยายการเคลื่อนไหวเมื่อราคาเร่งออกจากโซน "
                "จึงต้องระวังการไล่ตามแท่งที่ยืดตัวและให้ความสำคัญกับการยืนราคา/รีเทสต์"
            )
        else:
            institutional_parts.append(
                f"ราคาอยู่เหนือ Gamma Flip {_f(gamma_flip)}; โครงสร้างมีโอกาสหน่วงการแกว่งใกล้ระดับที่มีสัญญากระจุกตัว "
                "จนกว่าจะเห็นการยอมรับราคาเหนือ/ใต้กรอบอย่างชัดเจน"
            )
    if institutional_parts:
        institutional_parts.append(
            "สำหรับกองทุนที่คุม leverage, VaR และ margin การขยายตัวของราคา/IV อาจเพิ่มแรงจูงใจให้ลด gross exposure หรือ hedge ความเสี่ยง "
            "ซึ่งอาจเร่งการเคลื่อนไหวเมื่อสภาพคล่องบางลง; นี่เป็นกลไกด้านการบริหารความเสี่ยง ไม่ใช่การระบุว่ากองทุนรายใดกำลังถือสถานะใด"
        )

    if fresh_wall_events:
        event = fresh_wall_events[-1]
        wall = str(event.get("wall") or "").upper().replace("_", " ")
        reaction = str(event.get("reaction") or "").upper()
        reaction_th = {
            "ACCEPT_UP": "ราคาปิดยอมรับเหนือระดับ",
            "REJECT_UP": "ราคาถูกปฏิเสธจากด้านบน",
            "ACCEPT_DOWN": "ราคาปิดยอมรับต่ำกว่าระดับ",
            "REJECT_DOWN": "ราคาถูกดึงกลับจากด้านล่าง",
        }.get(reaction, reaction or "ยังไม่ชัด")
        event_level = _n(event.get("level"))
        institutional_parts.append(
            f"ปฏิกิริยาล่าสุดที่ {wall or 'Wall'} "
            f"{_f(event_level) if event_level is not None else ''}: {reaction_th}"
        )

    # OI is structural context. Keep one concise statement about what ΔOI can and cannot identify.
    oi_lines: list[str] = []
    if put_change is not None or call_change is not None:
        oi_lines.append(
            f"การเปลี่ยน OI รอบนี้: Put {put_change:+,.0f}" if put_change is not None else "การเปลี่ยน OI รอบนี้: Put —"
        )
        oi_lines[-1] += f" | Call {call_change:+,.0f}" if call_change is not None else " | Call —"
        changed = []
        if put_nodes:
            changed.append(f"Put Strike {_f(put_nodes[0][0])}")
        if call_nodes:
            changed.append(f"Call Strike {_f(call_nodes[0][0])}")
        if changed:
            oi_lines.append("Strike ที่เปลี่ยนเด่น: " + " / ".join(changed))
    else:
        oi_lines.append("รอบนี้ไม่มี ΔOI จากแหล่งข้อมูลที่เพียงพอสำหรับสรุปการเปลี่ยนสถานะ")
    oi_effect = _oi_effect_story(parsed, current)
    if oi_effect:
        oi_effect = oi_effect.replace(
            "จุดที่การเปลี่ยน OI มีผลต่อเกมตอนนี้คือ ",
            "การอ่าน Strike: ",
            1,
        )
    oi_lines.append(
        "ΔOI บอกการเปลี่ยนยอดคงค้าง แต่ไม่แยกว่าฝั่งที่เพิ่มเป็นผู้ซื้อหรือผู้เขียนสัญญา "
        "จึงต้องยืนยันด้วยตำแหน่ง Strike, การตอบสนองของราคา และ IV"
    )

    # Separate aggregate GEX from the local regime around Gamma Flip.
    context_lines: list[str] = []
    if gex is not None:
        context_lines.append(f"Net GEX {gex/1_000_000:+.2f}M (ค่า GEX รวมของชุดสัญญา)")
    if gamma_flip is not None and current is not None:
        if current < gamma_flip:
            context_lines.append(
                f"ราคาอยู่ใต้ Gamma Flip {_f(gamma_flip)}: local regime ยังเปราะบางต่อการเร่งตัวเมื่อหลุดระดับ "
                "แม้ Net GEX รวมจะเป็นบวก"
            )
        else:
            context_lines.append(
                f"ราคาอยู่เหนือ Gamma Flip {_f(gamma_flip)}: local regime มีแนวโน้มหน่วงการแกว่งใกล้โซนสัญญากระจุกตัว"
            )
    elif gex is not None:
        context_lines.append(
            "ยังไม่มี Gamma Flip ที่ใช้แยก local regime จึงไม่ใช้ Net GEX รวมเพียงค่าเดียวสรุปแรงหน่วง/เร่งที่ราคาปัจจุบัน"
        )

    if iv is not None:
        if iv_change is not None and abs(iv_change) >= 0.15:
            context_lines.append(f"IV {_f(iv)}% เปลี่ยน {iv_change:+.2f} จุด")
        else:
            context_lines.append(f"IV {_f(iv)}% ยังไม่เร่งจาก baseline ที่มี")
    squeeze = psychology.get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").upper()
    if squeeze_status in {"TRIGGERED", "DEVELOPING"}:
        context_lines.append("Squeeze proxy กำลังพัฒนา จึงไม่ไล่ราคาโดยไม่มีการยืนยัน")
    elif squeeze_status:
        context_lines.append("Squeeze proxy ยังไม่ยืนยัน")

    gate = str(liquidity.get("gate") or "").upper()
    preferred = str(liquidity.get("preferred_event") or "").upper()
    if gate in {"WAITING", "SWEEP_PENDING"}:
        event_text = {
            "BUY_SIDE_SWEEP": "รอการกวาดสภาพคล่องฝั่งซื้อและดู rejection/acceptance",
            "SELL_SIDE_SWEEP": "รอการกวาดสภาพคล่องฝั่งขายและดู rejection/acceptance",
        }.get(preferred, "รอ price reaction ที่ระดับสำคัญ")
        context_lines.append(event_text)

    expiry_intelligence = raw.get("expiry_intelligence") or {}
    roll = ((expiry_intelligence.get("comparison") or {}).get("front_to_next") or {})
    if roll.get("roll_candidate"):
        front_code = roll.get("front_code") or "front"
        next_code = roll.get("next_code") or "next"
        estimated = _n(roll.get("estimated_roll_oi"))
        suffix = f" ราว {estimated:,.0f} OI" if estimated is not None else ""
        context_lines.append(
            f"Expiry {front_code} → {next_code}: มีลักษณะเป็นการย้าย OI ที่อาจเกิดขึ้น{suffix}; "
            "ใช้เป็นบริบทของการเปลี่ยนสัญญา ไม่ใช่สัญญาณทิศทาง"
        )

    # Expectation is conditional: describe what validates and what invalidates the current thesis.
    trade = ai_result.get("trade_plan") or {}
    direction = str(trade.get("direction") or trade.get("bias") or "").upper()
    status = str(trade.get("status") or "").upper()
    action_lines: list[str] = []
    if direction:
        action_lines.append(f"ทิศทางที่มีน้ำหนัก: {direction}")
    status_labels = {
        "WAIT": "รอเงื่อนไข",
        "CONDITIONAL": "แผนแบบมีเงื่อนไข",
        "NO TRADE": "งดคำสั่งใหม่",
        "NO_TRADE": "งดคำสั่งใหม่",
        "INVALID": "ข้อมูลไม่ผ่านการตรวจสอบ",
    }
    if status:
        action_lines.append(f"สถานะแผน: {status_labels.get(status, status)}")

    if support is not None and resistance is not None:
        if current is not None and support < current < resistance:
            action_lines.append(f"ไม่ไล่ราคากลางกรอบ {_f(support)}–{_f(resistance)}")
        action_lines.append(
            f"ยืนยันขึ้นเมื่อราคาปิดและยืนเหนือ {_f(resistance)}; "
            f"ยืนยันลงเมื่อราคาปิดและยืนต่ำกว่า {_f(support)}"
        )
    else:
        action_lines.append("รอให้ราคายืนยันการผ่านหรือหลุดระดับหลักด้วยการปิดแท่ง")

    journey = ((psychology.get("price_journey") or {}).get("timeframes") or {}).get("m15") or {}
    origin_close = _n(journey.get("origin_close"))
    if origin_close is not None and current is not None:
        action_lines.append(f"จากช่วงต้นของ Price Journey ที่ {_f(origin_close)} ถึงปัจจุบัน {_f(current)}")

    if support is not None and resistance is not None:
        decision_line = (
            f"ความคาดหวังหลักยังมีเงื่อนไข: ฝั่งขึ้นจะมีน้ำหนักเมื่อราคายืนเหนือ {_f(resistance)} ได้; "
            f"ฝั่งลงจะมีน้ำหนักเมื่อราคาหลุด {_f(support)} และรีเทสต์ไม่ผ่าน. "
            "หากราคาแกว่งกลับเข้ากรอบ ให้ยกเลิกการเร่งตามทิศทางและประเมินใหม่"
        )
    else:
        decision_line = (
            "ความคาดหวังหลักยังเป็นแบบมีเงื่อนไข: รอการปิดแท่งยืนยันนอกระดับสำคัญและรีเทสต์ก่อน "
            "หากราคากลับเข้ากรอบให้ลดน้ำหนักสมมติฐาน breakout"
        )

    news_text = _news_tail(parsed)
    sections = [
        ("โครงสร้างราคาและโมเมนตัม", state_line + (f" ระดับสำคัญ: {' | '.join(levels_lines)}." if levels_lines else "")),
        ("กลไกตลาดและผู้เล่นสถาบัน", " ".join(institutional_parts)),
        ("มุมมองออปชันและสถานะคงค้าง (OI)", " ".join(oi_lines) + (f" {oi_effect}" if oi_effect else "")),
        ("Gamma / IV / Liquidity", " | ".join(context_lines)),
        ("กลยุทธ์", " | ".join(action_lines) + " | " + decision_line),
        ("", news_text),
    ]
    rendered_sections = []
    for title, text in sections:
        if not text or not text.strip():
            continue
        body = text.strip()
        rendered_sections.append(f"{title}\n{body}".strip() if title else body)
    return "\n\n".join(rendered_sections)


def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
