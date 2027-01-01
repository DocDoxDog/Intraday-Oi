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

from src.analyst_read import build_analyst_read, story_lines, watch_lines
from src.auction import build_auction_context

from src.bias_journal import review_lines
from src.customer_news import format_customer_news_lines, select_customer_news

NEAR = 60.0          # strikes within this distance of spot are "in play"
IV_MOVE = 0.15       # IV points that count as a real move
MIN_FLOW = 10.0      # contracts; smaller changes are noise, not intent
TF_WEIGHT = {"h4": 1.25, "h1": 1.0, "m15": 0.5, "m5": 0.25}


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
    """Compatibility wrapper around the shared customer-news selector."""
    return format_customer_news_lines(select_customer_news(parsed), limit=3)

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
        risk = abs(r["entry"] - r["stop"])
        line = f"• ถ้า{r['verb']} {_p(r['entry'])} → มอง{side} ผิดที่ {_p(r['stop'])} (เสี่ยง {risk:,.1f} จุด)"
        if r["targets"]:
            line += " เป้า " + " / ".join(f"{_p(t)} = {abs(t - r['entry']) / risk:.1f}R" for t in r["targets"])
            if abs(r["targets"][0] - r["entry"]) < risk:
                line += " ⚠️ เป้าแรกใกล้กว่าระยะเสี่ยง"
        else:
            line += " ยังไม่มีเป้าจากโครงสร้าง"
        lines.append(line)
    return "\n".join(lines)


def read_with_options(
    parsed: dict[str, Any], voice: dict[str, Any], *,
    call_wall: float | None, put_wall: float | None, gamma_flip: float | None,
) -> dict[str, Any]:
    """One level map: options walls and auction POC merged with price levels."""
    auction = voice.get("auction") or {}
    poc = auction.get("poc") if str(auction.get("status") or "").upper() == "VALID" else None
    if (parsed.get("price_conversion") or {}).get("basis_aligned") is not True:
        gamma_flip = None
    return build_analyst_read(parsed, extra_levels=[
        ("Call Wall", call_wall), ("Put Wall", put_wall), ("Gamma Flip", gamma_flip), ("POC", poc),
    ])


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

    # Reuse the canonical M15 auction state built by market_state. The
    # fallback is for isolated render/unit-test contexts only; it follows the
    # same completed-bar and Twelve Data time coordinate rules.
    auction_state = (state.get("auction") or {}).get("intraday_tpo") or {}
    auction = dict(auction_state) if isinstance(auction_state, dict) else {}
    if str(auction.get("status") or "").upper() != "VALID":
        technical_context = parsed.get("technical_context") or {}
        ohlcv = technical_context.get("ohlcv") or {}
        m15 = ohlcv.get("m15") or ohlcv.get("M15") or []
        fallback = build_auction_context(
            m15,
            current_price=cfd,
            observed_at=parsed.get("observed_at") or parsed.get("retrieved_at"),
        ) if isinstance(m15, list) else {"status": "INSUFFICIENT", "reason": "M15_OHLC_UNAVAILABLE"}
        if fallback.get("status") == "VALID":
            auction = fallback

    gamma_liquidity = state.get("gamma_liquidity") or {}
    confluence = []
    if str(gamma_liquidity.get("status") or "").upper() == "VALID":
        confluence = [
            cluster for cluster in (gamma_liquidity.get("clusters") or [])
            if isinstance(cluster, dict) and int(cluster.get("domain_count") or 0) >= 2
        ]

    news = select_customer_news(parsed)
    psychology = raw.get("market_psychology") or state.get("psychology") or {}
    fresh_wall_events = [
        row for row in (psychology.get("fresh_wall_events") or [])
        if isinstance(row, dict) and row.get("fresh_for_intraday", True)
    ]
    return {
        "read": build_analyst_read(parsed),
        "trends": {tf: str((technical.get(tf) or {}).get("trend") or "").lower() for tf in TF_WEIGHT},
        "auction": {**auction, "confluence": confluence, "confluence_status": gamma_liquidity.get("status", "UNAVAILABLE")},
        "iv_change": _n((state.get("volatility") or {}).get("iv_change_1h")),
        "flows": flows[:4],
        "oi_is_daily_snapshot": not bool(raw.get("oi_intraday_tape_verified")),
        "price_journey": psychology.get("price_journey") or {},
        "fresh_wall_events": fresh_wall_events[-3:],
        "dealer": psychology.get("dealer") or {},
        "psychology_state": psychology.get("state") or "UNKNOWN",
        "journal": raw.get("desk_journal"),
        "news": format_customer_news_lines(news, limit=3),
        "news_failed": news["status"] == "FAILED" or news["pipeline_status"] == "FAILED",
        "news_status": news["status"],
        "news_pipeline_status": news["pipeline_status"],
    }

def _read_flow(side: str, level: float, delta: float, spot: float, iv_change: float | None) -> tuple[float, str]:
    """Describe reported OI changes without assigning an aggressor or direction."""
    label = "Call" if side == "CALL" else "Put"
    action = "เพิ่มขึ้น" if delta > 0 else "ลดลง"
    return 0.0, (
        f"Open Interest ฝั่ง {label} {action} {abs(delta):,.0f} สัญญา "
        f"บริเวณ {_p(level)}; ตัวเลขนี้บอกการเปลี่ยนแปลงของยอดคงค้าง "
        "แต่ไม่ได้ระบุว่าใครเป็นผู้ซื้อ ผู้ขาย หรือเปิดสถานะฝั่งใด"
    )


def read_bias(decision: Any) -> dict[str, Any]:
    """Set tactical bias from closed-bar trend and confirmed wall reactions."""
    inputs = decision.voice or {}
    score = 0.0
    evidence: list[str] = []
    trend_reads = {"bullish": "UP", "bearish": "DOWN"}
    trends = inputs.get("trends") or {}
    for tf in ("h4", "h1", "m15", "m5"):
        direction = trend_reads.get(str(trends.get(tf) or "").lower())
        if direction is None:
            continue
        weight = TF_WEIGHT.get(tf, 0.0)
        score += weight if direction == "UP" else -weight
        evidence.append(f"{tf.upper()} {trends.get(tf)}")

    wall_weights = {
        "ACCEPT_UP": (1.0, "M15 ยอมรับราคาด้านบนของ Wall"),
        "REJECT_UP": (-1.0, "M15 ถูกปฏิเสธที่ Wall ด้านบน"),
        "ACCEPT_DOWN": (-1.0, "M15 ยอมรับราคาด้านล่างของ Wall"),
        "REJECT_DOWN": (1.0, "M15 ปฏิเสธการหลุด Wall ด้านล่าง"),
    }
    events = inputs.get("fresh_wall_events") or []
    latest = events[-1] if events else {}
    reaction = str(latest.get("reaction") or "").upper()
    if reaction in wall_weights:
        points, description = wall_weights[reaction]
        score += points
        name = str(latest.get("wall") or "OPTIONS WALL").replace("_", " ").upper()
        level = _n(latest.get("level"))
        suffix = f" {name} {_p(level)}" if level is not None else f" {name}"
        evidence.append(description + suffix)

    reads: list[str] = []
    spot = _n(decision.telemetry.get("cfd"))
    for row in (inputs.get("flows") or [])[:3]:
        try:
            side, level, delta = row
            if spot is not None:
                _, description = _read_flow(str(side), float(level), float(delta), spot, inputs.get("iv_change"))
                reads.append(description)
        except (TypeError, ValueError):
            continue

    side = "UP" if score >= 1.0 else "DOWN" if score <= -1.0 else "BOTH"
    strength = abs(score)
    conviction = "สูง" if strength >= 2.5 else "ปานกลาง" if strength >= 1.5 else "จำกัด"
    return {
        "side": side,
        "score": round(score, 2),
        "conviction": conviction,
        "reads": reads,
        "evidence": evidence[:5],
        "latest_wall_reaction": reaction or "UNKNOWN",
    }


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
        f"อ่านจาก trend ใน snapshot: {side_text}; OI เป็นยอดคงค้างอ้างอิง ไม่ใช่ข้อมูล aggressor และไม่ใช่สัญญาณสด"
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


def _journey_line(journey: dict[str, Any], key: str, label: str) -> str:
    window = (journey.get("windows") or {}).get(key) or {}
    if str(window.get("status") or "").upper() != "VALID":
        return ""
    start, end = _n(window.get("start_price")), _n(window.get("end_price"))
    move = _n(window.get("move"))
    if start is None or end is None or move is None:
        return ""
    sign = "+" if move >= 0 else "−"
    age = _n(window.get("data_age_seconds"))
    age_note = f" · แท่งล่าสุด {age:.0f}s" if age is not None else ""
    return f"{label} {start:,.2f} → {end:,.2f} ({sign}{abs(move):,.2f}){age_note}"


def _price_path_paragraph(inputs: dict[str, Any]) -> str:
    journey = inputs.get("price_journey") or {}
    windows = journey.get("windows") or {}
    lines = [
        _journey_line(journey, "1h", "1 ชั่วโมง"),
        _journey_line(journey, "15m", "15 นาที"),
        _journey_line(journey, "5m", "5 นาที"),
        _journey_line(journey, "1m", "1 นาที"),
    ]
    lines = [line for line in lines if line]
    if not lines:
        return "ข้อมูล M1 สำหรับไล่เส้นทางราคายังไม่ครบหรือไม่สดพอ จึงใช้ M5/M15 ที่ปิดแท่งแล้วเป็นกรอบยืนยันแทน"
    detail = " · ".join(lines)
    note = (
        "คำนวณจากแท่ง XAU/USD ที่ปิดแล้ว ส่วนราคา CFD/Futures ปัจจุบันเป็น snapshot อีกชุดหนึ่ง "
        "จึงไม่หักลบข้ามฐานราคา"
    )
    micro = windows.get("1m") or {}
    expansion = _n(micro.get("range_expansion"))
    if micro.get("status") == "VALID" and expansion is not None and expansion >= 1.5:
        note += f"; Range ของแท่ง 1 นาทีล่าสุดกว้างกว่าค่ากลาง 20 แท่งก่อนหน้าราว {expansion:.1f} เท่า"
    return detail + ". " + note


def _wall_reaction_paragraph(inputs: dict[str, Any]) -> str:
    events = inputs.get("fresh_wall_events") or []
    if not events:
        return "ยังไม่มีปฏิกิริยาต่อ Call/Put Wall ในแท่ง M15 ที่ปิดแล้วและสดพอใช้ยืนยัน"
    event = events[-1]
    reaction = str(event.get("reaction") or "").upper()
    wall = str(event.get("wall") or "OPTIONS WALL").replace("_", " ")
    level = _n(event.get("level"))
    if level is None:
        return ""
    phrasing = {
        "ACCEPT_UP": f"แท่ง M15 ปิดและยอมรับเหนือ {wall} ที่ {_p(level)}",
        "REJECT_UP": f"ราคาทดสอบ {wall} ที่ {_p(level)} แล้วถูกปฏิเสธ ปิดกลับลงใต้ระดับ",
        "ACCEPT_DOWN": f"แท่ง M15 ปิดและยอมรับใต้ {wall} ที่ {_p(level)}",
        "REJECT_DOWN": f"ราคาทดสอบต่ำกว่า {wall} ที่ {_p(level)} แต่ถูกดึงกลับมายืนเหนือระดับ",
        "CROSS_UP": f"ราคาเคลื่อนผ่าน Gamma Flip ที่ {_p(level)} ขึ้นด้านบน",
        "CROSS_DOWN": f"ราคาเคลื่อนผ่าน Gamma Flip ที่ {_p(level)} ลงด้านล่าง",
    }.get(reaction)
    if not phrasing:
        return "มีการทดสอบระดับ Options สำคัญ แต่รูปแบบการปิดแท่งยังไม่ให้ข้อสรุปที่ชัดเจน"
    age = event.get("age_m15_bars")
    suffix = f" (ย้อนหลัง {age} แท่ง M15)" if isinstance(age, int) and age > 0 else ""
    return phrasing + suffix + "."


def render_desk_note(decision: Any) -> str:
    spot = _n(decision.telemetry.get("cfd"))
    low = _n(decision.price_structure.get("range_low"))
    high = _n(decision.price_structure.get("range_high"))
    options = decision.options or {}
    inputs = decision.voice or {}
    flip = _n(options.get("gamma_flip"))
    call_wall = _n(options.get("call_wall"))
    put_wall = _n(options.get("put_wall"))
    net_gex = _n(options.get("net_gex"))
    gamma_regime = str(options.get("gamma_regime") or "ยังไม่ยืนยัน")
    head = f"📈 <b>XAUUSD MARKET BRIEF — {decision.as_of_ict} ICT</b>"

    if decision.data_truth != "FRESH":
        return "\n\n".join([head, *render_stale_snapshot_context(decision)])
    if spot is None:
        return f"{head}\n\nรอบนี้ไม่มีราคาที่ผ่านการตรวจสอบ จึงยังไม่ประเมินทิศทางหรือระดับราคา"

    bias = read_bias(decision)
    side_text = {
        "UP": "โครงสร้างระยะสั้นเอนขึ้น",
        "DOWN": "โครงสร้างระยะสั้นเอนลง",
        "BOTH": "โครงสร้างระยะสั้นยังไม่ให้ฝั่งนำชัดเจน",
    }.get(bias["side"], "ทิศทางยังสรุปไม่ได้")
    location = f"ราคา CFD ล่าสุดอยู่ที่ {_p(spot)}"
    if low is not None and high is not None and low < high:
        location += f" ภายในกรอบ {_p(low)}–{_p(high)}"

    read = inputs.get("read") or {}
    story = story_lines(read, inputs.get("trends") or {})
    watch = watch_lines(read)
    paragraphs = [
        head,
        f"{location}. {side_text} โดยน้ำหนักหลักมาจาก H4/H1 และการยืนยันใน M15/M5 ไม่ใช้การแกว่งเพียงแท่งเดียวเปลี่ยน Bias.",
    ]
    if story:
        paragraphs.append("\n".join(story))
    if watch:
        paragraphs.append("🎯 <b>ระดับที่ต้องเฝ้า</b>\n" + "\n".join(watch))
    # With a real read available, "data missing" filler only buries it.
    if not read or inputs.get("price_journey"):
        paragraphs.append(_price_path_paragraph(inputs))
    if not read or inputs.get("fresh_wall_events"):
        paragraphs.append(_wall_reaction_paragraph(inputs))

    wall_levels = []
    if put_wall is not None:
        wall_levels.append(f"Put Wall {_p(put_wall)}")
    if call_wall is not None:
        wall_levels.append(f"Call Wall {_p(call_wall)}")
    if wall_levels:
        paragraphs.append("ระดับ Options ที่กำลังประกบราคา: " + " · ".join(wall_levels) + ".")

    gamma_parts = []
    if flip is not None:
        relation = "เหนือ" if spot >= flip else "ใต้"
        gamma_parts.append(f"ราคา CFD อยู่{relation} Gamma Flip {_p(flip)}")
    if net_gex is not None:
        gamma_parts.append(f"Net GEX {net_gex / 1_000_000:+.2f}M USD")
    if gamma_parts:
        mechanism = (
            "ภายใต้สมมติฐาน Dealer-Gamma ของโมเดล Positive Gamma มักสัมพันธ์กับแรง Hedge ที่หน่วงการเคลื่อนไหว "
            "ส่วน Negative Gamma อาจเพิ่มการเร่งตัวเมื่อราคาเคลื่อนออกจากโซนสำคัญ"
        )
        paragraphs.append(
            " / ".join(gamma_parts) + f" และ Gamma Regime ถูกจัดเป็น {gamma_regime}. "
            + mechanism + "; ค่านี้เป็นแบบจำลอง ไม่ใช่การเห็น Inventory ของ Dealer โดยตรง."
        )
    elif not read:
        paragraphs.append("ข้อมูล Gamma/Flip ยังไม่ครบพอจะอธิบายกลไก Hedge รอบราคาปัจจุบัน จึงไม่นำมาใช้ยืนยัน Bias.")

    auction = inputs.get("auction") or {}
    if auction.get("status") == "VALID":
        auction_line = (
            f"TPO Value Area {_p(_n(auction.get('val')))}–{_p(_n(auction.get('vah')))} "
            f"· POC {_p(_n(auction.get('poc')))}"
        )
        auction_line += f" · {auction.get('read') or 'ยังไม่มีข้อสรุป'}"
        paragraphs.append(auction_line + ".")
        matches = auction.get("confluence") or []
        if matches:
            match = matches[0]
            domains = " + ".join(str(item).replace("_", " ").title() for item in (match.get("domains") or []))
            labels = ", ".join(
                str(item.get("name")) for item in (match.get("levels") or [])[:4]
                if isinstance(item, dict) and item.get("name")
            )
            paragraphs.append(
                f"มีระดับ {domains} ซ้อนกันบริเวณ {_p(_n(match.get('mid')))}"
                + (f" ({labels})" if labels else "")
                + f" · ครอบคลุม {match.get('domain_count')} domains; เป็นบริเวณเฝ้าระวัง ไม่ใช่สัญญาณเข้า"
            )
    elif auction and not read:
        paragraphs.append("Auction Profile: ยังไม่มี M15 ที่ปิดครบพอสำหรับคำนวณ Value Area; ไม่นำระดับ TPO มาใช้ในมุมมองรอบนี้.")

    if bias["evidence"]:
        paragraphs.append("หลักฐานที่ให้น้ำหนักกับมุมมองนี้: " + " · ".join(bias["evidence"]) + ".")
    if bias["reads"]:
        paragraphs.append(
            "ด้าน Positioning, " + " ".join(bias["reads"][:2])
            + " OI ชุดนี้เป็น Snapshot และไม่ระบุ aggressor จึงใช้เป็นบริบท ไม่ใช่สัญญาณทิศทางระยะสั้น."
        )

    if bias["side"] == "UP":
        invalid = f"มุมมองขาขึ้นจะเสียรูปหากราคากลับหลุดแนวรับ {_p(low)}" if low is not None and low < spot else "มุมมองขาขึ้นยังต้องการให้ M15 รักษา Higher Low และยืนเหนือระดับที่เพิ่งผ่าน"
    elif bias["side"] == "DOWN":
        invalid = f"แรงกดดันขาลงจะอ่อนลงหากราคากลับยืนเหนือแนวต้าน {_p(high)}" if high is not None and high > spot else "มุมมองขาลงยังต้องการให้ M15 ปิดต่ำกว่าฐานล่าสุดต่อเนื่อง"
    elif read.get("support") and read.get("resistance"):
        invalid = (
            f"ภาพจะเปลี่ยนเมื่อ M15 ปิดนอกกรอบ {_p(read['support'][0]['price'])}–{_p(read['resistance'][0]['price'])} และยืนได้"
        )
    else:
        invalid = (
            f"กรอบที่ใช้ตัดสินยังอยู่ระหว่าง {_p(low)}–{_p(high)}; การปิด M15 นอกกรอบและยืนได้จึงจะเปลี่ยนภาพ"
            if low is not None and high is not None and low < high
            else "รอให้ราคาแสดง acceptance หรือ rejection ที่ Wall สำคัญก่อนยกระดับ Bias"
        )
    if read and not gamma_parts:
        paragraphs.append("ข้อจำกัดรอบนี้: ไม่มี Gamma/Flip ที่ใช้ได้ ระดับข้างต้นมาจากราคาล้วน")
    paragraphs.append(invalid + f" สถานะระบบปัจจุบัน: {decision.action}.")
    if inputs.get("block"):
        paragraphs.append("ระบบระงับการพิจารณาแผนใหม่ในรอบนี้ เนื่องจากข้อจำกัดด้านความเสี่ยงหรือคุณภาพข้อมูล.")
    paragraphs.append("<i>วิเคราะห์จากแท่งราคาที่ปิดแล้วและ Snapshot ของ Options; ไม่ใช่ข้อมูลคำสั่งซื้อขายรายบุคคล</i>")
    return "\n\n".join(paragraphs)
