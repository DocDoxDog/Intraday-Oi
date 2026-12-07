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


def _human_article(parsed: dict[str, Any], narrative: dict[str, Any], ai_result: dict[str, Any]) -> str:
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
    # Keep true option walls separate from the nearest executable boundaries.
    # Generic GEX nodes must never be mislabeled as Put/Call Walls.
    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    support = _n(levels.get("support_current"))
    if support is None:
        support = put_wall
    resistance = _n(levels.get("resistance_current"))
    if resistance is None:
        resistance = call_wall
    next_up = _n(levels.get("gamma_wall_up_next"))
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
