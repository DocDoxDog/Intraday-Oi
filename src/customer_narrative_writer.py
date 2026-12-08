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
                "ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขายจาก OI อย่างเดียว และเราไม่ได้เห็น inventory ของ dealer จริง. "
                "ในมุม dealer การ hedge จะตอบสนองตาม exposure ที่เกิดขึ้น แต่ไม่ควรเอา hypothesis นี้ไปแทนพฤติกรรมราคาจริง"
            )
        return (
            f"OI เพิ่มทั้งสองฝั่ง ({' / '.join(parts)}) จึงมองเป็นการวางสถานะสองด้านมากกว่าการเลือกทางเดียว. "
            "ความหมายของการเพิ่ม/ลด OI ต้องอ่านร่วมกับ price reaction, strike location, Gamma และ IV; "
            "ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขายจาก OI อย่างเดียว และเราไม่เห็น inventory ของ dealer จริง; "
            "ในมุม dealer การ hedge เป็นเพียง hypothesis ไม่ใช่หลักฐานว่าใครถือสถานะอะไร; "
            "จึงไม่สรุปเจตนาจาก OI เพียงตัวเดียว"
        )

    if call_change is not None and call_change > 0:
        target = _n(call_nodes[0][0]) if call_nodes else call_wall
        relation = "เหนือราคา" if current is not None and target is not None and target > current else "ใต้ราคา" if current is not None and target is not None and target < current else "ใกล้ราคาปัจจุบัน"
        return (
            f"ด้าน OI รอบนี้ Call เพิ่ม +{call_change:,.0f} ที่ {_f(target)} ({relation}). "
            "จุดนี้ต้องอ่านต่อว่าราคาเข้าหาแล้วผ่านได้หรือถูกกดกลับ; OI ยังไม่บอกว่าใครเป็นคนซื้อหรือขาย. "
            "เราไม่ได้เห็น inventory ของ dealer จริง จึงมองในมุม dealer เป็นเพียง hypothesis"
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
        return "NEWS — รอบนี้ยังไม่พบข่าว USD ใหม่ที่มีน้ำหนักต่อทอง"

    lines = ["NEWS"]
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
        line = f"{headline} — {bias_text}"
        if status:
            line += f" [{status}]"
        if why:
            line += f". {why}"
        lines.append(line)
    return "\n".join(lines)



def _human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Write a compact market note in plain Thai.

    The customer should understand the market in one read:
    where price is, what matters, what would invalidate the view, and what
    the current action is. Technical data remains available to the system, but
    unnecessary jargon is intentionally kept out of the customer prose.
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
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    gex = _n(gamma.get("net_gex"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    iv_change = _n(vol.get("iv_change_1h"))

    def trend(tf: str) -> str:
        value = str(((technical.get(tf) or {}).get("trend") or "")).lower()
        return {
            "bullish": "ขึ้น",
            "bearish": "ลง",
            "mixed": "ยังไม่ชัด",
            "neutral": "ยังไม่ชัด",
        }.get(value, "ยังไม่ชัด")

    h4 = trend("h4")
    h1 = trend("h1")
    m15 = trend("m15")
    m5 = trend("m5")

    decision = state.get("decision") or {}
    structural_bias = str(
        decision.get("structural_bias")
        or ai_result.get("structural_bias")
        or ai_result.get("bias")
        or "MIXED"
    ).upper()
    if structural_bias in {"BULLISH", "BUY", "LONG"}:
        main_view = "ภาพใหญ่ยังเอียงขึ้น"
    elif structural_bias in {"BEARISH", "SELL", "SHORT"}:
        main_view = "ภาพใหญ่ยังเอียงลง"
    else:
        main_view = "ภาพใหญ่ยังไม่เลือกทาง"

    thesis = state.get("thesis") or {}
    primary_thesis = str(
        thesis.get("primary_thesis")
        or thesis.get("primary")
        or thesis.get("market_read")
        or ""
    ).strip().rstrip(".")

    if support is not None and resistance is not None and current is not None:
        if support < current < resistance:
            opening = (
                f"ตอนนี้ทองอยู่ที่ {_f(current)} ในกรอบ {_f(support)}–{_f(resistance)}. "
                f"{main_view}; H4 {h4} / H1 {h1} แต่ระยะสั้น M15 {m15} / M5 {m5}. "
                "กลางกรอบยังไม่ใช่จุดที่ผมอยากไล่ราคา."
            )
        elif current >= resistance:
            opening = (
                f"ตอนนี้ทองอยู่ที่ {_f(current)} และกำลังทดสอบเหนือ {_f(resistance)}. "
                f"{main_view}; ต้องดูว่าราคายืนเหนือระดับนี้ได้จริงหรือไหลกลับเข้ากรอบ."
            )
        else:
            opening = (
                f"ตอนนี้ทองอยู่ที่ {_f(current)} และหลุดใต้ {_f(support)}. "
                f"{main_view}; ต้องดูว่าราคายืนต่ำกว่าระดับนี้ได้จริงหรือกลับเข้ากรอบ."
            )
    else:
        opening = f"ตอนนี้ทองอยู่แถว {_f(current)}. {main_view}; H4 {h4} / H1 {h1} / M15 {m15} / M5 {m5}."

    journey = ((raw.get("market_psychology") or {}).get("price_journey") or {}).get("timeframes", {}).get("m15") or {}
    origin_close = _n(journey.get("origin_close"))
    if origin_close is not None and current is not None:
        opening += f" ราคาทองเดินจาก {_f(origin_close)} มาบริเวณ {_f(current)}"
    preferred_action = str(thesis.get("preferred_action") or "").strip()
    if primary_thesis:
        opening = f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ {primary_thesis}. " + opening
    if preferred_action:
        opening += f" ตอนนี้ {preferred_action}. "

    put_change = _n(flow.get("oi_change_put"))
    call_change = _n(flow.get("oi_change_call"))
    if put_change is None:
        put_change = _n(flow.get("delta_oi_put"))
    if call_change is None:
        call_change = _n(flow.get("delta_oi_call"))

    call_nodes = _closest_change_strikes(parsed, side="CALL", current=current)
    put_nodes = _closest_change_strikes(parsed, side="PUT", current=current)

    if put_change is not None or call_change is not None:
        oi_bits = []
        if put_change is not None:
            oi_bits.append(f"Put {put_change:+,.0f}")
        if call_change is not None:
            oi_bits.append(f"Call {call_change:+,.0f}")
        oi_text = "OI รอบนี้เปลี่ยน " + " / ".join(oi_bits) + ". "
        if call_nodes or put_nodes:
            changed_points = []
            if call_nodes:
                changed_points.append(f"Call {_f(call_nodes[0][0])}")
            if put_nodes:
                changed_points.append(f"Put {_f(put_nodes[0][0])}")
            oi_text += "จุดที่ต้องดูต่อคือ " + " / ".join(changed_points) + ". "
        oi_text += (
            "OI บอกได้ว่ามีการเปลี่ยนสถานะ แต่ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย "
            "และเราไม่เห็น inventory ของ dealer จริง. "
            "ในมุม dealer การ hedge เป็นเพียง hypothesis ไม่ใช่หลักฐานว่าใครถือสถานะอะไร. "
            "ความหมายของการเพิ่ม/ลด OI ต้องดูราคาและตำแหน่งของ strike ร่วมกัน. ดังนั้น OI ใช้ประกอบราคา ไม่ใช้ OI ตัวเดียวตัดสินทิศทาง."
        )
    else:
        oi_text = "รอบนี้ OI ยังไม่เปลี่ยนชัดพอจะใช้เป็นตัวช่วยเลือกฝั่ง."

    oi_effect_text = _oi_effect_story(parsed, current)

    option_bits: list[str] = []
    next_up = _n(levels.get("gamma_wall_up_next"))
    next_down = _n(levels.get("gamma_wall_down_next"))
    if next_up is not None:
        option_bits.append(f"ถ้าผ่านโซนต้าน เป้าหมายถัดไปที่ข้อมูลชี้ไว้คือ {_f(next_up)}.")
    if next_down is not None:
        option_bits.append(f"ถ้าหลุดโซนรับ จุดถัดไปที่ต้องจับตาคือ {_f(next_down)}.")
    if put_wall is not None and call_wall is not None:
        option_bits.append(
            f"โซนที่ตลาดต้องตอบสนองคือรับแถว {_f(put_wall)} และต้านแถว {_f(call_wall)}."
        )
    if gamma_flip is not None and current is not None:
        side = "เหนือ" if current >= gamma_flip else "ใต้"
        option_bits.append(f"Gamma เปลี่ยนโซนแถว {_f(gamma_flip)}; ตอนนี้ราคาอยู่{side}ระดับนี้.")
    elif gex is not None:
        if gex > 0:
            option_bits.append("Gamma เป็นบวก จึงมีโอกาสเห็นราคาชะลอเมื่อชนระดับสำคัญ.")
        elif gex < 0:
            option_bits.append("Gamma เป็นลบ จึงต้องระวังการวิ่งแรงเมื่อราคาหลุดระดับสำคัญ.")

    if iv is not None:
        if iv_change is not None and abs(iv_change) >= 0.15:
            option_bits.append(f"IV อยู่ที่ {iv:.2f}% และกำลังเปลี่ยน จึงควรระวังช่วงที่ราคาเหวี่ยงแรงขึ้น.")
        else:
            option_bits.append(f"IV อยู่ที่ {iv:.2f}% และตอนนี้ยังไม่ใช่ตัวเร่งหลัก.")

    expiry_intelligence = raw.get("expiry_intelligence") or {}
    roll = ((expiry_intelligence.get("comparison") or {}).get("front_to_next") or {})
    if roll.get("roll_candidate"):
        front_code = roll.get("front_code") or "front"
        next_code = roll.get("next_code") or "next"
        estimated = _n(roll.get("estimated_roll_oi"))
        estimate_text = f" ราว {estimated:,.0f} OI" if estimated is not None else ""
        option_bits.append(
            f"Expiry {front_code} → {next_code} มีสัญญาณย้าย OI ไปสัญญาถัดไป (possible roll){estimate_text} แต่ไม่ใช้เป็น direction เดี่ยว."
        )

    squeeze = (raw.get("market_psychology") or {}).get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").upper()
    if squeeze_status in {"TRIGGERED", "DEVELOPING"}:
        option_bits.append("มี squeeze เริ่มต้น แต่ยังไม่ควรไล่ตามจนกว่าราคาจะยืนยัน.")
    elif squeeze_status:
        option_bits.append("squeeze ยังไม่ยืนยัน จึงไม่ใช้เป็นเหตุผลเข้าเทรด.")

    liquidity_gate = str(liquidity.get("gate") or "").upper()
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    if liquidity_gate in {"WAITING", "SWEEP_PENDING"}:
        wait_event = {
            "BUY_SIDE_SWEEP": "รอการกวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "รอการกวาดสภาพคล่องฝั่งขาย",
        }.get(preferred_event)
        if wait_event:
            option_bits.append(wait_event + " แล้วดูการตอบสนองของราคา.")

    option_text = " ".join(option_bits)

    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    primary = execution.get("primary_setup") or {}
    if not isinstance(primary, dict):
        primary = {}
    route = str(primary.get("route") or "").upper()
    action_map = {
        "BUY_BREAKOUT": "รอเบรกแนวต้านแล้วค่อยตาม",
        "LONG_RECLAIM": "รอเบรกแนวต้านแล้วค่อยตาม",
        "BUY_SUPPORT": "รอรับที่แนวรับแล้วดูแรงตอบสนอง",
        "LONG_SUPPORT": "รอรับที่แนวรับแล้วดูแรงตอบสนอง",
        "SELL_REJECTION": "รอไม่ผ่านแนวต้านแล้วค่อยขาย",
        "SHORT_REJECTION": "รอไม่ผ่านแนวต้านแล้วค่อยขาย",
        "SELL_BREAKDOWN": "รอหลุดแนวรับแล้วค่อยขาย",
        "SHORT_BREAKDOWN": "รอหลุดแนวรับแล้วค่อยขาย",
        "WAIT_RANGE": "รอให้ราคามาถึงขอบกรอบก่อนเลือกฝั่ง",
    }
    action_text = action_map.get(route, "")
    if not action_text:
        event_text = _pending_condition(primary)
        if event_text and event_text != "รอเงื่อนไขตาม execution plan":
            action_text = event_text

    if support is not None and resistance is not None:
        decision_gate = (
            f"จุดเปลี่ยนมีแค่สองฝั่ง: ยืนเหนือ {_f(resistance)} ให้ได้จริง หรือหลุด {_f(support)} แล้วอยู่ต่ำกว่าระดับนั้น. "
            + (action_text + "." if action_text else "ตอนนี้ยังไม่ไล่ราคา.")
        )
    else:
        decision_gate = action_text + "." if action_text else "ตอนนี้ยังไม่ไล่ราคา."

    news_text = _news_tail(parsed)
    return "\n\n".join(
        x for x in (opening, oi_text, oi_effect_text, option_text, decision_gate, news_text) if x
    )

def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
