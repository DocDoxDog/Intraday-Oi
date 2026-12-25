"""Fund-trader-friend voice for the market analysis card (Telegram + Discord).

Reads positioning *intent* from dOI + IV + location + trend and commits to a
bias with one invalidation level. Commentary only: it never creates, changes or
authorises an order (the trade card keeps that job).

The intent read is a heuristic. OI does not identify the aggressor.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any

from src.bias_journal import review_lines

NEAR = 60.0          # strikes within this distance of spot are "in play"
IV_MOVE = 0.15       # IV points that count as a real move
MIN_FLOW = 10.0      # contracts; smaller changes are noise, not intent
TF_WEIGHT = {"h4": 1.0, "h1": 1.0, "m15": 0.5}


def _n(v: Any) -> float | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _p(v: float) -> str:
    return f"{v:,.0f}" if abs(v - round(v)) < 0.05 else f"{v:,.2f}"


def _when(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _news(parsed: dict[str, Any]) -> list[str]:
    """Top headlines from the last 24h (not "today": US news lands before dawn in ICT)."""
    raw = parsed.get("raw_series") or {}
    now = _when(parsed.get("observed_at") or parsed.get("retrieved_at")) or datetime.now(timezone.utc)
    event = raw.get("news_event") or {}
    rows = list(event.get("customer_card_alert_actions") or event.get("alert_actions") or [])
    rows += list(parsed.get("news_context") or raw.get("news_context") or [])
    rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
    picked: dict[str, tuple[int, float, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        headline = str(row.get("headline") or row.get("title") or "").strip()
        impact = str(row.get("impact_tier") or row.get("impact") or row.get("event_priority") or row.get("severity") or "").upper()
        if not headline or impact not in rank or str(row.get("freshness") or "").upper() in {"STALE", "EXPIRED"}:
            continue
        # Scheduled events use event time; headlines use publication time.
        when = _when(row.get("event_time") or row.get("scheduled_at_utc") or row.get("published_at") or row.get("published_at_utc"))
        if when and not timedelta(hours=-24) <= now - when <= timedelta(hours=24):
            continue
        line = f"• [{impact}] {headline}"
        for label, key in (("จริง", "actual"), ("คาด", "forecast"), ("ก่อน", "previous")):
            value = row.get(key)
            if value in (None, "") and isinstance(row.get("calendar"), dict):
                value = row["calendar"].get(key)
            if value not in (None, ""):
                line += f" · {label} {value}"
        bias = str(row.get("gold_bias") or "").upper()
        if "BULL" in bias or "POSITIVE" in bias or "SUPPORT" in bias:
            line += " → หนุนทอง"
        elif "BEAR" in bias or "NEGATIVE" in bias:
            line += " → กดทอง"
        key = str(row.get("canonical_event_id") or row.get("event_key") or row.get("external_id") or headline).casefold()
        picked.setdefault(key, (rank[impact], -(when or now).timestamp(), line))
    return [line for _, _, line in sorted(picked.values())[:3]]


def render_news(decision: Any) -> str:
    inputs = decision.voice or {}
    status = str(inputs.get("news_status") or "UNKNOWN").upper()
    pipeline_status = str(inputs.get("news_pipeline_status") or "OK").upper()
    if inputs.get("news"):
        body = "\n".join(escape(x, quote=False) for x in inputs["news"])
        if status in {"PARTIAL", "FAILED", "UNKNOWN"} or pipeline_status != "OK":
            body += "\n⚠️ ข่าวที่แสดงเป็นข้อมูลบางส่วน: มี feed หรือขั้นตอนประมวลผลขัดข้อง"
    elif inputs.get("news_failed") or status in {"PARTIAL", "FAILED", "UNKNOWN"} or pipeline_status == "FAILED":
        body = "⚠️ รอบนี้ยืนยันไม่ได้ว่าไม่มีข่าว: ฟีดข่าวหรือขั้นตอนประมวลผลขัดข้อง/ข้อมูลไม่ครบ"
    elif status == "NO_NEWS":
        body = "ไม่พบข่าวหรือเหตุการณ์ USD/Gold ที่ผ่านเกณฑ์ใน 24 ชม. (ตรวจ feed สำเร็จแล้ว)"
    else:
        body = "ไม่พบข่าวแรงใน 24 ชม. จาก feed ที่ตรวจสอบได้"
    return "📰 <b>ข่าว</b>\n" + body


ROUTES = (
    ("long_support", "BUY", "ย่อลงมารับที่"),
    ("long_reclaim", "BUY", "กลับขึ้นไปยืนเหนือ"),
    ("short_rejection", "SELL", "เด้งขึ้นไปโดนปฏิเสธที่"),
    ("short_breakdown", "SELL", "หลุดลงไปต่ำกว่า"),
)


def playbook_routes(execution: dict[str, Any]) -> list[dict[str, Any]]:
    """The engine's conditional routes that have source-derived levels."""
    out = []
    for key, side, verb in ROUTES:
        route = execution.get(key)
        if not isinstance(route, dict) or route.get("enabled") is False:
            continue
        entry = _n(route.get("trigger") if route.get("trigger") is not None else route.get("entry_reference"))
        stop = _n(route.get("stop"))
        sign = 1 if side == "BUY" else -1
        if entry is None or stop is None or (entry - stop) * sign <= 0:
            continue
        targets = [n for n in (_n(x) for x in route.get("targets") or []) if n is not None and (n - entry) * sign > 0]
        out.append({"side": side, "verb": verb, "entry": entry, "stop": stop, "targets": targets[:3]})
    return out


def render_playbook(decision: Any) -> str:
    quality = str((decision.price_reference or {}).get("quality_status") or "FRESH").upper()
    routes = (decision.voice or {}).get("routes") or []
    if decision.data_truth != "FRESH" or quality != "FRESH" or not routes or (decision.voice or {}).get("block"):
        return ""
    lines = ["🗺 <b>ฉากที่รออยู่</b> (ยังไม่ใช่คำสั่ง ต้องเกิดเงื่อนไขก่อน)"]
    for r in routes:
        side = "ซื้อ" if r["side"] == "BUY" else "ขาย"
        line = f"• ถ้า{r['verb']} {_p(r['entry'])} → มอง{side} ผิดที่ {_p(r['stop'])}"
        if r["targets"]:
            line += " เป้า " + " / ".join(_p(t) for t in r["targets"])
        else:
            line += " ยังไม่มีเป้าจากโครงสร้าง"
        lines.append(line)
    return "\n".join(lines)


def voice_inputs(parsed: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    cfd, fut = _n(parsed.get("cfd_price")), _n(parsed.get("future_price"))
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}
    flows: list[tuple[str, float, float]] = []
    for row in raw.get("oi_positioning_rows") or raw.get("strike_rows") or []:
        if not isinstance(row, dict) or cfd is None or fut is None:
            continue
        strike = _n(row.get("strike"))
        if strike is None:
            continue
        level = strike - fut + cfd
        if abs(level - cfd) > NEAR:
            continue
        for side, key in (("CALL", "oiCallChange"), ("PUT", "oiPutChange")):
            delta = _n(row.get(key))
            if delta and abs(delta) >= MIN_FLOW:
                flows.append((side, level, delta))
    flows.sort(key=lambda f: abs(f[2]), reverse=True)
    return {
        "trends": {tf: str((technical.get(tf) or {}).get("trend") or "").lower() for tf in TF_WEIGHT},
        "iv_change": _n((state.get("volatility") or {}).get("iv_change_1h")),
        "flows": flows[:4],
        "journal": raw.get("desk_journal"),
        "news": _news(parsed),
        "news_status": str((raw.get("news_source_health") or {}).get("status") or "UNKNOWN").upper(),
        "news_pipeline_status": str((raw.get("news_source_health") or {}).get("pipeline_status") or "OK").upper(),
        "news_failed": (str((raw.get("news_source_health") or {}).get("status") or "").upper() == "FAILED" or str((raw.get("news_source_health") or {}).get("pipeline_status") or "").upper() == "FAILED"),
    }


def _read_flow(side: str, level: float, delta: float, spot: float, iv_change: float | None) -> tuple[float, str]:
    """Return (bias points, what the money is most likely doing)."""
    up = iv_change is not None and iv_change >= IV_MOVE
    down = iv_change is not None and iv_change <= -IV_MOVE
    at = f"{_p(level)}"
    above = level >= spot
    if side == "CALL" and delta > 0:
        if not above:
            return 0.5, f"Call เพิ่มที่ {at} ใต้ราคา มีคนตามฝั่งขึ้น เดิมพันว่าโซนนี้ยืนได้"
        if up:
            return 1.0, f"Call เข้าที่ {at} พร้อม IV ดีด กลิ่นคนยอมจ่ายแพงซื้อลุ้นทะลุ"
        if down:
            return -1.0, f"Call พอกที่ {at} แต่ IV ยุบ ผมอ่านว่าขาใหญ่ขายเพดาน ไม่เชื่อว่าจะไปไกลกว่านี้"
        return -0.5, f"Call กองเพิ่มที่ {at} IV นิ่ง น้ำหนักไปทางคนวางเพดานมากกว่าไล่ซื้อ"
    if side == "PUT" and delta > 0:
        if above:
            return -0.5, f"Put เพิ่มที่ {at} เหนือราคา มีคนกันหรือตามฝั่งลง"
        if up:
            return -1.0, f"Put เข้าที่ {at} พร้อม IV ดีด นี่คือเงินกลัว รีบซื้อประกันกันร่วง"
        if down:
            return 1.0, f"Put พอกที่ {at} แต่ IV ยุบ ผมอ่านว่ามีคนขาย Put รับของ กล้าปูพื้นตรงนี้"
        return 0.5, f"Put กองเพิ่มที่ {at} IV นิ่ง ดูเป็นการปูพื้นมากกว่าแตกตื่น"
    if side == "CALL":
        if above:
            return 0.5, f"Call ถูกถอนที่ {at} เพดานบางลง"
        return -0.5, f"Call ถูกถอนที่ {at} คนถือฝั่งขึ้นเริ่มเก็บของออก"
    if above:
        return 0.5, f"Put ถูกถอนที่ {at} คนถือฝั่งลงเริ่มยอมออก"
    return -0.5, f"Put ถูกถอนที่ {at} พื้นบางลง"


def read_bias(decision: Any) -> dict[str, Any]:
    spot = _n(decision.telemetry.get("cfd"))
    inputs = decision.voice or {}
    iv_change = inputs.get("iv_change")
    score, reads = 0.0, []

    flows = inputs.get("flows") or []
    biggest = max((abs(f[2]) for f in flows), default=0.0)
    for side, level, delta in flows:
        if spot is None:
            break
        points, text = _read_flow(side, level, delta, spot, iv_change)
        score += points * 2 * abs(delta) / biggest if points else 0.0
        reads.append(f"{text} ({delta:+,.0f})")
    if flows:
        score /= max(1.0, sum(abs(f[2]) for f in flows) / biggest)

    for tf, trend in (inputs.get("trends") or {}).items():
        score += TF_WEIGHT.get(tf, 0) * {"bullish": 1, "bearish": -1}.get(trend, 0)

    side = "UP" if score >= 1 else "DOWN" if score <= -1 else "BOTH"
    conviction = "มั่นใจ" if abs(score) >= 3 else "ค่อนข้างเอียง" if abs(score) >= 2 else "เอียงบาง ๆ"
    return {"side": side, "score": round(score, 2), "conviction": conviction, "reads": reads[:3]}


def call_levels(decision: Any) -> dict[str, Any] | None:
    """The gradeable form of the current view, or None when there is no call."""
    spot = _n(decision.telemetry.get("cfd"))
    if spot is None or decision.data_truth != "FRESH":
        return None
    bias = read_bias(decision)
    if bias["side"] == "BOTH":
        return None
    low = _n(decision.price_structure.get("range_low"))
    high = _n(decision.price_structure.get("range_high"))
    sign = 1 if bias["side"] == "UP" else -1
    target, line = (high, low) if sign > 0 else (low, high)
    if target is not None and (target - spot) * sign <= 0:
        target = None
    if line is not None and (spot - line) * sign <= 0:
        line = None
    return {"side": bias["side"], "price": spot, "target": target, "invalidation": line, "score": bias["score"]}


def render_stale_snapshot_context(decision: Any) -> list[str]:
    """Explain the last available market context without presenting it as live."""
    spot = _n(decision.telemetry.get("cfd"))
    low = _n(decision.price_structure.get("range_low"))
    high = _n(decision.price_structure.get("range_high"))
    options = decision.options or {}
    bias = read_bias(decision)
    lines = [
        "<b>บริบทจาก snapshot รอบนี้ — ไม่ใช่ราคาสด</b>",
        f"คุณภาพข้อมูล {decision.data_truth}; งดใช้เป็นราคาเข้าเทรด",
    ]

    if spot is not None:
        lines.append(f"CFD-equivalent ล่าสุดใน snapshot: {_p(spot)} (ไม่ใช่ราคา Spot สำหรับส่งคำสั่ง)")
    if low is not None and high is not None:
        if low < high and spot is not None and low <= spot <= high:
            location = "ครึ่งบน" if spot >= (low + high) / 2 else "ครึ่งล่าง"
            lines.append(
                f"กรอบ snapshot {_p(low)}–{_p(high)}; ราคาที่บันทึกอยู่{location}ของกรอบ "
                f"ห่างขอบบน {_p(high - spot)} จุด / ขอบล่าง {_p(spot - low)} จุด"
            )
            lines.append("กรอบนี้เป็นโครงสร้างจาก snapshot เท่านั้น ยังยืนยันการเบรกหรือการยืนราคาไม่ได้")
        elif low < high and spot is not None:
            edge = "เหนือขอบบน" if spot > high else "ใต้ขอบล่าง"
            lines.append(
                f"ราคาที่บันทึกใน snapshot อยู่{edge} {_p(low)}–{_p(high)}; ยังยืนยัน breakout ไม่ได้"
            )
        elif low < high:
            lines.append(f"กรอบ snapshot ที่มีอยู่: {_p(low)}–{_p(high)}; ตำแหน่งราคาปัจจุบันยังยืนยันไม่ได้")

    side_text = {
        "UP": "เอนขึ้น",
        "DOWN": "เอนลง",
        "BOTH": "ยังสองทาง / ยังไม่มีฝั่งนำชัด",
    }.get(bias["side"], "ยังสรุปทิศทางไม่ได้")
    lines.append(
        f"อ่านจาก trend/OI/IV ใน snapshot: {side_text}; ไม่ใช่สัญญาณสด"
    )
    if bias["reads"]:
        lines.append("<b>หลักฐาน OI/IV ใน snapshot</b>")
        lines.extend(f"• {read}" for read in bias["reads"])
    else:
        lines.append("snapshot นี้ไม่มี OI flow ใกล้ราคาที่เด่นพอ; น้ำหนักจึงมาจากแนวโน้มที่บันทึกไว้เท่านั้น")

    flip = _n(options.get("gamma_flip"))
    if flip is not None:
        if spot is None:
            lines.append(f"Gamma Flip ใน snapshot: {_p(flip)}; เทียบกับราคาที่ตรวจสอบได้ตอนนี้ไม่ได้")
        else:
            relation = "เหนือ" if spot >= flip else "ใต้"
            lines.append(f"ราคาที่บันทึกอยู่{relation} Gamma Flip {_p(flip)} (ระดับอ้างอิงจาก snapshot)")
    walls = [
        f"Put Wall {_p(value)}" for value in [_n(options.get("put_wall"))] if value is not None
    ] + [
        f"Call Wall {_p(value)}" for value in [_n(options.get("call_wall"))] if value is not None
    ]
    if walls:
        lines.append("ระดับ OI ที่ต้องตรวจซ้ำเมื่อได้ quote ใหม่: " + " / ".join(walls))

    lines.append(
        "⛔ สรุปการใช้งาน: ใช้ได้เฉพาะบริบท snapshot; งดเปิดสถานะใหม่และไม่สร้างระดับสั่งซื้อขาย "
        "จนกว่าราคาใหม่จะผ่าน freshness gate"
    )
    return lines


def render_desk_note(decision: Any) -> str:
    spot = _n(decision.telemetry.get("cfd"))
    low = _n(decision.price_structure.get("range_low"))
    high = _n(decision.price_structure.get("range_high"))
    o = decision.options
    flip = _n(o.get("gamma_flip"))
    head = f"🧠 <b>XAUUSD · เพื่อนโต๊ะเทรดเล่าให้ฟัง {decision.as_of_ict} น.</b>"
    if decision.data_truth != "FRESH":
        return "\n\n".join([head, *render_stale_snapshot_context(decision)])
    if spot is None:
        return f"{head}\n\nรอบนี้ราคาไม่เข้า ผมไม่เดาให้ รอดาต้ารอบหน้า"

    price_line = f"ตอนนี้ {_p(spot)}"
    if low is not None and high is not None:
        price_line += f" กรอบ {_p(low)}–{_p(high)}"
    blocks = [head]

    bias = read_bias(decision)
    side = bias["side"]
    if side == "UP":
        call = f"<b>ผมอยู่ฝั่งขึ้น</b> ({bias['conviction']})"
        line, wrong = low, "หลุด"
        target = high
        crowd = "คนที่รีบสวนขายตรงนี้คือคนที่เสี่ยงโดนบีบ"
    elif side == "DOWN":
        call = f"<b>ผมอยู่ฝั่งลง</b> ({bias['conviction']})"
        line, wrong = high, "ยืนเหนือ"
        target = low
        crowd = "คนที่รีบช้อนซื้อตรงนี้คือคนที่เสี่ยงติดดอย"
    else:
        call = "<b>เกมนี้ยังดึงกันสองฝั่ง</b> ใครรีบก่อนโดนก่อน"
        line = wrong = target = None
        crowd = "ผมรอดูขอบโดนกวาดแล้วเด้งกลับ ค่อยตามฝั่งที่ชนะ"
    # A target or invalidation already behind price is meaningless.
    sign = 1 if side == "UP" else -1
    if target is not None and (target - spot) * sign <= 0:
        target = None
    if line is not None and (spot - line) * sign <= 0:
        line = None
    blocks.append(f"{call}\n{price_line}")
    blocked = str((decision.voice or {}).get("block") or "")
    if blocked:
        why = {"DATA_FEED_SUSPECT": "ฟีดราคาน่าสงสัย",
               "HIGH_IMPACT_EVENT_WITHIN_30M": "ข่าวแรงกำลังจะออกใน 30 นาที"}.get(blocked, "เป้าแรกไม่คุ้มความเสี่ยง")
        blocks.append(f"⛔ พักการเข้าไม้: {why}")
    history = review_lines(inputs_journal, side) if (inputs_journal := (decision.voice or {}).get("journal")) else []
    if history:
        blocks.append("\n".join(history))

    if bias["reads"]:
        blocks.append("<b>เงินกำลังทำอะไร</b>\n" + "\n".join(f"• {r}" for r in bias["reads"]))
    else:
        blocks.append("รอบนี้ไม่มีก้อน OI ใหม่ใกล้ราคา ผมอ่านจากเทรนด์กับตำแหน่งราคาเป็นหลัก")

    mind = [crowd]
    if flip is not None:
        mind.append(
            f"ราคาใต้ Gamma Flip {_p(flip)} ถ้าขยับจะวิ่งแรงกว่าปกติ" if spot < flip
            else f"ราคาเหนือ Gamma Flip {_p(flip)} จังหวะทะลุมักโดนดึงกลับ"
        )
    walls = [f"{name} Wall {_p(_n(o.get(key)))}" for name, key in (("Put", "put_wall"), ("Call", "call_wall")) if _n(o.get(key)) is not None]
    put_wall, call_wall = _n(o.get("put_wall")), _n(o.get("call_wall"))
    if put_wall is not None and put_wall == call_wall:
        mind.append(f"Call กับ Put กองทับกันที่ {_p(call_wall)} ตรงนั้นเป็นจุดดูดราคา ระวังโดนสับไปมา")
    elif walls:
        mind.append("กำแพงที่คนเฝ้า: " + " / ".join(walls))
    blocks.append("<b>จิตวิทยาตลาด</b>\n" + "\n".join(f"• {m}" for m in mind))

    plan = []
    if target is not None:
        plan.append(f"เป้าที่ผมมอง: {_p(target)}")
    if line is not None:
        plan.append(f"ผมผิดถ้าราคา{wrong} {_p(line)} แล้วอยู่ได้ ถึงตอนนั้นกลับความคิดทันที")
    elif side == "BOTH" and low is not None and high is not None:
        plan.append(f"ขอบที่ตัดสินเกม: บน {_p(high)} ล่าง {_p(low)}")
    if decision.action not in ("BUY", "SELL"):
        plan.append("นี่คือมุมมอง ยังไม่ใช่ใบสั่ง ระบบยังไม่ออกตั๋วเข้า")
    elif (decision.action, side) in (("BUY", "DOWN"), ("SELL", "UP")):
        plan.append("มุมผมสวนกับแผนระบบรอบนี้ ระวังเป็นพิเศษ")
    if plan:
        blocks.append("\n".join(plan))

    blocks.append("<i>อ่านเจตนาจาก OI/IV เป็นการตีความ ไม่เห็นตัวคนซื้อขายจริง</i>")
    return "\n\n".join(blocks)
