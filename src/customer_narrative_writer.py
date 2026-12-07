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
    thesis = state.get("thesis") or {}
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    liquidity = state.get("liquidity") or {}
    decision = state.get("decision") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}

    current = _n(parsed.get("cfd_price"))
    if current is None:
        current = _n(parsed.get("future_price"))

    h4 = _trend(state, "h4")
    h1 = _trend(state, "h1")
    m15 = _trend(state, "m15")
    m5 = _trend(state, "m5")
    m15_bos = _bos(state, "m15")
    m5_bos = _bos(state, "m5")

    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    gex = _n(gamma.get("net_gex"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    iv_change = _n(vol.get("iv_change_1h"))

    put_change = _n(flow.get("oi_change_put"))
    call_change = _n(flow.get("oi_change_call"))
    if put_change is None:
        put_change = _n(flow.get("delta_oi_put"))
    if call_change is None:
        call_change = _n(flow.get("delta_oi_call"))

    # Paragraph 1: thesis + location. Avoid leading with regime labels.
    primary = str(
        thesis.get("primary")
        or thesis.get("primary_thesis")
        or thesis.get("market_read")
        or narrative.get("market_read")
        or ai_result.get("market_overview")
        or "ตลาดยังไม่มีหลักฐานพอให้เลือกทางเดียว"
    ).strip().rstrip(".")

    location = ""
    if current is not None and support is not None and resistance is not None:
        if abs(current - support) <= abs(current - resistance):
            location = f"ตอนนี้ราคากำลังทำงานแถวรับ {_f(support)}"
        else:
            location = f"ตอนนี้ราคากำลังทำงานแถวต้าน {_f(resistance)}"
    elif current is not None:
        location = f"ตอนนี้ราคาอยู่แถว {_f(current)}"

    if h4 and h1 and h4 != h1:
        structure = f"H4 {_direction_label(h4)} แต่ H1 {_direction_label(h1)} ยังค้านกัน"
    else:
        structure = f"H4 {_direction_label(h4) if h4 else 'ยังไม่ชัด'} / H1 {_direction_label(h1) if h1 else 'ยังไม่ชัด'}"

    structure += f"; M15 {_direction_label(m15)} / M5 {_direction_label(m5)}"

    opening_prefix = "ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ "
    opening = f"{opening_prefix}{primary}."
    if location:
        opening += f" {location} และ {structure}"

    journey = ((raw.get("market_psychology") or {}).get("price_journey") or {}).get("timeframes", {}).get("m15") or {}
    origin_close = _n(journey.get("origin_close"))
    if origin_close is not None and current is not None:
        opening += f" ราคาทองเดินจาก {_f(origin_close)} มาบริเวณ {_f(current)}"
    if support is not None and resistance is not None:
        opening += f" โดยกรอบตัดสินตอนนี้ {_f(support)}–{_f(resistance)}"

    if put_wall is not None and call_wall is not None:
        opening += f" ส่วน Option Walls จริงอยู่ที่ Put {_f(put_wall)} / Call {_f(call_wall)}"
    preferred_action = str(thesis.get("preferred_action") or "").strip()
    if preferred_action:
        opening += f" ดังนั้นตอนนี้ {preferred_action}"

    # Paragraph 2: OI psychology, with strike placement.
    oi_text = _oi_psychology(
        parsed,
        current=current,
        call_change=call_change,
        put_change=put_change,
        call_wall=call_wall,
        put_wall=put_wall,
    )

    # Paragraph 3: gamma + IV + price confirmation.
    option_parts = []
    if gex is not None:
        if gex > 0:
            option_parts.append(f"Gamma ยังบวก {gex/1_000_000:+.2f}M จึงมีแรงช่วยชะลอการเร่งของราคาเมื่อเข้าใกล้โซนสำคัญ")
        elif gex < 0:
            option_parts.append(f"Gamma ติดลบ {gex/1_000_000:+.2f}M จึงต้องระวังว่าถ้าหลุดระดับสำคัญแล้ว move จะขยายเร็ว")
    if gamma_flip is not None and current is not None:
        option_parts.append(
            f"Gamma Flip อยู่ที่ {_f(gamma_flip)} และราคายังอยู่ "
            f"{'เหนือ' if current >= gamma_flip else 'ใต้'} ระดับนี้"
        )
    next_up = _n(levels.get("gamma_wall_up_next"))
    next_down = _n(levels.get("gamma_wall_down_next"))
    if next_up is not None or next_down is not None:
        nodes = []
        if next_up is not None:
            nodes.append(f"node ถัดขึ้นไป {_f(next_up)}")
        if next_down is not None:
            nodes.append(f"node ถัดลงมา {_f(next_down)}")
        option_parts.append(" / ".join(nodes))
    if iv is not None:
        if iv_change is not None and abs(iv_change) >= 0.15:
            option_parts.append(f"IV {iv:.2f}% เปลี่ยน {iv_change:+.2f} จุดในรอบล่าสุด")
        else:
            option_parts.append(f"IV {iv:.2f}% ยังนิ่ง จึงยังไม่ใช่ตัวเร่งหลัก")
    if m15_bos == "none" and m5_bos == "none":
        option_parts.append("M15 และ M5 ยังไม่มี BOS ใหม่ จึงยังไม่มี price confirmation ให้ตามทันที")

    squeeze = (raw.get("market_psychology") or {}).get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").replace("_", " ")
    if squeeze_status:
        option_parts.append(f"Squeeze {squeeze_status}; ยังไม่ใช่เหตุผลให้ไล่ราคาเอง")
    skew = _n(vol.get("skew"))
    if skew is not None:
        option_parts.append(f"Skew {skew:.2f}")
    dex = _n((state.get("dex") or {}).get("net_dex"))
    if dex is not None:
        option_parts.append(f"DEX {dex/1_000_000:+.2f}M")
    option_text = " ".join(option_parts) if option_parts else "ตอนนี้ price reaction ยังสำคัญกว่า indicator ตัวอื่น"

    # Paragraph 4: execution. Do not call a side before the route actually says it.
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    primary_setup = execution.get("primary_setup") or {}
    side = str(primary_setup.get("side") or "").upper()
    trigger = _n(primary_setup.get("trigger") or primary_setup.get("entry_reference"))
    stop = _n(primary_setup.get("stop"))
    targets = [_n(x) for x in (primary_setup.get("targets") or []) if _n(x) is not None]
    permission = str(execution.get("trade_permission") or "").upper()
    route_state = str(primary_setup.get("state") or "").upper()

    if side in {"LONG", "SHORT"} and trigger is not None:
        action = "BUY" if side == "LONG" else "SELL"
        event = str(primary_setup.get("event_required") or liquidity.get("preferred_event") or "").upper()
        event_text = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(event)
        if event_text is None and str(liquidity.get("gate") or "").upper() in {"WAITING", "SWEEP_PENDING"}:
            if event == "SELL_SIDE_SWEEP":
                event_text = "กวาดสภาพคล่องฝั่งขาย"
            elif event == "BUY_SIDE_SWEEP":
                event_text = "กวาดสภาพคล่องฝั่งซื้อ"
        if permission == "ENTER_CONDITION_SATISFIED" and stop is not None and targets:
            execution_text = (
                f"จังหวะนี้เป็นแผน {action} ที่ {_f(trigger)}; execution ผ่านแล้ว "
                f"คุมความเสี่ยงที่ {_f(stop)} และเป้าหมายแรก {_f(targets[0])}"
            )
        else:
            wait_bits = [f"รอราคามาที่ {_f(trigger)}"]
            if event_text:
                wait_bits.append(f"รอ{event_text}")
            if side == "SHORT":
                wait_bits.append("จากนั้น M5 ต้องทำโครงสร้างลง/ยืนยัน rejection")
            else:
                wait_bits.append("จากนั้น M5 ต้องทำโครงสร้างขึ้น/ยืนยัน acceptance")
            execution_text = " → ".join(wait_bits) + " ไม่เกิดครบก็ยังไม่เปิดสถานะ"
            if route_state in {"WAIT_LIQUIDITY_SWEEP", "PENDING_LIQUIDITY_SWEEP"} or str(liquidity.get("gate") or "").upper() in {"WAITING", "SWEEP_PENDING"}:
                if event_text:
                    execution_text = f"ตอนนี้สภาพคล่องกำลังรอ{event_text}: " + execution_text
                else:
                    execution_text = "ตอนนี้สภาพคล่องยังไม่ให้ event เข้า: " + execution_text
    else:
        boundary = (
            f"ถ้าขึ้นเหนือ {_f(resistance)} แล้วรับอยู่ด้านบน ค่อยพิจารณาฝั่งขึ้น; "
            f"ถ้าหลุด {_f(support)} แล้วรับต่ำกว่า ค่อยพิจารณาฝั่งลง"
            if resistance is not None and support is not None
            else "ตอนนี้ยังไม่มีจุดที่ควรไล่ราคา"
        )
        execution_text = f"ตรงกลางกรอบยังไม่ใช่จุดเข้า. {boundary}"
        if str(liquidity.get("gate") or "").upper() in {"WAITING", "SWEEP_PENDING"}:
            preferred = str(liquidity.get("preferred_event") or "").upper()
            wait_event = {
                "BUY_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งซื้อ",
                "SELL_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งขาย",
            }.get(preferred)
            if wait_event:
                execution_text += f" ตอนนี้กำลังรอ{wait_event}"
            else:
                execution_text += " สภาพคล่องยังรอ event ก่อนเลือกฝั่ง"

    if str(liquidity.get("gate") or "").upper() in {"WAITING", "SWEEP_PENDING"}:
        preferred = str(liquidity.get("preferred_event") or "").upper()
        wait_event = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(preferred)
        if wait_event and f"กำลังรอ{wait_event}" not in execution_text:
            execution_text += f" ตอนนี้กำลังรอ{wait_event}"
        elif not wait_event and "สภาพคล่อง" not in execution_text:
            execution_text += " สภาพคล่องยังรอ event ก่อนเลือกฝั่ง"

    # Human close: one sentence, no generic "execution gate" lecture.
    close = "สิ่งที่จะทำให้ผมเปลี่ยนมุมมองคือ price acceptance/rejection ที่ระดับสำคัญ; ตอนนี้ผมจะไม่ไล่ราคากลางกรอบ"
    if route_state == "CONFIRMED" and permission == "ENTER_CONDITION_SATISFIED":
        close = "จังหวะนี้เงื่อนไขครบแล้ว จึงค่อยใช้แผนตามระดับที่กำหนด"

    context = []
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))
    if futures is not None:
        context.append(f"FUT {_f(futures)}")
    if basis is not None:
        context.append(f"Basis {basis:+.2f}")
    if dte is not None:
        context.append(f"DTE {_f(dte,2)}")

    liquidity_footer = ""
    if str(liquidity.get("gate") or "").upper() in {"WAITING", "SWEEP_PENDING"}:
        preferred = str(liquidity.get("preferred_event") or "").upper()
        wait_event = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(preferred)
        if wait_event:
            liquidity_footer = f"ตอนนี้กำลังรอ{wait_event}"
        else:
            liquidity_footer = "สภาพคล่องยังรอ event ก่อนเลือกฝั่ง"

    footer = "บริบท: " + " • ".join(context) if context else ""
    return "\n\n".join(
        block for block in (
            opening,
            oi_text,
            option_text,
            execution_text + " " + close,
            liquidity_footer,
            footer,
        ) if block
    )


def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
