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
        "POTENTIALLY_POSITIVE": "มีแรงหนุนทอง",
        "POSITIVE": "มีแรงหนุนทอง",
        "NEUTRAL": "ยังไม่ชี้ทางทองชัด",
    }.get(raw, _clean(value, "ยังไม่ชี้ทางทองชัด"))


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
    direction = _clean(surprise.get("direction"), "UNKNOWN")
    strength = _clean(surprise.get("strength"), "UNKNOWN")
    policy_bias = _clean(policy.get("bias"), "UNKNOWN")
    gold_bias = _clean(gold.get("fundamental_bias"), "UNKNOWN")
    transmission = _clean(macro.get("transmission"), "—")
    return [
        f"Macro read: surprise={direction} | strength={strength} | "
        f"Fed pressure={policy_bias} | Gold fundamental={gold_bias}",
        f"เหตุผล: {transmission}",
    ]


def _macro_reaction_lines(action: dict[str, Any]) -> list[str]:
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
        f"Macro thesis: Fed pressure {_clean(policy.get('bias'))} → Gold {_clean(gold.get('fundamental_bias'))}",
    ]
    if post5 is not None:
        lines.append(f"T+5 response {_show(float(post5) * 100, 2)}%")
    if post30 is not None:
        lines.append(f"T+30 response {_show(float(post30) * 100, 2)}%")
    if risk == "CONFIRMED":
        lines.append("⚠️ Reversal confirmed: first impulse กับ path ถัดมาสวนกัน ต้องให้น้ำหนักกับ policy path + price acceptance มากกว่าแท่งแรก")
    elif risk == "HIGH":
        lines.append("⚠️ Reversal risk สูง: แรงแรกสวน macro thesis มีโอกาสเป็น liquidity/positioning มากกว่าทิศทางพื้นฐาน")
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
            f"ข่าวนี้เพิ่งเข้าระบบ; Gold channel = {gold_bias}. "
            f"ตอนนี้ CFD {_show(snap['cfd'])} | Net GEX {_show(snap['net_gex'] / 1_000_000, 2) if snap['net_gex'] is not None else '—'}M"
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
        parts.extend(_macro_reaction_lines(action))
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
        parts.append(
            f"{location}; ข่าวมีผลต่อราคาแล้ว แต่ thesis จะให้น้ำหนักต่อเมื่อ reaction อยู่เหนือ/ใต้ node และไม่ถูกดูดกลับ"
        )

    parts.append(_action_line(phase))
    return "\n\n".join(parts)
