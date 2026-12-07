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
    """Write one connected analyst note, not a concatenation of indicator modules."""
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    psych = state.get("psychology") or state.get("market_psychology") or {}
    if not psych:
        psych = raw.get("market_psychology") or {}

    thesis = state.get("thesis") or {}
    price_state = state.get("price") or {}
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}
    vol = state.get("volatility") or {}
    flow = state.get("flow") or {}
    # Live technical data is stored in parsed["technical_context"]["timeframes"].
    # Older state snapshots may contain a compact mirrored copy.
    technical_source = parsed.get("technical_context") or {}
    technical = state.get("technical") or (technical_source.get("timeframes") or {})
    liquidity = state.get("liquidity") or {}
    decision = state.get("decision") or {}

    current = _n(parsed.get("cfd_price")) or _n(price_state.get("cfd"))
    futures = _n(parsed.get("future_price")) or _n(price_state.get("futures"))
    basis = _n(parsed.get("basis_diff")) or _n(price_state.get("basis"))
    iv = _n(parsed.get("vol")) or _n(vol.get("iv"))
    iv_change = _n(vol.get("iv_change_1h"))
    skew = _n(vol.get("skew"))
    dte = _n(parsed.get("dte")) or _n(price_state.get("dte"))
    gex = _n(gamma.get("net_gex"))
    dex = _n((state.get("dex") or {}).get("net_dex"))
    gamma_flip = _n(gamma.get("gamma_flip")) or _n(gamma.get("gamma_pivot"))
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    next_up = _n(levels.get("gamma_wall_up_next"))
    next_down = _n(levels.get("gamma_wall_down_next"))

    technical_m5 = technical.get("m5") or {}
    technical_m15 = technical.get("m15") or {}
    technical_h4 = technical.get("h4") or {}
    technical_h1 = technical.get("h1") or {}
    h4 = str(technical_h4.get("trend") or "").lower()
    h1 = str(technical_h1.get("trend") or "").lower()
    m15_trend = str(technical_m15.get("trend") or "").lower()
    m5_trend = str(technical_m5.get("trend") or "").lower()
    m15_bos = str(technical_m15.get("bos") or "").lower()
    m5_bos = str(technical_m5.get("bos") or "").lower()
    m15_sweep = str(technical_m15.get("sweep") or "").lower()
    m5_sweep = str(technical_m5.get("sweep") or "").lower()
    m15_rsi = _n(technical_m15.get("rsi14"))
    m5_rsi = _n(technical_m5.get("rsi14"))

    journey = psych.get("price_journey") or {}
    m15_journey = (journey.get("timeframes") or {}).get("m15") or {}
    origin = _n(m15_journey.get("origin_close"))
    move = _n(m15_journey.get("move_from_origin"))

    wall_events = psych.get("wall_events") or []
    last_wall = wall_events[-1] if wall_events else {}
    reaction = str(last_wall.get("reaction") or "").upper()
    reaction_level = _n(last_wall.get("level"))

    flow_put = _n(flow.get("delta_oi_put"))
    flow_call = _n(flow.get("delta_oi_call"))
    flow_put = flow_put if flow_put is not None else _n(flow.get("oi_change_put"))
    flow_call = flow_call if flow_call is not None else _n(flow.get("oi_change_call"))

    positioning = psych.get("positioning_events") or []
    builds = sorted(
        [
            x for x in positioning
            if isinstance(x, dict) and (_n(x.get("delta_oi")) or 0) != 0
        ],
        key=lambda x: abs(_n(x.get("delta_oi")) or 0),
        reverse=True,
    )[:2]

    squeeze = psych.get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "").upper()
    squeeze_score = _n(squeeze.get("score"))

    market_game = (psych.get("positioning_intent") or {}).get("market_game") or {}
    dealer_mechanism = str(market_game.get("dealer_mechanism") or "").strip()

    paragraphs: list[str] = []

    # Lead from observed tape, not a generic "transition" sentence.
    structure_lead = None
    atr_m15 = _n(technical_m15.get("atr14"))
    if current is not None and atr_m15 and atr_m15 > 0:
        if resistance is not None and abs(current - resistance) <= atr_m15 * 0.35:
            structure_lead = f"ราคากำลังชนโซนต้าน {_f(resistance)} และสิ่งที่ต้องดูคือ M15 จะยอมรับเหนือโซนหรือถูกขายกลับ"
        elif support is not None and abs(current - support) <= atr_m15 * 0.35:
            structure_lead = f"ราคากำลังทดสอบโซนรับ {_f(support)} และจุดชี้ขาดคือ M15 จะรับอยู่หรือหลุดแล้วรีเทสต์ไม่ผ่าน"
    if reaction in {"REJECT_UP", "ACCEPT_UP", "REJECT_DOWN", "ACCEPT_DOWN"} and reaction_level is not None:
        lead_map = {
            "REJECT_UP": f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ ราคาขึ้นไปทดสอบ {_f(reaction_level)} แล้วถูกกดกลับ",
            "ACCEPT_UP": f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ ราคาเพิ่งผ่าน {_f(reaction_level)} และกำลังพิสูจน์ว่าจะยืนเหนือระดับนี้ได้จริงหรือไม่",
            "REJECT_DOWN": f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ ราคาไหลลงทดสอบ {_f(reaction_level)} แล้วมีแรงรับกลับ",
            "ACCEPT_DOWN": f"ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ ราคาเริ่มยอมรับต่ำกว่า {_f(reaction_level)}",
        }
        paragraphs.append(lead_map[reaction])
    elif thesis.get("primary_thesis"):
        primary = str(thesis.get("primary_thesis")).strip()
        # Remove the mechanical "market is in transition/range" framing when a
        # more concrete sentence can be built from the tape.
        if primary:
            lower_primary = primary.lower()
            generic_transition = any(
                phrase in lower_primary
                for phrase in (
                    "ตลาดอยู่ในช่วงเปลี่ยนผ่าน",
                    "โครงสร้างหลักและพฤติกรรมระยะสั้นยังไม่ให้คำตอบเดียวกัน",
                    "ตลาดยังอยู่ในช่วง transition",
                )
            )
            if structure_lead:
                paragraphs.append("ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ " + structure_lead)
            elif generic_transition:
                if h4 == h1 and h4 in {"bullish", "bearish"}:
                    lead = (
                        "โครงสร้างใหญ่ยังเป็นขาขึ้น และ M15/M5 กำลังใช้ระดับสำคัญเป็นตัวตัดสินว่าจะไปต่อหรือย่อ"
                        if h4 == "bullish"
                        else "โครงสร้างใหญ่ยังเป็นขาลง และ M15/M5 กำลังใช้ระดับสำคัญเป็นตัวตัดสินว่าจะลงต่อหรือเด้งกลับ"
                    )
                elif m15_trend == m5_trend and m15_trend in {"bullish", "bearish"}:
                    lead = (
                        "H4/H1 ยังไม่ตรงกัน แต่ M15 กับ M5 เดินไปทางเดียวกัน จึงให้น้ำหนักกับโครงสร้างระยะสั้นมากกว่าคำว่า transition"
                    )
                else:
                    lead = (
                        f"H4={h4 or 'unknown'} / H1={h1 or 'unknown'} และ M15={m15_trend or 'unknown'} / M5={m5_trend or 'unknown'} "
                        "ยังไม่ลงรอยกัน จึงต้องรอระดับสำคัญเป็นตัวตัดสิน"
                    )
                paragraphs.append("ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ " + lead)
            else:
                paragraphs.append("ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ " + primary)
    else:
        canonical_read = str((narrative or {}).get("market_read") or "").strip()
        overview = str(ai_result.get("market_overview") or ai_result.get("what") or "").strip()
        paragraphs.append(canonical_read or overview or "ตอนนี้ตลาดยังไม่มีหลักฐานมากพอให้ผมเลือกฝั่งเดียว")

    tape: list[str] = []
    if origin is not None and current is not None and move is not None:
        if move > 0:
            tape.append(f"ราคาทองเดินจาก {_f(origin)} มาที่ {_f(current)} เป็นการขึ้นประมาณ {_f(abs(move))} จุดบน M15")
        elif move < 0:
            tape.append(f"ราคาทองเดินจาก {_f(origin)} มาที่ {_f(current)} เป็นการลงประมาณ {_f(abs(move))} จุดบน M15")
        else:
            tape.append(f"ราคาทองแทบไม่เปลี่ยนจาก {_f(origin)} มาที่ {_f(current)} บน M15")

    m5_bos = str(technical_m5.get("bos") or "").strip().lower()
    m15_bos = str(technical_m15.get("bos") or "").strip().lower()
    m5_bos_label = {"bullish_bos": "BOS ขึ้น", "bearish_bos": "BOS ลง", "none": "ยังไม่มี BOS"}.get(m5_bos, "ยังไม่มี BOS")
    m15_bos_label = {"bullish_bos": "BOS ขึ้น", "bearish_bos": "BOS ลง", "none": "ยังไม่มี BOS"}.get(m15_bos, "ยังไม่มี BOS")
    if support is not None and resistance is not None:
        tape.append(f"ตอนนี้ราคาทองยังอยู่ในกรอบ {_f(support)}–{_f(resistance)}")
        if next_up is not None and abs(next_up - resistance) > 1e-9:
            tape.append(f"ถ้าผ่านต้านนี้ได้ node ถัดไปอยู่ที่ {_f(next_up)}")
        if next_down is not None and abs(next_down - support) > 1e-9:
            tape.append(f"ถ้าหลุดรับนี้ได้ node ถัดไปอยู่ที่ {_f(next_down)}")
    if reaction_level is not None and reaction:
        reaction_text = _reaction_text(reaction)
        tape.append(f"ปฏิกิริยาที่ระดับล่าสุดคือ{reaction_text}")
    if technical_m15 or technical_m5:
        structure_bits = [
            f"M15 {m15_trend or 'unknown'} / {m15_bos_label}",
            f"M5 {m5_trend or 'unknown'} / {m5_bos_label}",
        ]
        if m15_sweep not in {"", "none"} or m5_sweep not in {"", "none"}:
            sweeps = []
            if m15_sweep not in {"", "none"}:
                sweeps.append(f"M15 sweep={m15_sweep.replace('_', ' ')}")
            if m5_sweep not in {"", "none"}:
                sweeps.append(f"M5 sweep={m5_sweep.replace('_', ' ')}")
            structure_bits.extend(sweeps)
        tape.append(" / ".join(structure_bits))
        momentum_bits = []
        if m15_rsi is not None:
            momentum_bits.append(f"M15 RSI {m15_rsi:.1f}")
        if m5_rsi is not None:
            momentum_bits.append(f"M5 RSI {m5_rsi:.1f}")
        if momentum_bits:
            tape.append(" | ".join(momentum_bits))

    if tape:
        tape_text = " และ ".join(tape)
        if not thesis and not psych:
            legacy_bits = [str(ai_result.get("why") or "").strip()]
            legacy_bits = [x for x in legacy_bits if x]
            if legacy_bits:
                tape_text += " " + " ".join(legacy_bits)
        paragraphs.append("ภาพจากราคายืนยันเรื่องนี้มากกว่า indicator ตัวไหนตัวหนึ่ง: " + tape_text + ".")

    # Options are supporting evidence, folded into the same argument.
    options: list[str] = []
    if gex is not None:
        if gex > 0:
            options.append(f"Gamma ยังเป็นบวกที่ {_f(gex / 1_000_000)}M จึงมีแนวโน้มช่วยลดความเร็วของราคาเมื่อเข้าใกล้ระดับสำคัญ")
        elif gex < 0:
            options.append(f"Gamma เป็นลบที่ {_f(gex / 1_000_000)}M ดังนั้นถ้าหลุดระดับสำคัญแล้วมีแรงตาม move มีโอกาสถูกขยาย")

    if iv is not None and iv_change is not None:
        if iv_change > 0.15:
            options.append(f"IV {iv:.2f}% กำลังขยายขึ้น ซึ่งเข้ากับการที่ตลาดเริ่มรับความเสี่ยงด้านการแกว่ง")
        elif iv_change < -0.15:
            options.append(f"IV {iv:.2f}% กำลังลดลง จึงยังไม่เห็นแรงเร่งจาก volatility มาช่วยยืนยัน")
        else:
            options.append(f"IV {iv:.2f}% ยังทรงตัว จึงยังไม่ใช่ตัวเร่งหลัก")

    elif iv is not None:
        options.append(f"IV {iv:.2f}%")

    if skew is not None:
        options.append(f"Skew {skew:+.2f} ช่วยบอกว่าตลาดให้น้ำหนักความเสี่ยงสองฝั่งไม่เท่ากัน แต่ยังไม่ใช้เดี่ยวเป็น trigger")

    if dex is not None:
        options.append(f"DEX {dex / 1_000_000:+.2f}M ช่วยยืนยันแรงของ delta flow รอบนี้ แต่ไม่ใช้แทน price confirmation")

    if flow_put is not None or flow_call is not None:
        pieces = []
        if flow_put is not None:
            pieces.append(f"Put {flow_put:+.0f}")
        if flow_call is not None:
            pieces.append(f"Call {flow_call:+.0f}")
        if flow_put is not None and flow_call is not None and flow_put > 0 and flow_call > 0:
            oi_read = "ความหมายของการเพิ่ม/ลด OI รอบนี้คือ ทั้ง Put และ Call เพิ่มพร้อมกัน จึงอ่านเป็นการเพิ่ม exposure สองฝั่ง มากกว่าจะตีความว่าเป็นสัญญาณซื้อหรือขาย"
        else:
            oi_read = "รอบนี้ OI เปลี่ยน แต่ยังต้องดู price reaction กับ IV ก่อนจะให้น้ำหนักเรื่องทิศทาง"
        options.append("ด้าน OI รอบนี้: " + " / ".join(pieces) + " — " + oi_read + " และ OI เองยังบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย")

    if builds:
        hotspots = []
        for item in builds:
            side = "Call" if str(item.get("side") or "").upper() == "CALL" else "Put"
            strike = _n(item.get("strike"))
            delta_oi = _n(item.get("delta_oi"))
            if strike is not None and delta_oi is not None:
                hotspots.append(f"{side} {_f(strike)} ({delta_oi:+.0f})")
        if hotspots:
            options.append("จุดที่ OI ขยับเด่นคือ " + " และ ".join(hotspots))

    if gamma_flip is not None and current is not None:
        options.append(
            f"Gamma Flip อยู่ที่ {_f(gamma_flip)} และราคาปัจจุบันอยู่"
            + ("เหนือ" if current >= gamma_flip else "ใต้")
            + "ระดับนี้"
        )

    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    if put_wall is not None and call_wall is not None and abs(put_wall - call_wall) > 1e-9:
        options.append(f"Option Walls จริงอยู่ที่ Put {_f(put_wall)} / Call {_f(call_wall)}")

    if dealer_mechanism:
        options.append("ในมุม dealer " + dealer_mechanism + " แต่ข้อมูลนี้ไม่ใช่หลักฐานจาก inventory ของ dealer จริง")

    if (flow_put is not None or flow_call is not None) and not any("ด้าน OI รอบนี้:" in item for item in options):
        pieces = []
        if flow_put is not None:
            pieces.append(f"Put {flow_put:+.0f}")
        if flow_call is not None:
            pieces.append(f"Call {flow_call:+.0f}")
        options.append("ด้าน OI รอบนี้: " + " / ".join(pieces) + " — OI เป็นข้อมูลการเปลี่ยนแปลงของสถานะและยังใช้ระบุ aggressor ไม่ได้")

    if options:
        paragraphs.append("ฝั่ง options ตอนนี้ไม่ได้แย่งบทจากราคา แต่ช่วยอธิบายว่าทำไมระดับนี้ถึงสำคัญ: " + " ".join(options) + ".")

    # What is missing / what changes the view.
    risk: list[str] = []
    contradictions = [
        str(x).strip() for x in (thesis.get("contradictions") or []) if str(x).strip()
    ]
    if contradictions:
        risk.append("สิ่งที่ยังค้านมุมมองคือ " + " / ".join(contradictions[:2]))
    elif h4 and h1 and h4 != h1:
        risk.append("H4 กับ H1 ยังเดินคนละทาง")
    if liquidity:
        gate = str(liquidity.get("gate") or "").upper()
        preferred = str(liquidity.get("preferred_event") or "").upper()
        wait_map = {
            "BUY_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กำลังรอการกวาดสภาพคล่องฝั่งขาย",
        }
        if gate in {"WAITING", "SWEEP_PENDING", "WAIT_LIQUIDITY"} and preferred in wait_map:
            risk.append(wait_map[preferred] + " เพื่อดูว่าการเคลื่อนที่ที่ขอบเป็นการรับจริงหรือกวาดแล้วกลับ")
        elif gate == "SWEEP_PENDING":
            risk.append("สภาพคล่องยังไม่ถูกกวาด จึงไม่ควรไล่ราคากลางทาง")
        elif gate in {"WAITING", "WAIT_LIQUIDITY"} and not preferred:
            risk.append("สภาพคล่องยังไม่มี sweep ที่ชัดพอ จึงยังไม่ใช้เป็น trigger เดี่ยว")
        elif gate == "SWEEP_DETECTED":
            sweep_map = {
                "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อแล้ว",
                "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขายแล้ว",
            }
            risk.append(sweep_map.get(preferred, "เกิด liquidity sweep แล้ว") + " ต้องดู acceptance/rejection หลังการกวาดก่อนถือว่าทางนั้นชนะ")

    if squeeze_status in {"NOT_CONFIRMED", "DEVELOPING"}:
        if squeeze_score is not None:
            risk.append(f"squeeze ยังไม่ครบ ({squeeze_score:.0f}/5) จึงยังไม่ใช้เป็นเหตุผลหลักของการไล่ราคา")
        else:
            risk.append("squeeze ยังไม่ยืนยัน จึงยังไม่ใช้เป็นเหตุผลหลัก")

    invalidation = thesis.get("invalidation") or {}
    invalidation_text = str(invalidation.get("condition") or "").strip()
    bull = (thesis.get("bull_case") or {}).get("confirm") or []
    bear = (thesis.get("bear_case") or {}).get("confirm") or []

    if invalidation_text:
        risk.append("สิ่งที่จะทำให้ผมเปลี่ยนมุมมองคือ " + invalidation_text)
    elif support is not None and resistance is not None:
        bull_text = str(bull[0]) if bull else f"ยืนเหนือ {_f(resistance)} แล้วรีเทสต์ไม่หลุด"
        bear_text = str(bear[0]) if bear else f"หลุด {_f(support)} แล้วรีเทสต์ไม่ผ่าน"
        risk.append(f"ฝั่งขึ้นต้องเห็น {bull_text}; ฝั่งลงต้องเห็น {bear_text}")

    if risk:
        paragraphs.append("ส่วนที่ผมยังไม่ยอมเชื่อคือ " + " ".join(risk) + ".")

    if not thesis and not psych:
        legacy_why = str(ai_result.get("why") or "").strip()
        if legacy_why:
            paragraphs.append("เหตุผลที่ใช้ประกอบคือ " + legacy_why.rstrip(".") + ".")
    action = str(thesis.get("preferred_action") or narrative.get("action") or "").strip()
    if action:
        paragraphs.append("ดังนั้น " + action.rstrip(".") + ".")

    # Keep the final line compact. These are context, not directional evidence.
    context = []
    if basis is not None:
        context.append(f"Basis {basis:+.2f}")
    if futures is not None:
        context.append(f"FUT {_f(futures)}")
    if dte is not None:
        context.append(f"DTE {_f(dte, 2)}")
    if context:
        paragraphs.append("ตัวเลขที่ใช้เป็นบริบท: " + " • ".join(context))

    return "\n\n".join(p.strip() for p in paragraphs if p.strip())

def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any],
    ai_result: dict[str, Any],
) -> str:
    """Public presentation contract for the Telegram desk note."""
    return _human_article(parsed, narrative, ai_result)


__all__ = ["build_human_article"]
