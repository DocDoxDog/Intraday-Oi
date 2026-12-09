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
    """Render source-bound USD macro/news in the desk format used by customers."""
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

    event_actions = ((raw.get("news_event") or {}).get("alert_actions") or [])
    ordered = [x for x in event_actions if isinstance(x, dict)] + [
        x for x in candidates if isinstance(x, dict)
    ]

    for row in ordered:
        freshness = str(row.get("freshness") or "").upper()
        age = _n(row.get("story_age_hours"))
        if freshness == "STALE" or (age is not None and age > 72):
            continue
        cluster = str(
            row.get("story_cluster_id")
            or row.get("external_id")
            or row.get("headline")
            or ""
        )
        if cluster in seen_clusters:
            continue
        seen_clusters.add(cluster)
        selected.append(row)
        if len(selected) >= 2:
            break

    if not selected:
        return (
            "📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)\n"
            "รอบนี้ยังไม่พบข่าว USD ใหม่ที่มีน้ำหนักต่อทองคำ"
        )

    def _impact_text(row: dict[str, Any]) -> str:
        headline = str(row.get("headline") or "").strip()
        actual = row.get("actual")
        forecast = row.get("forecast")
        previous = row.get("previous")
        gold_bias = str(row.get("gold_bias") or "").upper()
        why = str(row.get("why_it_matters") or row.get("summary") or "").strip()

        numbers = []
        if actual not in (None, ""):
            numbers.append(f"Actual {actual}")
        if forecast not in (None, ""):
            numbers.append(f"Forecast {forecast}")
        if previous not in (None, ""):
            numbers.append(f"Previous {previous}")
        numeric_text = " | ".join(numbers)

        bias_text = {
            "BULLISH": "หนุนทอง",
            "POSITIVE": "หนุนทอง",
            "POTENTIALLY_POSITIVE": "อาจหนุนทอง",
            "POTENTIALLY_SUPPORTIVE": "อาจหนุนทอง",
            "BEARISH": "กดดันทอง",
            "NEGATIVE": "กดดันทอง",
            "POTENTIALLY_NEGATIVE": "อาจกดดันทอง",
        }.get(gold_bias, "")

        parts = [x for x in (numeric_text, why, bias_text) if x]
        if parts:
            return ". ".join(parts).rstrip(".")
        if any(k in headline.lower() for k in ("speaks", "speech", "testimony", "remarks")):
            return "ไม่มีตัวเลขคาดการณ์ล่วงหน้า ตลาดจะตอบสนองต่อโทนคำพูดและผลต่อมุมมองดอลลาร์"
        return "ต้องรอข้อมูลจริงก่อนประเมินผลต่อทองคำ"

    def _guidance(row: dict[str, Any]) -> str:
        phase = str(row.get("event_phase") or "").upper()
        levels = ((raw.get("market_state") or {}).get("levels") or {})
        support = _n(levels.get("support_current"))
        resistance = _n(levels.get("resistance_current"))
        if phase in {"PRE_T15", "PRE_T30", "PRE_T60", "PRE_T90", "PENDING"}:
            return (
                "หลีกเลี่ยงการเปิดสถานะระหว่างข่าว "
                + (
                    f"รอ M15 ปิดยืนยันเหนือ {_f(resistance)} หรือหลุด {_f(support)}"
                    if support is not None and resistance is not None
                    else "รอ M15 ปิดยืนยันก่อนเลือกฝั่ง"
                )
            )
        return (
            "ใช้ตัวเลขจริงเป็นตัวเร่ง แล้วดูการตอบสนองของราคาที่ระดับสำคัญ "
            + (
                f"({_f(support)}–{_f(resistance)})"
                if support is not None and resistance is not None
                else "ก่อนตัดสินใจ"
            )
        )

    lines = ["📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)"]
    for row in selected:
        headline = str(row.get("headline") or "USD event").strip()
        if len(headline) > 150:
            headline = headline[:147].rstrip() + "..."
        impact = str(row.get("impact_tier") or "MEDIUM").upper()
        phase = str(row.get("event_phase") or "").upper()
        status = phase or ("รอแถลงสด" if "speaks" in headline.lower() else "รอตัวเลขจริง")
        lines.append(f"• {headline} [{impact} | {status}]")
        lines.append(f"ผลกระทบ: {_impact_text(row)}")
        lines.append(f"แนวทาง: {_guidance(row)}")
    return "\n".join(lines)


def _human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Render one compact institutional-style customer commentary.

    Analysis authority stays in the existing deterministic market state and
    execution plan. This function changes only presentation, wording and
    structure.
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
    gamma_wall_up_next = _n(levels.get("gamma_wall_up_next"))
    gamma_wall_down_next = _n(levels.get("gamma_wall_down_next"))
    gex = _n(gamma.get("net_gex"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    dte = _n(parsed.get("dte"))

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

    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    primary = execution.get("primary_setup") or {}
    permission = str(execution.get("trade_permission") or "").upper()
    primary_state = str(primary.get("state") or "").upper()
    route = str(primary.get("route") or "").upper()
    pending_orders = [
        x for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict) and x.get("entry") is not None
    ]

    if route == "WAIT_RANGE" or primary_state == "WAIT":
        status_label = "รอยืนยันกรอบ (WAIT)"
    elif permission == "ENTER_CONDITION_SATISFIED":
        status_label = "พร้อมเข้า"
    elif primary_state in {"ARMED", "TRIGGERED_WAIT_CONFIRMATION"}:
        status_label = "รอยืนยันเงื่อนไข (WAIT)"
    else:
        status_label = "รอยืนยัน (WAIT)"

    # 1) Price structure and momentum.
    if support is not None and resistance is not None and current is not None:
        if support < current < resistance:
            location = (
                f"ตอนนี้ราคาทองยังอยู่ในกรอบ {_f(support)}–{_f(resistance)} "
                f"และทรงตัวที่ {_f(current)}."
            )
            middle = (
                f"ภาพระยะกลาง H4/H1 อยู่ที่ {h4}/{h1} ขณะที่ระยะสั้น M15/M5 อยู่ที่ {m15}/{m5} "
                "ทำให้การเปิดสถานะบริเวณกลางกรอบยังเสียเปรียบเชิงโครงสร้าง."
            )
            structure_action = (
                f"ควรรอให้ราคาเลือกทางที่ขอบกรอบ: ปิด M15 เหนือ {_f(resistance)} "
                f"หรือปิดต่ำกว่า {_f(support)} ก่อนตัดสินใจ"
            )
        elif current >= resistance:
            location = f"ราคาทองคำอยู่เหนือ {_f(resistance)} ที่ {_f(current)}."
            middle = f"ภาพ H4/H1 อยู่ที่ {h4}/{h1} ขณะที่ M15/M5 อยู่ที่ {m15}/{m5}."
            structure_action = f"ควรดู acceptance เหนือ {_f(resistance)} ก่อนเพิ่มน้ำหนักฝั่งซื้อ"
        else:
            location = f"ราคาทองคำอยู่ต่ำกว่า {_f(support)} ที่ {_f(current)}."
            middle = f"ภาพ H4/H1 อยู่ที่ {h4}/{h1} ขณะที่ M15/M5 อยู่ที่ {m15}/{m5}."
            structure_action = f"ควรดู acceptance ใต้ {_f(support)} ก่อนเพิ่มน้ำหนักฝั่งขาย"
    else:
        location = f"ราคาทองคำอยู่ที่ {_f(current)}."
        middle = f"ภาพ H4/H1 อยู่ที่ {h4}/{h1} และ M15/M5 อยู่ที่ {m15}/{m5}."
        structure_action = "รอให้ราคายืนยันผ่านระดับสำคัญก่อนตัดสินใจ"

    thesis_data = state.get("thesis") or {}
    thesis = str(thesis_data.get("primary_thesis") or "").strip().rstrip(".")
    thesis_action = str(thesis_data.get("preferred_action") or "").strip().rstrip(".")
    thesis_parts = [x for x in (thesis, thesis_action) if x]
    if thesis_parts:
        structure_text = f"{location} {middle} {'. '.join(thesis_parts)}. {structure_action}."
    else:
        structure_text = f"{location} {middle} {structure_action}."

    # Preserve a small amount of explicitly supplied analyst context when the
    # canonical market state is sparse; never let legacy prose override levels.
    if not levels and not gamma and not flow and not technical and not liquidity and not vol:
        legacy = [
            str(ai_result.get("market_overview") or ai_result.get("what") or "").strip(),
            str(ai_result.get("why") or "").strip(),
        ]
        legacy = [x for x in legacy if x]
        if legacy:
            structure_text = f"{structure_text} {' '.join(legacy[:2])}"

    # 2) Options and OI.
    oi_parts: list[str] = []
    if gex is not None:
        gamma_regime = (
            "ทำหน้าที่หน่วงราคาใกล้ระดับสำคัญ"
            if gex > 0
            else "เพิ่มความเสี่ยงการเร่งตัวเมื่อหลุดระดับสำคัญ"
            if gex < 0
            else "ยังไม่ให้แรงหน่วงหรือเร่งที่ชัดเจน"
        )
        gamma_text = f"Net Gamma {gex/1_000_000:+.2f}M ({gamma_regime})"
    else:
        gamma_text = ""

    if iv is not None or dte is not None:
        iv_dte = []
        if iv is not None:
            iv_dte.append(f"IV {_f(iv)}%")
        if dte is not None:
            iv_dte.append(f"DTE {_f(dte)} วัน")
        vol_text = " / ".join(iv_dte)
    else:
        vol_text = ""

    ref_levels: list[str] = []
    if gamma_flip is not None:
        ref_levels.append(f"Gamma Flip {_f(gamma_flip)}")
    wall_parts = []
    if put_wall is not None:
        wall_parts.append(f"Put {_f(put_wall)}")
    if call_wall is not None:
        wall_parts.append(f"Call {_f(call_wall)}")
    if wall_parts:
        ref_levels.append("Option Walls จริงอยู่ที่ " + " / ".join(wall_parts))
    if gamma_wall_up_next is not None:
        ref_levels.append(f"Next +Gamma { _f(gamma_wall_up_next) }")
    if gamma_wall_down_next is not None:
        ref_levels.append(f"Next -Gamma { _f(gamma_wall_down_next) }")

    oi_changes = []
    if put_change is not None:
        oi_changes.append(f"Put {put_change:+,.0f}")
    if call_change is not None:
        oi_changes.append(f"Call {call_change:+,.0f}")

    strike_effects: list[str] = []
    hypotheses = [
        x
        for x in (((raw.get("market_psychology") or {}).get("positioning_intent") or {}).get("hypotheses") or [])
        if isinstance(x, dict) and _n(x.get("strike")) is not None and _n(x.get("delta_oi")) not in (None, 0)
    ]
    if hypotheses:
        hypotheses.sort(key=lambda x: (-float(x.get("confidence_score") or 0), abs(float(x["strike"]) - float(current or x["strike"]))))
        for item in hypotheses[:2]:
            side = str(item.get("side") or "").upper()
            strike = _n(item.get("strike"))
            change = _n(item.get("delta_oi"))
            if side not in {"CALL", "PUT"} or strike is None or change is None:
                continue
            relation = "เหนือราคา" if current is not None and strike > current else "ใต้ราคา" if current is not None and strike < current else "ตรงราคา"
            if side == "CALL":
                role = "อยู่เหนือราคาและกำลังเป็นจุดที่ต้องพิสูจน์" if relation == "เหนือราคา" else "อยู่ใต้ราคาและไม่ควรเรียกเป็นแนวต้านตรง ๆ"
            else:
                role = "อยู่เหนือราคาและเป็นแนวทดสอบ" if relation == "เหนือราคา" else "อยู่ใต้ราคาและมีลักษณะเป็นฐานมากกว่า"
            strike_effects.append(f"{side} {'เพิ่ม' if change > 0 else 'ลด'} {abs(change):,.0f} ที่ {_f(strike)} ({relation}) {role}")
    else:
        if put_nodes:
            strike, change = put_nodes[0]
            relation = "เหนือราคา" if current is not None and strike > current else "ใต้ราคา"
            role = "เป็นแนวทดสอบเหนือราคา" if relation == "เหนือราคา" else "มีลักษณะเป็นฐานมากกว่า"
            strike_effects.append(f"Put {_f(strike)} ({change:+,.0f}, {relation}) {role}")
        if call_nodes:
            strike, change = call_nodes[0]
            relation = "เหนือราคา" if current is not None and strike > current else "ใต้ราคา"
            role = "เป็นแนวทดสอบด้านบน" if relation == "เหนือราคา" else "ไม่ควรเรียกเป็นแนวต้านตรง ๆ"
            strike_effects.append(f"Call {_f(strike)} ({change:+,.0f}, {relation}) {role}")

    option_open = " / ".join(x for x in (gamma_text, vol_text) if x)
    option_refs = " / ".join(ref_levels)
    if gex is not None and gex > 0:
        regime_open = "ตลาดอนุพันธ์อยู่ในภาวะหน่วงตัว"
    elif gex is not None and gex < 0:
        regime_open = "ตลาดอนุพันธ์อยู่ในภาวะที่การเคลื่อนไหวมีโอกาสเร่งตัว"
    else:
        regime_open = "ตลาดอนุพันธ์ยังไม่มี regime Gamma ที่ชัดเจน"
    oi_sentence = (
        regime_open
        + (f" จาก {option_open}" if option_open else "")
        + (f" โดยมี {option_refs}" if option_refs else "")
        + "."
    )
    if oi_changes:
        oi_sentence += f" รอบนี้ OI เปลี่ยนเป็น {' / '.join(oi_changes)}."
    if strike_effects:
        oi_sentence += " แนวที่ต้องติดตามคือ " + " และ ".join(strike_effects) + "."
    roll = (((raw.get("expiry_intelligence") or {}).get("comparison") or {}).get("front_to_next") or {})
    if roll.get("roll_candidate"):
        estimated = _n(roll.get("estimated_roll_oi"))
        roll_text = (
            f"Expiry {roll.get('front_code') or 'front'} → {roll.get('next_code') or 'next'} possible roll"
            + (f" ราว {estimated:,.0f} OI" if estimated is not None else "")
        )
        oi_sentence += f" {roll_text}; ไม่ใช้เป็น direction เดี่ยว."
    oi_sentence += (
        " ความหมายของการเพิ่ม/ลด OI ต้องอ่านร่วมกับ strike location และ price reaction. "
        "OI บอกการเปลี่ยนแปลงสถานะรวม แต่ยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย "
        "และเราไม่เห็น inventory ของ dealer จริง. "
        "ในมุม dealer การ hedge เป็นเพียง hypothesis ไม่ใช่หลักฐานว่าใครถือสถานะอะไร "
        "จึงใช้ร่วมกับ price reaction เท่านั้น."
    )

    # 3) Strategy.
    strategy_parts = [structure_action]
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    liquidity_gate = str(liquidity.get("gate") or "").upper()
    if liquidity_gate in {"WAITING", "SWEEP_PENDING"}:
        wait_text = {
            "BUY_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งขาย",
        }.get(preferred_event, "กำลังรอ price reaction ที่ระดับสำคัญ")
        strategy_parts.append(wait_text)
    elif liquidity_gate == "SWEEP_DETECTED":
        detected_text = {
            "BUY_SIDE_SWEEP": "เกิดการกวาดสภาพคล่องฝั่งซื้อแล้ว",
            "SELL_SIDE_SWEEP": "เกิดการกวาดสภาพคล่องฝั่งขายแล้ว",
        }.get(preferred_event)
        if detected_text:
            strategy_parts.append(detected_text + " ให้ดูการตอบสนองของราคาต่อระดับสำคัญ")
    squeeze = (raw.get("market_psychology") or {}).get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").strip().upper()
    if squeeze_status:
        squeeze_label = {
            "NOT_CONFIRMED": "Squeeze ยังไม่ยืนยัน",
            "CONFIRMED": "Squeeze ยืนยันแล้ว",
        }.get(squeeze_status, f"Squeeze {squeeze_status.replace('_', ' ').lower()}")
        strategy_parts.append(squeeze_label)

    if liquidity and not any("สภาพคล่อง" in part for part in strategy_parts):
        strategy_parts.append("สภาพคล่องยังไม่ให้ trigger เพิ่มเติม")

    risk_warning = ""
    for order in pending_orders[:1]:
        rr_values = [x for x in (order.get("rr") or []) if x is not None]
        if rr_values and _n(rr_values[0]) is not None and float(rr_values[0]) < 1.0:
            risk_warning = f" R:R1 อยู่ที่ {_f(rr_values[0])} จึงควรระมัดระวังขนาด Lot หากตั้งคำสั่งล่วงหน้า."
            break
        warning = str(order.get("risk_warning") or "").strip()
        if warning:
            risk_warning = f" {warning}."
            break
    if risk_warning:
        strategy_parts.append(risk_warning.strip())

    strategy_text = "กลยุทธ์: " + " ".join(x.strip() for x in strategy_parts if x.strip())

    news_text = _news_tail(parsed)

    sections = [
        ("โครงสร้างราคาและโมเมนตัม", structure_text),
        ("มุมมองออปชันและสถานะคงค้าง (OI)", oi_sentence),
        ("", strategy_text.rstrip()),
        ("", news_text),
    ]
    rendered = []
    for title, body in sections:
        if not body:
            continue
        rendered.append(f"{title}\n{body}".strip() if title else body.strip())
    return "\n\n".join(rendered)

def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
