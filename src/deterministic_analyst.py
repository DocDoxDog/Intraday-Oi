"""Deterministic analyst fallback.

Produces a useful conditional market read when the LLM path is unavailable.
This module never invents prices or directional positioning.
"""
from __future__ import annotations

from typing import Any


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


def _fmt(v: Any, digits: int = 2) -> str:
    n = _num(v)
    return f"{n:,.{digits}f}" if n is not None else "UNKNOWN"


def _state(parsed: dict[str, Any]) -> dict[str, Any]:
    return (parsed.get("raw_series") or {}).get("market_state") or {}


def _technical(parsed: dict[str, Any]) -> dict[str, Any]:
    return parsed.get("technical_context") or {}



def _smart_reference(parsed: dict[str, Any], history: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    """Choose the historical anchor that best explains a meaningful change."""
    now = _num(parsed.get("future_price"))
    candidates: list[tuple[str, dict[str, Any], float]] = []

    def add(label: str, row: dict[str, Any] | None) -> None:
        if not isinstance(row, dict):
            return
        price = _num(row.get("future_price"))
        if now is None or price is None:
            return
        delta = abs(now - price)
        raw = row.get("raw_series") or {}
        gex = raw.get("gex") or {}
        current_gex = _num(((parsed.get("raw_series") or {}).get("gex") or {}).get("net_gex"))
        base_gex = _num(gex.get("net_gex"))
        score = min(delta / max(now, 1.0) * 800.0, 4.0)
        if current_gex is not None and base_gex is not None and (current_gex < 0) != (base_gex < 0):
            score += 4.0
        candidates.append((label, row, score))

    add("ชั่วโมงก่อน", history.get("hour_ago"))
    add("ช่วงก่อนหน้า", history.get("two_hours_ago"))

    today = history.get("today") or {}
    if today.get("first_snapshot_time") and today.get("future_price_open") is not None:
        add("ช่วงเปิด session", {
            "captured_at": today.get("first_snapshot_time"),
            "future_price": today.get("future_price_open"),
            "vol": today.get("vol_first"),
            "raw_series": {"gex": today.get("oi_first") or {}},
        })

    yesterday = history.get("yesterday") or {}
    if yesterday.get("count") and yesterday.get("future_price_last") is not None:
        add("session ก่อน", {
            "captured_at": yesterday.get("latest_snapshot_time"),
            "future_price": yesterday.get("future_price_last"),
            "vol": yesterday.get("vol_last"),
            "raw_series": {"gex": yesterday.get("oi_last") or {}},
        })

    if not candidates:
        return None, None
    candidates.sort(key=lambda x: x[2], reverse=True)
    label, row, score = candidates[0]
    if score < 0.35:
        return None, None
    return label, row


def build_deterministic_fallback(
    parsed: dict[str, Any],
    history: dict[str, Any] | None,
    *,
    error: str,
) -> dict[str, Any]:
    """Build a conditional analyst, not a data-dump fallback."""
    history = history or {}
    raw = parsed.get("raw_series") or {}
    totals = raw.get("totals") or {}
    gex = raw.get("gex") or {}
    state = _state(parsed)
    flow = state.get("flow") or {}
    gamma = state.get("gamma") or {}
    technical = _technical(parsed)
    timeframes = technical.get("timeframes") or {}
    trends = {
        tf: str((ctx or {}).get("trend") or "").lower()
        for tf, ctx in timeframes.items()
        if isinstance(ctx, dict)
    }
    h4, h1 = trends.get("h4"), trends.get("h1")
    m15, m5 = trends.get("m15"), trends.get("m5")
    # H4 is the structural anchor; H1 is confirmation/transition context.
    # Do not collapse a clear H4 thesis into MIXED merely because H1 is moving.
    htf = (
        "BULLISH" if h4 == "bullish"
        else "BEARISH" if h4 == "bearish"
        else "BULLISH" if h1 == "bullish"
        else "BEARISH" if h1 == "bearish"
        else "MIXED"
    )

    future = _num(parsed.get("future_price"))
    cfd = _num(parsed.get("cfd_price"))
    basis = _num(parsed.get("basis_diff"))
    call_wall = _num(gamma.get("call_wall"))
    put_wall = _num(gamma.get("put_wall"))
    if call_wall is None:
        call_wall = _num(gex.get("call_wall"))
    if put_wall is None:
        put_wall = _num(gex.get("put_wall"))

    # market_state gamma walls are already in normalized CFD coordinates.
    current = cfd
    net_gex = _num(gamma.get("net_gex"))
    iv = _num(gamma.get("iv")) or _num(parsed.get("vol"))
    dte = _num(parsed.get("dte"))
    put_oi = _num(flow.get("oi_put"))
    call_oi = _num(flow.get("oi_call"))
    put_change = _num(flow.get("oi_change_put"))
    call_change = _num(flow.get("oi_change_call"))
    churn = _num(flow.get("source_churn_total"))
    news = parsed.get("news_context") or []
    quant = state.get("quant_metrics") or {}
    q_returns = quant.get("returns") or {}
    q_oi = quant.get("open_interest") or {}
    q_gamma = quant.get("gamma") or {}
    q_vol = quant.get("volatility") or {}
    q_risk = quant.get("risk_flags") or []
    fresh_news = [
        x for x in news
        if isinstance(x, dict)
        and str(x.get("freshness") or "").upper() in {"FRESH", "RECENT"}
    ]

    trigger = str((state.get("decision_framework") or {}).get("steps", {}).get("8_decision") or "")
    if not trigger:
        trigger = "WAIT_FOR_LIQUIDITY_TRIGGER" if htf != "MIXED" else "WAIT_FOR_STRUCTURE_RESOLUTION"

    conflict = []
    if htf == "MIXED":
        conflict.append("H4/H1 ไม่สอดคล้องกัน")
    if put_change is not None and call_change is not None and put_change > 0 and call_change > 0:
        conflict.append("Put และ Call OI Change เพิ่มพร้อมกัน จึงยังไม่ใช่ directional signal")
    if basis is not None and abs(basis) > 10:
        conflict.append("Futures/CFD basis สูง ต้องระวังการเทียบ level ข้าม instrument")
    if fresh_news:
        conflict.append("มี catalyst สด ต้องรอ price response ก่อนให้น้ำหนักทิศทาง")

    # Never claim dealer direction from GEX alone.
    gamma_context = (
        "Positive gamma → context มีแนวโน้ม dampen/mean-revert"
        if net_gex is not None and net_gex > 0
        else "Negative gamma → context มีโอกาส amplify movement"
        if net_gex is not None and net_gex < 0
        else "Gamma regime UNKNOWN"
    )

    long_condition = (
        f"ต้องเห็น price acceptance/retest เหนือ Call Wall { _fmt(call_wall) } "
        "และ H1/M15 ยืนยัน bullish structure"
        if call_wall is not None
        else "ต้องมี bullish structure + breakout/acceptance ที่มีหลักฐาน"
    )
    short_condition = (
        f"ต้องเห็น break/retest-failure ใต้ Put Wall { _fmt(put_wall) } "
        "และ H1/M15 ยืนยัน bearish structure"
        if put_wall is not None
        else "ต้องมี bearish structure + downside break ที่มีหลักฐาน"
    )

    if htf == "BULLISH":
        bias = "LONG_CONDITIONAL"
    elif htf == "BEARISH":
        bias = "SHORT_CONDITIONAL"
    else:
        bias = "WAIT"

    status = "DEGRADED"

    # Build the same change-first story the live renderer expects, so an LLM
    # outage does not send the old indicator-by-indicator fallback article.
    hour = history.get("hour_ago") or {}
    yesterday = history.get("yesterday") or {}
    current_price = cfd if cfd is not None else future
    current_history_price = future if future is not None else cfd
    h1_price = _num(hour.get("future_price"))
    d1_price = _num(yesterday.get("future_price_last")) if yesterday.get("count") else None
    h1_delta = current_history_price - h1_price if current_history_price is not None and h1_price is not None else None
    d1_delta = current_history_price - d1_price if current_history_price is not None and d1_price is not None else None
    direction_text = "ขาขึ้น" if htf == "BULLISH" else "ขาลง" if htf == "BEARISH" else "ยังไม่ชัดเจน"
    call_wall_fallback = call_wall
    put_wall_fallback = put_wall
    range_text = (
        f" โดยราคายังอยู่ระหว่างโซนสำคัญ {_fmt(put_wall_fallback)}–{_fmt(call_wall_fallback)}"
        if current_price is not None and put_wall_fallback is not None and call_wall_fallback is not None
        and put_wall_fallback < current_price < call_wall_fallback
        else ""
    )
    gamma_story = (
        " Gamma เป็นลบ ทำให้การเคลื่อนไหวมีโอกาสถูกขยาย."
        if net_gex is not None and net_gex < 0
        else " Gamma เป็นบวก จึงมีแรงช่วยชะลอการแกว่งมากกว่า."
        if net_gex is not None and net_gex > 0
        else ""
    )
    timeframe_names = {"h4": "H4", "h1": "H1", "m15": "M15", "m5": "M5"}
    timeframe_story = " ".join(
        f"{timeframe_names[tf]} {('ขาขึ้น' if trends.get(tf) == 'bullish' else 'ขาลง' if trends.get(tf) == 'bearish' else 'ยังไม่ชัด')}"
        for tf in ("h4", "h1", "m15", "m5")
        if tf in trends
    )
    timeframe_implication = (
        " โดย H4 เป็นกรอบกำหนดโครงสร้างหลัก, H1 ใช้ตรวจการยืนยันหรือการพักตัว "
        "และ M15/M5 ใช้หาจังหวะ execution; การเรียงตัวไปทางเดียวกันเพิ่มน้ำหนัก continuation "
        "แต่ยังต้องเห็น break/acceptance หรือ retest ยืนยัน"
        if all(trends.get(tf) in {"bullish", "bearish"} for tf in ("h4", "h1", "m15", "m5"))
        and len({trends.get(tf) for tf in ("h4", "h1", "m15", "m5")}) == 1
        else " ความไม่สอดคล้องระหว่างกรอบใหญ่กับกรอบย่อยต้องแยกว่าเป็น pullback หรือการเปลี่ยนโครงสร้างก่อนให้น้ำหนัก continuation"
        if htf != "MIXED" and any(trends.get(tf) in {"bullish", "bearish"} and trends.get(tf) != htf.lower() for tf in ("h1", "m15", "m5"))
        else ""
    )
    overview = (
        f"ตอนนี้ทองอยู่แถว {_fmt(current_price)} และโครงสร้างหลักเป็น{direction_text}{range_text}."
        + (f" ภาพหลายกรอบเวลา: {timeframe_story}." if timeframe_story else "")
        + timeframe_implication + f"{gamma_story}"
        + (f" IV อยู่ที่ {_fmt(iv,2)}%." if iv is not None else "")
        + (f" DTE เหลือ {_fmt(dte,2)} วัน." if dte is not None else "")
    )

    reference_label, reference_row = _smart_reference(parsed, history)
    comparison_bits = []
    reference_price = _num((reference_row or {}).get("future_price"))
    reference_delta = current_history_price - reference_price if current_history_price is not None and reference_price is not None else None
    if reference_label and reference_delta is not None:
        comparison_bits.append(
            f"เมื่อเทียบกับ{reference_label} ราคาปัจจุบัน"
            f"{'ลดลง' if reference_delta < 0 else 'เพิ่มขึ้น' if reference_delta > 0 else 'แทบไม่เปลี่ยน'} และ "
            + (f"ยังอยู่ต่ำกว่าโซนสำคัญ {_fmt(call_wall)}" if htf == "BEARISH" and call_wall is not None and current_price < call_wall else
               f"ยังอยู่เหนือโซนสำคัญ {_fmt(put_wall)}" if htf == "BULLISH" and put_wall is not None and current_price > put_wall else
               "ตำแหน่งเมื่อเทียบกับโซนสำคัญยังไม่เปลี่ยนชัดเจน")
        )
    else:
        history_story = "ยังไม่มี historical baseline ที่ผ่านการตรวจสอบ จึงยังยืนยันการเปลี่ยนแปลงจากรอบก่อนหน้าไม่ได้"
    history_story = " ".join(comparison_bits) if comparison_bits else history_story

    why_parts = []
    if net_gex is not None:
        why_parts.append(gamma_context.replace("Positive gamma → context มีแนวโน้ม dampen/mean-revert", "Gamma เป็นบวก จึงมีแนวโน้มช่วยชะลอการแกว่ง")
                           .replace("Negative gamma → context มีโอกาส amplify movement", "Gamma เป็นลบ จึงมีโอกาสขยายการเคลื่อนไหวของราคา"))
    iv_change = _num((state.get("volatility") or {}).get("iv_change_1h"))
    skew_value = _num((state.get("volatility") or {}).get("skew"))
    if iv_change is not None and iv_change > 0:
        why_parts.append("ความผันผวนระยะสั้นยังขยายตัวเมื่อเทียบกับชั่วโมงก่อน")
    elif iv_change is not None and iv_change < 0:
        why_parts.append("ความผันผวนระยะสั้นเริ่มลดลงเมื่อเทียบกับชั่วโมงก่อน")
    if skew_value is not None and skew_value > 0:
        why_parts.append("Put Skew ยังเอียงไปทาง downside สะท้อนการจ่าย premium เพื่อป้องกันความเสี่ยงฝั่งลง")
    if iv is not None and dte is not None:
        why_parts.append(
            f"ATM IV {_fmt(iv,2)}% กับ DTE {_fmt(dte,2)} วันบอกว่าตลาดกำลัง price ความเสี่ยงในช่วงอายุสัญญาที่เหลือ "
            "แต่ IV เพียงค่าเดียวไม่บอกทิศทาง และต้องอ่านร่วมกับ skew กับ realized movement"
        )
    iv_realized = _num(q_vol.get("iv_minus_realized_proxy"))
    if iv_realized is not None:
        why_parts.append(
            f"ส่วนต่าง IV เทียบ realized-volatility proxy อยู่ที่ {_fmt(iv_realized,4)} "
            "ใช้ประเมิน premium ของความผันผวน ไม่ใช่สัญญาณขึ้นหรือลงโดยลำพัง"
        )
    if put_change is not None and call_change is not None and put_change > 0 and call_change > 0:
        why_parts.append("OI เพิ่มทั้งสองฝั่ง จึงสะท้อนกิจกรรมของสถานะมากกว่าจะบอกว่าใครเป็น aggressor")
    why = " ".join(why_parts) or "หลักฐาน options/volatility ที่ใช้ขยายเหตุผลยังไม่ครบ"

    # Do not dump conflict labels into the customer article. Keep them as
    # internal evidence while the narrative states the actual implication.

    evidence_refs = ["itb:oi:deterministic", "itb:oi:history"]
    if news:
        evidence_refs.append("itb:news:latest")

    positioning_story = ""
    if put_change is not None and call_change is not None:
        if put_change > 0 and call_change > 0:
            positioning_story = (
                "OI เพิ่มขึ้นทั้งฝั่ง Put และ Call สะท้อนกิจกรรมของสถานะทั้งสองฝั่ง "
                "แต่ ΔOI ไม่สามารถระบุ aggressor หรือยืนยัน dealer inventory ได้"
            )
        elif put_change < 0 and call_change < 0:
            positioning_story = (
                "OI ลดลงทั้งฝั่ง Put และ Call แต่ข้อมูลนี้เพียงอย่างเดียวยังระบุไม่ได้ว่า "
                "เป็นการปิดสถานะฝั่งใดหรือใครเป็นผู้เริ่มธุรกรรม"
            )
        else:
            positioning_story = (
                "การเปลี่ยนแปลง OI ของ Put และ Call ไม่สอดคล้องกัน "
                "จึงใช้เป็นบริบทประกอบ ไม่ใช่หลักฐานยืนยันทิศทางหรือ aggressor"
            )
    elif put_change is not None or call_change is not None:
        positioning_story = (
            "ข้อมูล ΔOI มีให้เพียงบางส่วน จึงยังสรุปภาพ positioning ทั้งสองฝั่งไม่ได้"
        )

    conflict_story = ""
    conflict_parts = []
    if h4 in {"bullish", "bearish"} and h1 in {"bullish", "bearish"} and h4 != h1:
        conflict_parts.append(
            f"โครงสร้าง H4 เป็น {h4} แต่ H1 เป็น {h1} ทำให้ต้องให้น้ำหนัก H4 เป็นกรอบหลักและรอ H1 ยืนยัน"
        )
    if basis is not None and abs(basis) > 10:
        conflict_parts.append(
            "Basis ระหว่าง Futures กับ CFD ยังสูง จึงต้องระวังการเทียบระดับข้าม instrument"
        )
    if put_change is not None and call_change is not None and put_change > 0 and call_change > 0:
        conflict_parts.append(
            "OI เพิ่มทั้งสองฝั่ง แต่ยังไม่มีข้อมูล aggressor ที่ยืนยันแรงซื้อหรือแรงขาย"
        )
    conflict_story = " ".join(conflict_parts)

    oi_quant_parts = []
    call_put_ratio = _num(q_oi.get("call_put_ratio"))
    oi_imbalance = _num(q_oi.get("imbalance"))
    gex_per_oi = _num(q_gamma.get("gex_per_total_oi"))
    if call_put_ratio is not None:
        oi_quant_parts.append(f"Call/Put OI ratio {_fmt(call_put_ratio,3)}")
    if oi_imbalance is not None:
        oi_quant_parts.append(f"OI imbalance {_fmt(oi_imbalance,3)}")
    if churn is not None:
        oi_quant_parts.append(f"source churn {_fmt(churn,2)}")
    if gex_per_oi is not None:
        oi_quant_parts.append(f"GEX ต่อ Total OI {_fmt(gex_per_oi,2)}")
    oi_quant_story = (
        " มิติประกอบจากข้อมูลเชิงปริมาณคือ " + ", ".join(oi_quant_parts)
        + " ซึ่งช่วยบอกความหนาแน่น/ความไม่สมดุลของ positioning แต่ไม่ใช่หลักฐานระบุผู้ริเริ่มธุรกรรม"
        if oi_quant_parts else ""
    )

    news_parts = []
    for item in fresh_news[:2]:
        headline = str(item.get("headline") or "").strip()
        if not headline:
            continue
        release = ""
        actual = item.get("actual")
        forecast = item.get("forecast")
        previous = item.get("previous")
        if actual not in (None, "") and forecast not in (None, ""):
            release = f" Actual {actual} เทียบ Forecast {forecast}"
            if previous not in (None, ""):
                release += f" และ Previous {previous}"
        news_parts.append(f"{headline}{release}")
    macro_story = (
        "มี catalyst ที่ผ่านเกณฑ์ freshness ได้แก่ " + "; ".join(news_parts)
        + " แต่ต้องตรวจ USD, Treasury yields และปฏิกิริยาราคาทองจริงก่อนสรุปผลต่อทิศทาง"
        if news_parts else
        "รอบนี้ไม่มีข่าวที่ผ่านเกณฑ์ freshness ในชุดข้อมูลที่ใช้ จึงไม่ยก headline เก่ามาเป็น catalyst"
    )

    execution_story = (
        "แม้มี directional expectation ตามโครงสร้าง แต่การเปิดสถานะยังต้องผ่าน Spot freshness, "
        "price confirmation และ deterministic risk gate ก่อนทุกครั้ง"
    )
    customer_story = "\n\n".join(
        paragraph for paragraph in (
            overview + " " + history_story,
            "เหตุผลประกอบคือ " + why + (" " + positioning_story if positioning_story else "")
            + oi_quant_story + " " + macro_story
            + ((" ประเด็นที่ยังขัดแย้งคือ " + conflict_story) if conflict_story else ""),
            (
                "ดังนั้น " + (
                    "คง Expectation ฝั่งลง แต่รอ Buy-side liquidity sweep และ bearish reaction ก่อนพิจารณา Short"
                    if htf == "BEARISH" else
                    "คง Expectation ฝั่งขึ้น แต่รอ Sell-side liquidity sweep และ bullish reaction ก่อนพิจารณา Long"
                    if htf == "BULLISH" else
                    "ยังไม่เลือกฝั่งจนกว่าจะมี liquidity event และ price response ที่ชัดเจน"
                )
                + " " + execution_story
            ),
        )
        if paragraph.strip()
    )

    return {
        "analysis_status": status,
        "_market_analyst_v3": {
            "narrative": {
                "market_analysis": customer_story,
                "now": customer_story,
            }
        },
        "market_overview": overview,
        "market_regime": "TRANSITION_UNCERTAIN" if htf == "MIXED" else htf,
        "macro": (
            f"มี {len(fresh_news)} fresh/recent news evidence; ใช้เป็น catalyst/risk factor "
            "และไม่ถือเป็น entry signal"
            if fresh_news else "ไม่มี fresh/recent macro catalyst ที่พร้อมยืนยัน direction"
        ),
        "financial_engineering": (
            f"Net GEX {_fmt(net_gex,1)} | IV {_fmt(iv,2)}% | DTE {_fmt(dte,2)} | {gamma_context}; "
            f"IV-realized proxy={_fmt(q_vol.get('iv_minus_realized_proxy'),4)} | "
            f"GEX/total OI={_fmt(q_gamma.get('gex_per_total_oi'),2)}"
        ),
        "market_microstructure": (
            f"H4={h4 or 'UNKNOWN'} H1={h1 or 'UNKNOWN'} "
            f"M15={m15 or 'UNKNOWN'} M5={m5 or 'UNKNOWN'}; "
            "ต้องแยก level → break → acceptance/retest → trigger"
        ),
        "market_psychology": "ยังไม่ระบุ participant intent; OI/GEX เพียงอย่างเดียวไม่พอสำหรับ dealer/inventory claim",
        "what": (
            f"Futures {_fmt(future)} | CFD {_fmt(cfd)} | Basis {_fmt(basis)} | "
            f"Call Wall {_fmt(call_wall)} | Put Wall {_fmt(put_wall)}"
        ),
        "why": why,
        "positioning": (
            f"Current OI Put {_fmt(put_oi,0)} / Call {_fmt(call_oi,0)}; "
            f"OI Change Put {_fmt(put_change,0)} / Call {_fmt(call_change,0)}; "
            f"Call/Put OI={_fmt(q_oi.get('call_put_ratio'),2)} | OI imbalance={_fmt(q_oi.get('imbalance'),3)} | "
            f"Churn {_fmt(churn,2)}"
        ),
        "history_comparison": history_story,
        "levels": {
            "resistance_main": call_wall,
            "support_main": put_wall,
            "resistance_current": call_wall,
            "support_current": put_wall,
        },
        "scenarios": {
            "bull": long_condition,
            "bear": short_condition,
            "sideway": "ถ้ายังไม่มี acceptance/break ที่ยืนยันได้ ให้ถือเป็น transition/range และรอ trigger",
        },
        "base_case": long_condition if htf == "BULLISH" else short_condition if htf == "BEARISH" else "WAIT_FOR_STRUCTURE_RESOLUTION",
        "alternative_case": short_condition if htf == "BULLISH" else long_condition if htf == "BEARISH" else "WAIT_FOR_STRUCTURE_RESOLUTION",
        "invalidation_case": "เมื่อ structure และ trigger ที่รองรับ thesis ไม่เป็นจริงหรือเกิด opposite acceptance/retest",
        "bias": bias,
        "uncertainty": 1.0 if htf == "MIXED" else 0.6,
        "why_not_long": [
            "ยังไม่มี confirmation ของ acceptance/retest สำหรับ long"
            if htf != "BULLISH" else "แม้ HTF bullish แต่ trigger ต้องยืนยันก่อน"
        ],
        "why_not_short": [
            "ยังไม่มี confirmation ของ break/retest-failure สำหรับ short"
            if htf != "BEARISH" else "แม้ HTF bearish แต่ trigger ต้องยืนยันก่อน"
        ],
        "trade_plan": {
            "status": "CONDITIONAL",
            "direction": bias,
            "long": {"condition": long_condition},
            "short": {"condition": short_condition},
            "market_condition": "DEGRADED / DETERMINISTIC FALLBACK",
            "risk_note": "Conditional roadmap only; not an execution instruction.",
        },
        "final_trade_idea": (
            "ดังนั้นสิ่งที่ต้องรอคือ Buy-side Liquidity Sweep แล้วเกิด bearish reaction ก่อน Short; ไม่ไล่ราคา"
            if htf == "BEARISH" else
            "ดังนั้นสิ่งที่ต้องรอคือ Sell-side Liquidity Sweep แล้วเกิด bullish reaction ก่อน Long; ไม่ไล่ราคา"
            if htf == "BULLISH" else
            "ดังนั้นต้องรอ liquidity event ที่ทำให้เลือกฝั่งได้ชัดเจนก่อน"
        ),
        "data_limitations": [
            "LLM output unavailable or rejected: " + str(error)[:300],
            "Quant risk flags: " + (", ".join(q_risk) if q_risk else "NONE/UNKNOWN"),
            "Fallback does not infer dealer positioning from GEX.",
            "OI Change/Churn are activity evidence, not aggressor direction.",
        ],
        "evidence_refs": evidence_refs,
    }
