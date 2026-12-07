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
        if current is not None:
            if side == "CALL" and strike <= current:
                continue
            if side == "PUT" and strike >= current:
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
        target = _f(call_nodes[0][0]) if call_nodes else _f(call_wall)
        return (
            f"ด้าน OI รอบนี้ Call เพิ่ม +{call_change:,.0f} และจุดที่น่าจับตาอยู่เหนือราคาแถว {target}. "
            "ความหมายของการเพิ่ม/ลด OI ยังต้องอ่านร่วมกับ strike และ price reaction; OI ยังไม่บอกว่าใครเป็นคนซื้อหรือขาย. "
            "เราไม่ได้เห็น inventory ของ dealer จริง จึงมองในมุม dealer เป็นเพียง hypothesis"
        )

    if put_change is not None and put_change > 0:
        target = _f(put_nodes[0][0]) if put_nodes else _f(put_wall)
        return (
            f"ด้าน OI รอบนี้ Put เพิ่ม +{put_change:,.0f} และจุดที่น่าจับตาอยู่ใต้ราคาแถว {target}. "
            "ความหมายของการเพิ่ม/ลด OI ยังต้องอ่านร่วมกับ strike และ price reaction; OI ยังไม่บอกว่าใครเป็นคนซื้อหรือขาย. "
            "เราไม่ได้เห็น inventory ของ dealer จริง จึงมองในมุม dealer เป็นเพียง hypothesis"
        )

    if call_change is not None and put_change is not None:
        return (
            f"รอบนี้ Call {call_change:+,.0f} / Put {put_change:+,.0f}. "
            "การเคลื่อนไหวของสองฝั่งยังไม่ชัดพอจะเลือก direction จาก OI จึงให้น้ำหนักกับ price reaction ก่อน"
        )
    return "OI เปลี่ยนฝั่งเดียว แต่หลักฐานยังไม่พอให้สรุปว่าเป็น directional positioning"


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

    # 1) Start with the answer the reader actually needs.
    if support is not None and resistance is not None and current is not None:
        inside = support < current < resistance
        if inside:
            opening = (
                f"ตอนนี้ทองอยู่แถว {_f(current)} และยังอยู่ในกรอบ {_f(support)}–{_f(resistance)}. "
                f"H4 {h4} / H1 {h1} แต่ M15 {m15} / M5 {m5}. "
                "ตอนนี้ยังไม่ควรไล่ราคาในกลางกรอบ ให้จับตา 2 จุด: ด้านบน "
                f"{_f(resistance)} และด้านล่าง {_f(support)}."
            )
        elif current >= resistance:
            opening = (
                f"ตอนนี้ทองอยู่เหนือ {_f(resistance)} ที่ราคา {_f(current)}. "
                f"H4 {h4} / H1 {h1} และ M15 {m15} / M5 {m5}. "
                "จุดสำคัญคือดูว่าราคาจะยืนเหนือระดับนี้ได้จริงหรือกลับลงเข้ากรอบ."
            )
        else:
            opening = (
                f"ตอนนี้ทองอยู่ต่ำกว่า {_f(support)} ที่ราคา {_f(current)}. "
                f"H4 {h4} / H1 {h1} และ M15 {m15} / M5 {m5}. "
                "จุดสำคัญคือดูว่าราคาจะยืนต่ำกว่าระดับนี้ได้จริงหรือเด้งกลับเข้ากรอบ."
            )
    else:
        opening = f"ตอนนี้ทองอยู่แถว {_f(current)}. H4 {h4} / H1 {h1} และ M15 {m15} / M5 {m5}."

    # 2) Explain OI in plain language and tell the reader what to watch.
    if put_change is not None or call_change is not None:
        put_text = f"Put {put_change:+,.0f}" if put_change is not None else "Put —"
        call_text = f"Call {call_change:+,.0f}" if call_change is not None else "Call —"
        oi_text = (
            f"รอบนี้ OI เปลี่ยนเป็น {put_text} / {call_text}. "
            "แปลว่ามีการเพิ่มหรือลดสถานะในออปชัน แต่ OI อย่างเดียวบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย. "
        )
        if put_change is not None and put_change > 0 and put_wall is not None:
            oi_text += f"ฝั่ง Put กำลังจับตาแถว {_f(put_wall)}"
        if call_change is not None and call_change > 0 and call_wall is not None:
            if oi_text[-1] != " ":
                oi_text += " และ "
            else:
                oi_text += ""
            oi_text += f"ฝั่ง Call กำลังจับตาแถว {_f(call_wall)}"
        oi_text += ". ตอนราคามาถึงจุดเหล่านี้ ให้ดูว่ารับอยู่หรือถูกดันกลับก่อนเลือกฝั่ง."
    else:
        oi_text = "รอบนี้ยังไม่มี OI ที่เปลี่ยนชัดพอจะใช้เป็นตัวช่วยเลือกฝั่ง."

    # 3) Explain Gamma/IV without jargon.
    option_bits = []
    if gex is not None:
        if gex > 0:
            option_bits.append(f"Gamma +{gex/1_000_000:.2f}M หมายถึงตลาดมีแรงช่วยชะลอราคาเมื่อเข้าใกล้ระดับสำคัญ")
        elif gex < 0:
            option_bits.append(f"Gamma {gex/1_000_000:.2f}M เป็นลบ หมายถึงถ้าหลุดระดับสำคัญ ราคาอาจวิ่งแรงขึ้น")
    if gamma_flip is not None:
        relation = "เหนือ" if current is not None and current >= gamma_flip else "ใต้"
        option_bits.append(f"จุดเปลี่ยนของ Gamma อยู่ที่ {_f(gamma_flip)} และราคายังอยู่{relation}จุดนี้")
    if iv is not None:
        if iv_change is not None and abs(iv_change) >= 0.15:
            option_bits.append(f"IV {iv:.2f}% เปลี่ยน {iv_change:+.2f} จุด แปลว่าความคาดหวังเรื่องความแรงของราคาเริ่มเปลี่ยน")
        else:
            option_bits.append(f"IV {iv:.2f}% ยังนิ่ง จึงยังไม่ใช่ตัวเร่งหลัก")
    if next_up is not None or next_down is not None:
        levels_text = []
        if next_up is not None:
            levels_text.append(f"ด้านบน {_f(next_up)}")
        if next_down is not None:
            levels_text.append(f"ด้านล่าง {_f(next_down)}")
        option_bits.append("ระดับถัดไปคือ " + " / ".join(levels_text))
    squeeze = raw.get("market_psychology", {}).get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").upper()
    if squeeze_status in {"TRIGGERED", "DEVELOPING"}:
        option_bits.append("มีแรงบีบราคา แต่ยังไม่ควรไล่ตามถ้ายังไม่มีการยืนยันจากราคา")
    elif squeeze_status:
        option_bits.append("ตอนนี้ยังไม่มีหลักฐานว่าแรงบีบราคาจะเร่งตลาดจริง")
    option_text = " ".join(option_bits) if option_bits else "ตอนนี้ราคายังเป็นหลักฐานที่สำคัญที่สุด."

    # 4) The live bot cannot watch every second, so the trade plan must be an order,
    # not a request to wait for another message.
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending_orders = [
        order for order in (execution.get("pending_orders") or [])
        if isinstance(order, dict)
    ]
    if pending_orders:
        order_lines = ["แผนเทรดตอนนี้สามารถวางคำสั่งรอได้เลย:"]
        for order in pending_orders[:2]:
            order_type = str(order.get("order_type") or "").upper()
            entry = _n(order.get("entry"))
            stop = _n(order.get("stop"))
            targets = [_n(x) for x in (order.get("targets") or [])[:4] if _n(x) is not None]
            if entry is None or stop is None:
                continue
            line = f"{order_type} {_f(entry)} | SL {_f(stop)}"
            if targets:
                line += " | " + " | ".join(f"TP{i} {_f(tp)}" for i, tp in enumerate(targets, 1))
            order_lines.append(line)
        order_lines.append("เมื่อคำสั่งใดคำสั่งหนึ่งทำงาน ให้ยกเลิกคำสั่งอีกฝั่งที่ไม่ต้องการ. ถ้าเงื่อนไขยกเลิกเกิดขึ้น ให้ยกเลิกทั้งแผน.")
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
    return "\n\n".join(x for x in (opening, oi_text, option_text, execution_text, footer) if x)

def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
