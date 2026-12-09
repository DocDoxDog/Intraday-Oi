"""Customer-facing analysis for scheduled/breaking news events."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _show(value: Any, digits: int = 2) -> str:
    n = _num(value)
    return f"{n:,.{digits}f}" if n is not None else "—"


def _clean(value: Any, fallback: str = "—") -> str:
    text = str(value or "").strip()
    return text or fallback


def _thai_event_time(value: Any) -> str:
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return "—"
        return dt.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M ICT")
    except (TypeError, ValueError):
        return _clean(value)


def _market_snapshot(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or {}
    levels = state.get("levels") or {}
    volatility = state.get("volatility") or {}
    technical = parsed.get("technical_context") or {}
    m5 = (technical.get("timeframes") or {}).get("m5") or {}
    return {
        "cfd": _num(parsed.get("cfd_price")),
        "fut": _num(parsed.get("future_price")),
        "iv": _num(parsed.get("vol")) or _num(volatility.get("iv")),
        "net_gex": _num(gamma.get("net_gex")),
        "gex_change_1h": _num(((state.get("history") or {}).get("1h") or {}).get("gex")),
        "put_wall": _num(gamma.get("put_wall")),
        "call_wall": _num(gamma.get("call_wall")),
        "support": _num(levels.get("support_current")),
        "resistance": _num(levels.get("resistance_current")),
        "m5_close": _num(m5.get("close")),
        "m5_prev": _num(m5.get("previous_close")),
        "m5_sweep": _clean(m5.get("sweep"), "none").lower(),
        "structural": _clean(
            (state.get("decision") or {}).get("structural_bias"),
            "MIXED",
        ).upper(),
        "call_oi_change": _num((state.get("flow") or {}).get("oi_change_call")),
        "put_oi_change": _num((state.get("flow") or {}).get("oi_change_put")),
        "iv_change_1h": _num(volatility.get("iv_change_1h")),
    }


def _reaction(snapshot: dict[str, Any]) -> str:
    close = snapshot.get("m5_close")
    prev = snapshot.get("m5_prev")
    if close is None or prev is None or prev == 0:
        return "ยังไม่มี price-response 5 นาทีที่ยืนยันได้"
    delta = close - prev
    pct = delta / prev * 100
    if abs(delta) < 0.01:
        return "แท่ง M5 ล่าสุดแทบไม่เปลี่ยน จึงยังไม่มีแรงตอบรับชัด"
    direction = "ขึ้น" if delta > 0 else "ลง"
    return f"M5 ล่าสุด {direction} {_show(delta)} ({pct:+.2f}%)"


def _phase_title(phase: str) -> str:
    return {
        "PRE_T90": "🕘 T-90 — เตรียมรับข่าว",
        "PRE_T15": "⚠️ T-15 — เข้าช่วงเสี่ยง",
        "LOCK": "🔒 NEWS LOCK — งดไล่ราคา",
        "RELEASE": "🚨 RELEASE — ข่าวออกแล้ว",
        "POST_T5": "📈 T+5 — อ่านแรงตอบรับ",
        "POST_T30": "🧭 T+30 — ตรวจการยอมรับราคา",
        "BREAKING": "🚨 BREAKING NEWS — ข่าวใหม่",
    }.get(str(phase), "📰 NEWS EVENT")


def _numeric_surprise(action: dict[str, Any]) -> str:
    actual = _num(action.get("surprise", {}).get("actual") if isinstance(action.get("surprise"), dict) else action.get("actual"))
    forecast = _num(action.get("surprise", {}).get("forecast") if isinstance(action.get("surprise"), dict) else action.get("forecast"))
    previous = action.get("previous")
    if actual is None or forecast is None:
        return (
            f"Actual {_clean(action.get('actual'))} | "
            f"Forecast {_clean(action.get('forecast'))} | "
            f"Previous {_clean(previous)}"
        )
    delta = actual - forecast
    return (
        f"Actual {_show(actual)} | Forecast {_show(forecast)} | "
        f"Surprise {'+' if delta > 0 else ''}{_show(delta)} | Previous {_clean(previous)}"
    )



def _macro_causality(action: dict[str, Any]) -> dict[str, Any]:
    row = action.get("macro_causality")
    return row if isinstance(row, dict) else {}


def _gold_bias_text(value: Any) -> str:
    raw = str(value or "").strip().upper()
    return {
        "POTENTIALLY_NEGATIVE": "มีแรงกดดันทอง",
        "NEGATIVE": "มีแรงกดดันทอง",
        "POTENTIALLY_POSITIVE": "มีแรงหนุนทอง แต่ยังต้องรอราคายืนยัน",
        "POTENTIALLY_SUPPORTIVE": "มีแรงหนุนทอง แต่ยังต้องรอราคายืนยัน",
        "BULLISH": "มีแรงหนุนทอง",
        "POSITIVE": "มีแรงหนุนทอง",
        "NEUTRAL": "ยังไม่ชี้ทางทองชัด",
    }.get(raw, _clean(value, "ยังไม่ชี้ทางทองชัด"))



def _macro_label(value: Any) -> str:
    raw = str(value or "").strip().upper()
    return {
        "HAWKISH": "ร้อนขึ้นต่อดอกเบี้ย",
        "HAWKISH_PRESSURE": "มีแรงกดดันให้ Fed คุมดอกเบี้ยตึงขึ้น",
        "DOVISH": "ผ่อนคลายต่อดอกเบี้ย",
        "DOVISH_PRESSURE": "แรงกดดันให้ Fed ผ่อนคลายลดลง",
        "MIXED": "ข้อมูลสวนกัน",
        "UNKNOWN": "ยังตีความทิศทางไม่ได้",
    }.get(raw, _clean(value, "ยังตีความทิศทางไม่ได้"))


def _economic_label(value: Any) -> str:
    raw = str(value or "").strip().upper()
    return {
        "HOTTER": "ร้อนกว่าคาด",
        "COOLING": "เย็นกว่าคาด",
        "MIXED": "ออกมาผสม",
        "NEUTRAL": "ใกล้เคียงคาด",
        "ABOVE_FORECAST": "สูงกว่าคาด",
        "BELOW_FORECAST": "ต่ำกว่าคาด",
        "AT_FORECAST": "ตรงคาด",
    }.get(raw, _clean(value, "ยังสรุปไม่ได้"))


def _gold_label(value: Any) -> str:
    raw = str(value or "").strip().upper()
    return {
        "BULLISH": "มีแรงหนุนทอง",
        "BEARISH": "มีแรงกดดันทอง",
        "POTENTIALLY_SUPPORTIVE": "มีแรงหนุนทอง แต่ยังต้องรอราคายืนยัน",
        "POTENTIALLY_NEGATIVE": "มีแรงกดดันทอง แต่ยังต้องรอราคายืนยัน",
        "NEGATIVE": "มีแรงกดดันทอง",
        "POSITIVE": "มีแรงหนุนทอง",
        "MIXED": "ยังชี้ทางทองไม่ชัด",
        "UNKNOWN": "ยังชี้ทางทองไม่ได้",
    }.get(raw, _clean(value, "ยังชี้ทางทองไม่ได้"))


def _reaction_state(snapshot: dict[str, Any], gold_bias: Any) -> tuple[str, str]:
    close = snapshot.get("m5_close")
    prev = snapshot.get("m5_prev")
    if close is None or prev is None or prev == 0:
        return "UNCONFIRMED", "ยังไม่มี M5 reaction ที่ใช้ยืนยันข่าวได้"

    pct = (close - prev) / prev
    support = snapshot.get("support")
    resistance = snapshot.get("resistance")
    bias = str(gold_bias or "").upper()

    if bias in {"BEARISH", "NEGATIVE", "POTENTIALLY_NEGATIVE"}:
        if support is not None and close < support:
            return "CONFIRMED", "ราคาลงและหลุดแนวรับหลังข่าว"
        if resistance is not None and close > resistance:
            return "CONTRADICTED", "ราคากลับขึ้นเหนือแนวต้าน สวนแรงกดดันทองจากข่าว"
        if pct <= -0.0005:
            return "PARTIAL", "ราคาลงตามข่าว แต่ยังไม่หลุด reaction support"
        if pct >= 0.0005:
            return "CONTRADICTED", "ราคาขึ้นสวนแรงกดดันทองจากข่าว"
    elif bias in {"BULLISH", "POSITIVE", "POTENTIALLY_SUPPORTIVE"}:
        if resistance is not None and close > resistance:
            return "CONFIRMED", "ราคาขึ้นและทะลุแนวต้านหลังข่าว"
        if support is not None and close < support:
            return "CONTRADICTED", "ราคาหลุดแนวรับ สวนแรงหนุนทองจากข่าว"
        if pct >= 0.0005:
            return "PARTIAL", "ราคาขึ้นตามข่าว แต่ยังไม่ผ่าน reaction resistance"
        if pct <= -0.0005:
            return "CONTRADICTED", "ราคาลงสวนแรงหนุนทองจากข่าว"
    return "UNCONFIRMED", "ราคาขยับไม่มากพอที่จะยืนยันทางของข่าว"


def _gamma_volatility_line(snapshot: dict[str, Any]) -> str:
    gex = snapshot.get("net_gex")
    iv = snapshot.get("iv")
    iv_change = snapshot.get("iv_change_1h")
    gamma_text = "Gamma ยังไม่ทราบ"
    if gex is not None:
        gamma_text = "Negative Gamma — ตลาดมีโอกาสขยายการแกว่งเมื่อราคาเร่ง" if gex < 0 else (
            "Positive Gamma — การเคลื่อนไหวมีโอกาสถูกดูดกลับมากกว่า" if gex > 0
            else "Gamma ใกล้ศูนย์ — ยังไม่มีแรงคุมทิศจาก Gamma ชัด"
        )
    iv_text = f"IV {_show(iv)}%"
    if iv_change is not None:
        iv_text += f" | 1H {iv_change:+.2f} vol-point"
    return f"{gamma_text} | {iv_text}"


def _oi_read_line(snapshot: dict[str, Any]) -> str:
    cfd = snapshot.get("cfd")
    call_wall = snapshot.get("call_wall")
    put_wall = snapshot.get("put_wall")
    call_change = snapshot.get("call_oi_change")
    put_change = snapshot.get("put_oi_change")
    notes: list[str] = []
    if call_change is not None and call_change != 0:
        if cfd is not None and call_wall is not None and call_wall > cfd:
            notes.append(f"Call +{call_change:,.0f} เหนือราคา = overhead level ที่ต้องจับตา")
        elif cfd is not None and call_wall is not None and call_wall < cfd:
            notes.append(f"Call {call_change:+,.0f} ใต้ราคา = ไม่ตีความเป็นแนวต้านอัตโนมัติ")
        else:
            notes.append(f"Call {call_change:+,.0f}")
    if put_change is not None and put_change != 0:
        if cfd is not None and put_wall is not None and put_wall < cfd:
            notes.append(f"Put +{put_change:,.0f} ใต้ราคา = มีฐานรองรับที่ต้องทดสอบ")
        elif cfd is not None and put_wall is not None and put_wall > cfd:
            notes.append(f"Put {put_change:+,.0f} เหนือราคา = overhead level ไม่ใช่ support อัตโนมัติ")
        else:
            notes.append(f"Put {put_change:+,.0f}")
    if not notes:
        return "OI flow: ยังไม่มีการเปลี่ยนแปลงต่อ strike ที่ชัดพอสำหรับตีความ"
    return "OI flow: " + " | ".join(notes)


def _news_decision_line(snapshot: dict[str, Any], gold_bias: Any, phase: str) -> str:
    state, reason = _reaction_state(snapshot, gold_bias)
    action = {
        "CONFIRMED": "ข่าวกับราคาไปทางเดียวกัน: ใช้ reaction boundary เป็น execution gate",
        "PARTIAL": "ข่าวเริ่มถูกสะท้อนในราคา แต่ยังไม่ผ่านระดับสำคัญ: ยังไม่ไล่ราคา",
        "CONTRADICTED": "ราคาแย้งข่าว: ห้ามฟันธงจาก macro headline; รอดูว่าแรงสวนยืนได้หรือไม่",
        "UNCONFIRMED": "ยังไม่มีราคา/volatility response พอ: ข่าวเป็น context ไม่ใช่ entry",
    }[state]
    if phase == "POST_T30":
        action = {
            "CONFIRMED": "T+30 ยังยืนยันทางเดิม: ให้ price structure + liquidity เป็นตัวคุมแผน",
            "PARTIAL": "T+30 ยังไม่ผ่านระดับ: ลด conviction และรอราคาชัดก่อน",
            "CONTRADICTED": "T+30 ยังสวนข่าว: ให้ตลาดที่เกิดขึ้นจริงนำ thesis ไม่ใช่ headline",
            "UNCONFIRMED": "T+30 ยังไม่ยืนยัน: ไม่ควรสร้างความมั่นใจจากข่าวอย่างเดียว",
        }[state]
    return f"News verdict: {state} — {reason}. {action}"

def _action_line(phase: str) -> str:
    return {
        "PRE_T90": "Action: เตรียม scenario จากระดับจริงก่อนข่าว และไม่ไล่ราคาในกลางกรอบ",
        "PRE_T15": "Action: ลดการเปิดสถานะใหม่กลางทาง; เตรียมจุด trigger แต่รอ price reaction",
        "LOCK": "Action: NEWS LOCK — รอ Actual/price response ก่อนเพิ่มขนาดหรือเปลี่ยน thesis",
        "RELEASE": "Action: อย่า trade headline โดยตรง; ดู M5 + IV + Gamma ว่าราคายืนยันข่าวหรือไม่",
        "POST_T5": "Action: เพิ่มน้ำหนักได้ต่อเมื่อราคาและระดับสำคัญยืนยัน reaction เดียวกัน",
        "POST_T30": "Action: ถ้า reaction ยังถูกดึงกลับ ให้ลด conviction; ถ้ายืนเหนือ/ใต้ node ได้ค่อยใช้แผนเดิม",
        "BREAKING": "Action: ห้ามเปลี่ยน bias จาก headline เดียว; รอ price/IV/liquidity confirmation",
    }.get(str(phase), "Action: ใช้ข่าวเป็น context และให้ price confirmation คุม execution")


def _macro_release_lines(action: dict[str, Any]) -> list[str]:
    macro = _macro_causality(action)
    if not macro:
        return []
    surprise = macro.get("surprise") or {}
    policy = macro.get("policy") or {}
    gold = macro.get("gold") or {}
    direction = _economic_label(surprise.get("direction"))
    strength = _clean(surprise.get("strength"), "UNKNOWN")
    policy_bias = _macro_label(policy.get("bias"))
    gold_bias = _gold_label(gold.get("fundamental_bias"))
    actual = _num(surprise.get("actual"))
    forecast = _num(surprise.get("forecast"))
    previous = _num(surprise.get("previous"))
    delta_text = "ยังคำนวณ surprise ไม่ได้"
    if actual is not None and forecast is not None:
        delta_text = f"{actual - forecast:+,.2f} จากคาด"
        if previous is not None:
            delta_text += f" | เทียบ Previous {actual - previous:+,.2f}"
    transmission = _clean(macro.get("transmission"), "ยังไม่มี transmission ที่ยืนยันได้")
    return [
        f"ตีความข่าว: {direction} | ความแรง {strength} | Surprise {delta_text}",
        f"Policy path: {policy_bias} | Gold: {gold_bias}",
        f"เหตุผล: {transmission}",
        "หมายเหตุ: macro เป็นสมมติฐาน; สิ่งที่ยืนยันจริงต้องมาจากราคา/IV/flow หลังข่าว",
    ]


def _macro_reaction_lines(action: dict[str, Any], snapshot: dict[str, Any]) -> list[str]:
    macro = _macro_causality(action)
    if not macro:
        return []
    reaction = macro.get("market_reaction") or {}
    policy = macro.get("policy") or {}
    gold = macro.get("gold") or {}
    risk = _clean(reaction.get("reversal_risk"), "LOW").upper()
    post5 = reaction.get("post_5m_return")
    post30 = reaction.get("post_30m_return")
    lines = [
        f"Macro path: {_macro_label(policy.get('bias'))} → {_gold_label(gold.get('fundamental_bias'))}",
    ]
    if post5 is not None:
        lines.append(f"T+5 response {_show(float(post5) * 100, 2)}%")
    if post30 is not None:
        lines.append(f"T+30 response {_show(float(post30) * 100, 2)}%")
    if risk == "CONFIRMED":
        lines.append("⚠️ First move กับ later move เปลี่ยนทิศกันชัด: ให้น้ำหนักกับ path ที่ยืนได้จริงมากกว่าแท่งแรก")
    elif risk == "HIGH":
        lines.append("⚠️ แรงแรกสวน macro path: ระวัง liquidity/positioning หลอกทาง")
    lines.append(_news_decision_line(snapshot, gold.get("fundamental_bias"), str(action.get("event_phase") or "")))
    return lines

def format_news_event_alert(action: dict[str, Any], parsed: dict[str, Any]) -> str:
    phase = str(action.get("event_phase") or "NEWS").upper()
    title = _phase_title(phase)
    headline = _clean(action.get("headline"))
    source = _clean(action.get("source"))
    event_time = _clean(action.get("event_time"))
    priority = _clean(action.get("event_priority"))
    gold_bias = _gold_bias_text(action.get("gold_bias"))
    why = _clean(action.get("why_it_matters"))
    snap = _market_snapshot(parsed)

    news_score = _num(action.get("news_score"))
    novelty = _clean(action.get("novelty"), "UNKNOWN")
    parts = [
        f"<b>{title}</b>",
        f"<b>{headline}</b>",
        f"Impact {priority} | Source {source}"
        + (f" | Score {news_score:.0f}" if news_score is not None else "")
        + f" | Novelty {novelty}",
    ]

    if event_time != "—":
        parts.append(f"Event time {_thai_event_time(event_time)}")
    minutes = _num(action.get("minutes_to_event"))
    if minutes is not None:
        if minutes > 0.5:
            clock = f"T-{minutes:.0f}"
        elif minutes < -0.5:
            clock = f"T+{abs(minutes):.0f}"
        else:
            clock = "T"
        parts.append(f"Clock {clock}")

    if phase in {"PRE_T90", "PRE_T15", "LOCK"}:
        parts.append(_numeric_surprise(action))
        parts.append(
            f"ตลาดตอนนี้ CFD {_show(snap['cfd'])} | IV {_show(snap['iv'])}% | "
            f"Net GEX {_show(snap['net_gex'] / 1_000_000, 2) if snap['net_gex'] is not None else '—'}M"
        )
        parts.append(
            f"Option Walls: Put {_show(snap['put_wall'])} | Call {_show(snap['call_wall'])} | "
            f"Reaction boundaries: S {_show(snap['support'])} / R {_show(snap['resistance'])}"
        )
        if phase == "PRE_T90":
            parts.append(
                f"ก่อนข่าวยังให้น้ำหนักที่การจัดตำแหน่งมากกว่าการไล่ทิศทาง; "
                f"Gold channel ของข่าวนี้ = {gold_bias} และ {why}"
            )
        elif phase == "PRE_T15":
            parts.append(
                f"เข้าสู่ช่วง volatility risk สูง: ลดการเปิดสถานะใหม่กลางทาง, "
                f"จับตาแนวรับ {_show(snap['support'])}–แนวต้าน {_show(snap['resistance'])} และอย่าใช้ headline เป็น entry โดยลำพัง"
            )
        else:
            parts.append(
                "เข้าสู่ NEWS LOCK: งดไล่ราคา/เพิ่มขนาดก่อนเห็น Actual และ price response; "
                "จุดสำคัญคือดูว่าราคาจะ reject, accept หรือ squeeze หลังข่าว"
            )
    elif phase == "BREAKING":
        parts.append(_numeric_surprise(action))
        parts.append(
            f"ข่าวนี้เพิ่งเข้าระบบจาก {source}; Gold channel = {gold_bias}. "
            f"ตอนนี้ CFD {_show(snap['cfd'])} | Net GEX {_show(snap['net_gex'] / 1_000_000, 2) if snap['net_gex'] is not None else '—'}M"
        )
        active = ((parsed.get("raw_series") or {}).get("active_trade_state") or {})
        active_status = str(active.get("status") or "").upper()
        if active_status in {"RUNNING", "TP1_SECURED", "TRAILING"}:
            parts.append(
                f"⚠️ มีออเดอร์ RUNNING: {str(active.get('order_type') or 'PENDING').replace('_', ' ')} "
                f"Entry {_show(active.get('entry'))} · ราคาปัจจุบัน {_show(snap['cfd'])} · "
                f"ห้ามสร้างแผนใหม่ทับออเดอร์เดิม"
            )
        parts.append(
            "อย่าเปลี่ยน bias จาก headline อย่างเดียว — ให้ดู reaction ของราคา, IV และ liquidity node พร้อมกัน"
        )
    elif phase == "RELEASE":
        parts.append(_numeric_surprise(action))
        parts.append(f"Gold channel ตาม evidence ก่อนข่าว = {gold_bias}")
        parts.append(
            f"Reaction ตอนนี้: {_reaction(snap)} | CFD {_show(snap['cfd'])} | IV {_show(snap['iv'])}%"
        )
        parts.append(
            f"Gamma: Net GEX {_show(snap['net_gex'] / 1_000_000, 2) if snap['net_gex'] is not None else '—'}M | "
            f"1H change {_show(snap['gex_change_1h'] / 1_000_000, 2) if snap['gex_change_1h'] is not None else '—'}M"
        )
        parts.append(_gamma_volatility_line(snap))
        parts.append(_oi_read_line(snap))
        parts.append(_news_decision_line(snap, (action.get("macro_causality") or {}).get("gold", {}).get("fundamental_bias") or action.get("gold_bias"), phase))
        parts.append(
            f"Option Walls: Put {_show(snap['put_wall'])} | Call {_show(snap['call_wall'])} | "
            f"Reaction boundaries: S {_show(snap['support'])} / R {_show(snap['resistance'])}"
        )
        parts.extend(_macro_release_lines(action))
    elif phase in {"POST_T5", "POST_T30"}:
        parts.append(_numeric_surprise(action))
        parts.append(
            f"Price response: {_reaction(snap)} | Structural {snap['structural']}"
        )
        parts.extend(_macro_reaction_lines(action, snap))
        walls_collide = (
            snap["put_wall"] is not None
            and snap["call_wall"] is not None
            and abs(snap["put_wall"] - snap["call_wall"]) < 1e-9
        )
        wall_label = (
            f"Wall Cluster {_show(snap['put_wall'])} (Option Walls ชนกัน)"
            if walls_collide
            else f"Put {_show(snap['put_wall'])} / Call {_show(snap['call_wall'])}"
        )
        parts.append(
            f"CFD {_show(snap['cfd'])} | IV {_show(snap['iv'])}% | "
            f"Option Walls: {wall_label} | "
            f"Reaction boundaries: S {_show(snap['support'])} / R {_show(snap['resistance'])}"
        )
        if snap["cfd"] is not None and snap["resistance"] is not None and snap["cfd"] > snap["resistance"]:
            location = "ราคายอมรับเหนือ reaction resistance"
        elif snap["cfd"] is not None and snap["support"] is not None and snap["cfd"] < snap["support"]:
            location = "ราคายอมรับใต้ reaction support"
        elif walls_collide:
            location = "ราคาอยู่เหนือ/ใต้ Wall Cluster แต่ไม่ใช้ cluster เดียวกันเป็นทั้งแนวรับและแนวต้าน"
            if snap["cfd"] is not None and snap["put_wall"] is not None:
                location = (
                    "ราคายืนเหนือ Wall Cluster"
                    if snap["cfd"] > snap["put_wall"]
                    else "ราคายืนใต้ Wall Cluster"
                    if snap["cfd"] < snap["put_wall"]
                    else "ราคาอยู่ที่ Wall Cluster"
                )
        else:
            location = "ราคายังอยู่ระหว่าง reaction boundaries"
        parts.append(f"{location}; ข่าวมีผลต่อราคาแล้ว แต่ thesis ต้องตาม reaction ที่เกิดขึ้นจริง")
        parts.append(_gamma_volatility_line(snap))
        parts.append(_oi_read_line(snap))

    parts.append(_action_line(phase))
    return "\n\n".join(parts)
