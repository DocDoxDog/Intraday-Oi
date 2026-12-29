"""Deterministic market thesis layer for Intraday-Oi.

The thesis is the single human-readable summary of the already-derived market
state. It does not create new prices, probabilities, or hidden participant
claims. It answers four questions in order:

1. What is the market doing now?
2. Why do we think that?
3. What contradicts the thesis?
4. What would confirm/invalidate it and what should execution do?

This keeps Gamma/OI/IV/liquidity as evidence for one argument instead of a list
of independent indicator paragraphs.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _trend(state: dict[str, Any], tf: str) -> str:
    return str(((state.get("technical") or {}).get(tf) or {}).get("trend") or "").lower()


def _decision(state: dict[str, Any]) -> dict[str, Any]:
    value = state.get("decision") or {}
    return value if isinstance(value, dict) else {}


def _price(state: dict[str, Any]) -> float | None:
    return _n((state.get("price") or {}).get("cfd"))


def _boundaries(state: dict[str, Any]) -> tuple[float | None, float | None]:
    levels = state.get("levels") or {}
    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    if support is not None and resistance is not None and support >= resistance:
        return None, None
    return support, resistance


def _inside(price: float | None, support: float | None, resistance: float | None) -> bool:
    return (
        price is not None
        and support is not None
        and resistance is not None
        and support < price < resistance
    )


def _oi_phrase(state: dict[str, Any]) -> str | None:
    activity = str(
        (((state.get("decision") or {}).get("options_context") or {}).get("oi") or {}).get("activity")
        or ""
    ).upper()
    if activity == "TWO_SIDED_BUILD":
        return "Put และ Call OI เพิ่มพร้อมกัน จึงตีความเป็นการเพิ่มสถานะสองฝั่ง ไม่ใช่หลักฐานว่าใครกำลังไล่ซื้อ"
    if activity == "TWO_SIDED_REDUCTION":
        return "Put และ Call OI ลดลงพร้อมกัน จึงมองว่าแรงคงค้างกำลังถูกลด มากกว่าจะเป็นสัญญาณทิศทางใหม่"
    if activity == "MIXED_ACTIVITY":
        return "การเปลี่ยน OI ยังผสมกัน จึงยังใช้ OI เพียงตัวเดียวเลือกฝั่งไม่ได้"
    return None


def _gamma_phrase(state: dict[str, Any]) -> str | None:
    gamma = state.get("gamma") or {}
    gex = _n(gamma.get("net_gex"))
    if gex is None:
        return None
    if gex > 0:
        return "Gamma เป็นบวก จึงมีบริบทของการชะลอการแกว่งและการย้อนกลับเข้าหาโซน"
    if gex < 0:
        return "Gamma เป็นลบ จึงมีบริบทว่าการหลุดระดับสำคัญอาจถูกขยายเมื่อราคาเร่ง"
    return "Gamma ใกล้ศูนย์ จึงไม่ให้พลังฝั่งใดเด่นชัดจาก Gamma"


def _iv_phrase(state: dict[str, Any]) -> str | None:
    vol = state.get("volatility") or {}
    change = _n(vol.get("iv_change_1h"))
    if change is None:
        return None
    if change > 0:
        return "IV กำลังขยาย จึงสอดคล้องกับการที่ตลาดกำลังรับความเสี่ยงด้านการแกว่งมากขึ้น"
    if change < 0:
        return "IV กำลังลด จึงยังไม่ช่วยยืนยันว่าการเคลื่อนไหวกำลังเร่งตัว"
    return "IV ทรงตัว จึงยังไม่มีการยืนยันจาก volatility"


def _news_context(state: dict[str, Any]) -> dict[str, Any]:
    """Convert current news evidence into a deterministic risk/context layer.

    News can change execution conditions, but it never creates a direction by
    itself. The function only uses fields already present in market_state.news.
    """
    rows = [row for row in (state.get("news") or []) if isinstance(row, dict)]
    observed_raw = state.get("observed_at")
    now = None
    try:
        now = (
            observed_raw
            if isinstance(observed_raw, datetime)
            else datetime.fromisoformat(str(observed_raw).replace("Z", "+00:00"))
        )
        if now.tzinfo is None:
            now = None
        else:
            now = now.astimezone(timezone.utc)
    except (TypeError, ValueError):
        now = None

    candidates: list[tuple[float, dict[str, Any], str, float | None]] = []
    for row in rows:
        impact = str(row.get("impact_tier") or row.get("priority") or "").upper()
        priority = 3 if impact == "CRITICAL" else 2 if impact == "HIGH" else 1 if impact == "MEDIUM" else 0
        if priority == 0:
            continue

        event_dt = None
        try:
            raw_time = row.get("event_time") or row.get("published_at")
            event_dt = (
                raw_time
                if isinstance(raw_time, datetime)
                else datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
            )
            if event_dt.tzinfo is None:
                event_dt = None
            elif now is not None:
                event_dt = event_dt.astimezone(timezone.utc)
        except (TypeError, ValueError):
            event_dt = None

        minutes_to_event = None
        phase = "CONTEXT"
        if now is not None and event_dt is not None:
            minutes_to_event = (event_dt - now).total_seconds() / 60.0
            if 0 <= minutes_to_event <= 90:
                phase = "UPCOMING"
            elif -45 <= minutes_to_event < 0 and row.get("actual") not in (None, ""):
                phase = "RELEASED"
        elif row.get("actual") not in (None, ""):
            phase = "RELEASED"

        score = (
            float(row.get("news_score") or 0)
            + priority * 25
            + (80.0 - abs(minutes_to_event) if minutes_to_event is not None and abs(minutes_to_event) <= 80 else 0.0)
        )
        candidates.append((score, row, phase, minutes_to_event))

    candidates.sort(key=lambda item: item[0], reverse=True)
    if not candidates:
        return {
            "status": "NONE",
            "risk_level": "LOW",
            "headline": None,
            "event_time": None,
            "minutes_to_event": None,
            "gold_bias": "UNKNOWN",
            "phase": None,
            "count": 0,
            "note": None,
        }

    _, row, phase, minutes_to_event = candidates[0]
    impact = str(row.get("impact_tier") or row.get("priority") or "").upper()
    risk_level = "CRITICAL" if impact == "CRITICAL" else "HIGH" if impact == "HIGH" else "MEDIUM"
    if phase == "RELEASED":
        status = "RELEASED"
    elif phase == "UPCOMING":
        status = "UPCOMING"
    else:
        status = "CONTEXT"

    headline = str(row.get("headline") or "").strip() or None
    gold_bias = str(row.get("gold_bias") or "UNKNOWN").upper()
    if phase == "UPCOMING" and minutes_to_event is not None:
        note = (
            f"มีข่าว {risk_level} ใกล้เวลา {headline or 'ไม่ทราบชื่อ'} "
            f"(T-{max(0.0, minutes_to_event):.0f}); ข่าวเป็น risk/context layer "
            "จึงไม่เปลี่ยน directional thesis จนกว่าราคาและ volatility จะตอบสนอง"
        )
    elif phase == "RELEASED":
        note = (
            f"ข่าว {risk_level} เพิ่งออก: {headline or 'ไม่ทราบชื่อ'}; "
            "ต้องแยก headline จาก price response และดู M5/IV/Gamma ก่อนเพิ่มน้ำหนัก execution"
        )
    else:
        note = (
            f"มีข่าว {risk_level} ใน context: {headline or 'ไม่ทราบชื่อ'}; "
            "ยังไม่มีหลักฐานพอให้ข่าวเป็นตัวกำหนดทิศทาง"
        )

    return {
        "status": status,
        "risk_level": risk_level,
        "headline": headline,
        "event_time": row.get("event_time"),
        "minutes_to_event": round(minutes_to_event, 2) if minutes_to_event is not None else None,
        "gold_bias": gold_bias,
        "phase": phase,
        "count": len(candidates),
        "news_score": row.get("news_score"),
        "novelty": row.get("novelty"),
        "event_type": row.get("event_type"),
        "source": row.get("source"),
        "actual": row.get("actual"),
        "forecast": row.get("forecast"),
        "previous": row.get("previous"),
        "macro_causality": row.get("macro_causality") or {},
        "note": note,
    }


def _liquidity_phrase(state: dict[str, Any]) -> str | None:
    liquidity = state.get("liquidity") or {}
    gate = str(liquidity.get("gate") or "").upper()
    preferred = str(liquidity.get("preferred_event") or "").upper()
    if gate == "SWEEP_DETECTED":
        if preferred == "BUY_SIDE_SWEEP":
            return "มีการกวาดสภาพคล่องฝั่งซื้อแล้ว ตอนนี้ต้องดูว่าราคายืนเหนือจุดกวาดได้จริงหรือถูกดึงกลับ"
        if preferred == "SELL_SIDE_SWEEP":
            return "มีการกวาดสภาพคล่องฝั่งขายแล้ว ตอนนี้ต้องดูว่าราคายืนกลับขึ้นได้จริงหรือถูกดึงกลับ"
        return "มี liquidity sweep แล้ว จึงต้องอ่าน acceptance/rejection หลังการกวาดเป็นหลัก"
    if gate == "SWEEP_PENDING":
        return "จังหวะนี้ยังรอ liquidity sweep เป็น execution gate จึงไม่ควรไล่ราคากลางทาง"
    return None



def _auction_context(state: dict[str, Any]) -> dict[str, Any]:
    auction = state.get("auction") or {}
    value = auction.get("intraday_tpo") or {}
    return value if isinstance(value, dict) else {}


def _auction_phrase(state: dict[str, Any]) -> str | None:
    auction = _auction_context(state)
    if str(auction.get("status") or "").upper() != "VALID":
        return None
    val, vah, poc = (_n(auction.get(key)) for key in ("val", "vah", "poc"))
    if val is None or vah is None or poc is None:
        return None
    read = str(auction.get("read") or "").strip()
    if not read:
        return None
    return f"TPO Value Area {_fmt(val)}–{_fmt(vah)} / POC {_fmt(poc)}: {read}"


def _gamma_liquidity_phrase(state: dict[str, Any]) -> str | None:
    context = state.get("gamma_liquidity") or {}
    if str(context.get("status") or "").upper() != "VALID":
        return None
    cluster = context.get("strongest_cluster") or {}
    domains = cluster.get("domains") or []
    if _n(cluster.get("domain_count")) is None or int(cluster.get("domain_count") or 0) < 2:
        return None
    mid = _n(cluster.get("mid"))
    if mid is None:
        return None
    labels = []
    for item in cluster.get("levels") or []:
        if isinstance(item, dict):
            label = str(item.get("name") or "").strip()
            if label and label not in labels:
                labels.append(label)
    domain_text = " + ".join(str(value).replace("_", " ").title() for value in domains)
    level_text = ", ".join(labels[:4])
    return (
        f"มีระดับหลักฐานหลายชุดมาซ้อนกันแถว {_fmt(mid)} "
        f"({domain_text}{': ' + level_text if level_text else ''}); "
        "เป็นบริเวณที่ควรจับตา ไม่ใช่สัญญาณบอกทิศทางหรือจุดเข้าโดยอัตโนมัติ"
    )


def _regime(
    decision: dict[str, Any],
    state: dict[str, Any],
    inside: bool,
) -> str:
    structural = str(decision.get("structural_bias") or "MIXED").upper()
    tactical = str(decision.get("tactical_direction") or "").upper()
    gamma = _n((state.get("gamma") or {}).get("net_gex"))
    iv_change = _n((state.get("volatility") or {}).get("iv_change_1h"))
    squeeze = str(((state.get("psychology") or {}).get("squeeze") or {}).get("status") or "").upper()
    h4, h1 = _trend(state, "h4"), _trend(state, "h1")

    if structural == "MIXED" or (h4 and h1 and h4 != h1):
        return "TRANSITION"
    if (
        structural in {"BULLISH", "BEARISH"}
        and tactical in {f"{structural}_ALIGNED"}
        and gamma is not None
        and gamma < 0
        and iv_change is not None
        and iv_change > 0
        and squeeze in {"DEVELOPING", "CONFIRMED_PROXY"}
    ):
        return "EXPANSION"
    if inside and structural in {"BULLISH", "BEARISH"}:
        return "RANGE"
    if structural in {"BULLISH", "BEARISH"} and tactical in {
        f"{structural}_ALIGNED",
        f"{structural}_AGAINST_STRUCTURE",
    }:
        return "TREND"
    return "RANGE"


def _latest_reaction(state: dict[str, Any]) -> tuple[str, float | None]:
    """Return the latest observed wall reaction without inventing participant intent."""
    psych = state.get("psychology") or {}
    events = psych.get("wall_events") or []
    if not isinstance(events, list) or not events:
        return "", None
    event = events[-1] or {}
    return str(event.get("reaction") or "").upper(), _n(event.get("level"))


def _primary_thesis(
    decision: dict[str, Any],
    state: dict[str, Any],
    regime: str,
    support: float | None,
    resistance: float | None,
    price: float | None,
) -> tuple[str, str | None]:
    structural = str(decision.get("structural_bias") or "MIXED").upper()
    tactical = str(decision.get("tactical_direction") or "").upper()
    reaction, reaction_level = _latest_reaction(state)
    inside = (
        price is not None
        and support is not None
        and resistance is not None
        and support < price < resistance
    )

    # Observed wall reaction is more informative than repeating a generic
    # "range" sentence. It tells the narrative what the tape actually did.
    if reaction == "REJECT_UP" and reaction_level is not None and price is not None:
        return (
            f"ราคาขึ้นไปทดสอบ {_fmt(reaction_level)} แล้วไม่ผ่าน ก่อนถอยกลับมาที่ {_fmt(price)}; "
            "ตอนนี้ฝั่งขายคุมจังหวะระยะสั้น แต่ยังไม่ถือว่าเป็นขาลงเต็มตัวจนกว่าจะหลุดแนวรับและยืนต่ำกว่าได้",
            "RESISTANCE",
        )
    if reaction == "ACCEPT_UP" and reaction_level is not None:
        return (
            f"ราคาผ่าน {_fmt(reaction_level)} และเริ่มยอมรับเหนือระดับนั้น; "
            "ภาพฝั่งขึ้นจะแข็งแรงขึ้นเมื่อรีเทสต์แล้วไม่หลุดกลับเข้าโซนเดิม",
            "RESISTANCE",
        )
    if reaction == "REJECT_DOWN" and reaction_level is not None and price is not None:
        return (
            f"ราคาหลุดไปทดสอบ {_fmt(reaction_level)} แล้วถูกดึงกลับขึ้นมาแถว {_fmt(price)}; "
            "ฝั่งรับยังป้องกันระดับนี้อยู่ จึงยังไม่ควรเรียก breakdown จนกว่าจะเห็นการยอมรับราคาด้านล่าง",
            "SUPPORT",
        )
    if reaction == "ACCEPT_DOWN" and reaction_level is not None:
        return (
            f"ราคาหลุด {_fmt(reaction_level)} และเริ่มยอมรับต่ำกว่าระดับ; "
            "ถ้ารีเทสต์แล้วไม่ผ่าน downside จะมีน้ำหนักเพิ่มขึ้น",
            "SUPPORT",
        )

    if price is not None and resistance is not None and price >= resistance:
        if structural == "BULLISH" and "AGAINST_STRUCTURE" not in tactical:
            return (
                f"ตลาดกำลังทดสอบการยอมรับเหนือ {_fmt(resistance)}; "
                "ถ้ายืนได้จริง upside จะมีน้ำหนักมากขึ้น แต่ถ้ากลับเข้ากรอบให้ระวัง failed break",
                "RESISTANCE",
            )
        return (
            f"ราคาขึ้นเหนือ {_fmt(resistance)} แล้ว แต่ยังต้องพิสูจน์ว่าเป็น acceptance จริงหรือแค่กวาดสภาพคล่องด้านบน",
            "RESISTANCE",
        )

    if price is not None and support is not None and price <= support:
        if structural == "BEARISH" and "AGAINST_STRUCTURE" not in tactical:
            return (
                f"ตลาดกำลังทดสอบการยอมรับต่ำกว่า {_fmt(support)}; "
                "ถ้ายืนต่ำกว่าได้จริง downside จะมีน้ำหนักมากขึ้น แต่ถ้า reclaim กลับเหนือระดับนี้ให้ระวัง failed break",
                "SUPPORT",
            )
        return (
            f"ราคาหลุดต่ำกว่า {_fmt(support)} แล้ว แต่ยังต้องพิสูจน์ว่าเป็น acceptance จริงหรือแค่กวาดสภาพคล่องด้านล่าง",
            "SUPPORT",
        )

    # A real price location at reaction boundaries is more useful to the customer
    # than a generic TRANSITION label. H4/H1 disagreement remains a contradiction
    # layer, not the lead thesis.
    if inside and support is not None and resistance is not None and "AGAINST_STRUCTURE" not in tactical:
        side = "ขาขึ้น" if structural == "BULLISH" else "ขาลง" if structural == "BEARISH" else "กลาง"
        return (
            f"ตลาดยังแกว่งอยู่ในกรอบ {_fmt(support)}–{_fmt(resistance)} "
            f"แม้โครงสร้างหลักจะเอนไปทาง{side}; ตอนนี้ขอบกรอบสำคัญกว่าคำว่า transition และการไล่ราคากลางกรอบ",
            "RANGE",
        )

    if regime == "TRANSITION":
        return (
            "โครงสร้างใหญ่กับระยะสั้นอยู่ในช่วงเปลี่ยนผ่านและยังไม่ลงรอยกัน; "
            "ตอนนี้ยังไม่มีระดับราคาที่ชนะ evidence อื่นพอให้เลือกทางเดียว",
            "TRANSITION",
        )

    if structural == "BEARISH" and "AGAINST_STRUCTURE" in tactical:
        level = resistance or support
        if level is not None:
            return (
                f"ภาพหลักยังเป็นขาลง แต่ตอนนี้กำลังรีบาวด์สวนโครงสร้าง; "
                f"ตลาดจะเปลี่ยนเกมก็ต่อเมื่อยืนเหนือ {_fmt(level)} ได้อย่างมี acceptance",
                "RESISTANCE" if resistance is not None else "SUPPORT",
            )
        return ("ภาพหลักยังเป็นขาลง แต่ระยะสั้นกำลังรีบาวด์สวนโครงสร้าง จึงยังไม่ควรไล่ short ตามราคาที่กำลังเด้ง", None)

    if structural == "BULLISH" and "AGAINST_STRUCTURE" in tactical:
        level = support or resistance
        if level is not None:
            return (
                f"ภาพหลักยังเป็นขาขึ้น แต่ตอนนี้กำลังย่อตัวสวนโครงสร้าง; "
                f"ตลาดจะอ่อนจริงก็ต่อเมื่อหลุด {_fmt(level)} แล้ว reclaim ไม่ได้",
                "SUPPORT" if support is not None else "RESISTANCE",
            )
        return ("ภาพหลักยังเป็นขาขึ้น แต่ระยะสั้นกำลังย่อตัว จึงไม่ควรตีความว่ากลับเป็นขาลงทันที", None)

    if regime == "RANGE" and support is not None and resistance is not None:
        side = "ขาขึ้น" if structural == "BULLISH" else "ขาลง" if structural == "BEARISH" else "กลาง"
        return (
            f"ตลาดยังแกว่งอยู่ในกรอบ {_fmt(support)}–{_fmt(resistance)} "
            f"แม้โครงสร้างหลักจะเอนไปทาง{side}; ตอนนี้ขอบกรอบสำคัญกว่าการไล่ราคาในกลางกรอบ",
            "RANGE",
        )

    if structural == "BULLISH":
        return ("โครงสร้างหลักยังเป็นขาขึ้น และตอนนี้รอให้ราคาแสดง acceptance ที่ระดับสำคัญก่อนเพิ่มน้ำหนักฝั่งขึ้น", None)
    if structural == "BEARISH":
        return ("โครงสร้างหลักยังเป็นขาลง และตอนนี้รอให้ราคาแสดง rejection/acceptance ที่ระดับสำคัญก่อนเพิ่มน้ำหนักฝั่งลง", None)
    return ("ตลาดยังไม่มี thesis เดียวที่แข็งแรงพอ จึงให้น้ำหนักกับการรอราคาเลือกทางมากกว่าการเดาทิศ", None)


def _evidence(state: dict[str, Any], decision: dict[str, Any]) -> list[str]:
    technical = state.get("technical") or {}
    evidence: list[str] = []
    h4 = _trend(state, "h4")
    h1 = _trend(state, "h1")
    m15 = _trend(state, "m15")
    m5 = _trend(state, "m5")
    if h4 or h1:
        evidence.append(f"โครงสร้าง H4={h4 or '—'} / H1={h1 or '—'} และระยะสั้น M15={m15 or '—'} / M5={m5 or '—'}")

    # Active high-impact news is an execution-risk layer, not decoration.
    # Insert it before secondary indicator prose so the final five evidence
    # lines cannot silently drop a live event.
    news = _news_context(state)
    if news.get("status") in {"UPCOMING", "RELEASED"}:
        evidence.append(str(news.get("note") or "มีข่าวสำคัญในช่วงเวลาเดียวกันกับตลาด"))

    auction_phrase = _auction_phrase(state)
    if auction_phrase:
        evidence.append(auction_phrase)

    confluence_phrase = _gamma_liquidity_phrase(state)
    if confluence_phrase:
        evidence.append(confluence_phrase)

    gamma = _gamma_phrase(state)
    if gamma:
        evidence.append(gamma)

    iv = _iv_phrase(state)
    if iv:
        evidence.append(iv)

    oi = _oi_phrase(state)
    if oi:
        evidence.append(oi)

    liquidity = _liquidity_phrase(state)
    if liquidity:
        evidence.append(liquidity)

    squeeze = (state.get("psychology") or {}).get("squeeze") or {}
    status = str(squeeze.get("status") or "").upper()
    if status == "CONFIRMED_PROXY":
        evidence.append("โครงสร้าง squeeze เข้าเงื่อนไขค่อนข้างครบแล้ว")
    elif status == "DEVELOPING":
        evidence.append("เงื่อนไข squeeze เริ่มก่อตัว แต่ยังไม่ครบ")
    elif status == "SQUEEZE_FAILURE":
        evidence.append("squeeze ก่อนหน้าถูกยกเลิกเพราะราคายืนต่อไม่ได้")

    return evidence[:5]


def _contradictions(state: dict[str, Any], decision: dict[str, Any], regime: str) -> list[str]:
    contradictions: list[str] = [str(x) for x in (decision.get("conflicts") or []) if str(x).strip()]
    structural = str(decision.get("structural_bias") or "MIXED").upper()
    tactical = str(decision.get("tactical_direction") or "").upper()
    if tactical.endswith("_AGAINST_STRUCTURE"):
        contradictions.append("ระยะสั้นกำลังสวนโครงสร้างหลัก")

    auction = _auction_context(state)
    auction_status = str(auction.get("status") or "").upper()
    auction_condition = str(auction.get("condition") or "").upper()
    if structural == "BEARISH" and auction_status == "VALID" and auction_condition == "ACCEPTANCE_ABOVE_VALUE":
        contradictions.append("M15 ปิดเหนือ TPO Value Area ต่อเนื่อง 2 แท่ง เป็นหลักฐานสวนกับ thesis ขาลง")
    elif structural == "BULLISH" and auction_status == "VALID" and auction_condition == "ACCEPTANCE_BELOW_VALUE":
        contradictions.append("M15 ปิดใต้ TPO Value Area ต่อเนื่อง 2 แท่ง เป็นหลักฐานสวนกับ thesis ขาขึ้น")
    iv_change = _n((state.get("volatility") or {}).get("iv_change_1h"))
    if structural in {"BULLISH", "BEARISH"} and iv_change is not None and iv_change < 0:
        contradictions.append("IV ยังไม่ยืนยันการเร่งตัว")
    if regime == "RANGE":
        contradictions.append("ราคายังไม่หลุดขอบกรอบและยังไม่มี acceptance นอกกรอบ")
    news = _news_context(state)
    if news.get("status") == "RELEASED":
        contradictions.append("ข่าวเพิ่งออกและ price response ยังต้องยืนยันก่อนเพิ่ม conviction")
    elif news.get("status") == "UPCOMING" and news.get("risk_level") in {"CRITICAL", "HIGH"}:
        contradictions.append("มีข่าว High-impact ใกล้เวลา จึงต้องเผื่อ volatility shock ก่อน execution")

    if structural == "MIXED":
        contradictions.append("โครงสร้าง H4/H1 ยังไม่ให้ทิศเดียวกัน")
    # Preserve order but remove duplicates.
    seen: set[str] = set()
    return [x for x in contradictions if not (x in seen or seen.add(x))][:4]


def _confirmations(
    decision: dict[str, Any],
    state: dict[str, Any],
    support: float | None,
    resistance: float | None,
) -> tuple[list[str], list[str]]:
    structural = str(decision.get("structural_bias") or "MIXED").upper()
    bull = list((decision.get("what_would_confirm") or {}).get("BULLISH") or [])
    bear = list((decision.get("what_would_confirm") or {}).get("BEARISH") or [])
    if not bull:
        bull = ["ราคายืนเหนือแนวต้านสำคัญและรีเทสต์รับได้", "M5 ทำ bullish BOS"]
    if not bear:
        bear = ["ราคาหลุดแนวรับสำคัญและรีเทสต์ไม่ผ่าน", "M5 ทำ bearish BOS"]

    auction = _auction_context(state)
    if str(auction.get("status") or "").upper() == "VALID":
        vah, val = _n(auction.get("vah")), _n(auction.get("val"))
        if vah is not None:
            bull.append(f"M15 ปิดเหนือ TPO VAH {_fmt(vah)} ต่อเนื่อง 2 แท่ง และรีเทสต์ยืนได้")
        if val is not None:
            bear.append(f"M15 ปิดต่ำกว่า TPO VAL {_fmt(val)} ต่อเนื่อง 2 แท่ง และรีเทสต์ไม่ผ่าน")

    if structural == "BULLISH":
        bull = bull[:3]
    elif structural == "BEARISH":
        bear = bear[:3]
    return bull[:3], bear[:3]


def _execution_state(decision: dict[str, Any], state: dict[str, Any]) -> str:
    confirmation = str(decision.get("confirmation_state") or "NOT_CONFIRMED").upper()
    liquidity_gate = str((state.get("liquidity") or {}).get("gate") or "UNKNOWN").upper()
    if confirmation == "CONFIRMED":
        return "CONFIRMED"
    if confirmation == "TRIGGERED_WAIT_CONFIRMATION":
        return "WAIT_CONFIRMATION"
    if liquidity_gate == "SWEEP_PENDING":
        return "WAIT_LIQUIDITY"
    if decision.get("structural_bias") in {"BULLISH", "BEARISH"}:
        return "WAIT_TRIGGER"
    return "WAIT"


def _preferred_action(
    decision: dict[str, Any],
    regime: str,
    execution_state: str,
    support: float | None,
    resistance: float | None,
) -> str:
    structural = str(decision.get("structural_bias") or "MIXED").upper()
    if regime == "RANGE" and support is not None and resistance is not None:
        return f"รอขอบกรอบ {_fmt(support)} / {_fmt(resistance)}; ไม่ไล่ราคากลางกรอบ"
    if execution_state == "CONFIRMED":
        return "ใช้แผนตาม setup ที่ยืนยันแล้ว โดยให้ M5 เป็น execution gate"
    if structural == "BULLISH":
        return "รอ acceptance/retest ฝั่งขึ้น หรือ reaction ที่แนวรับก่อนพิจารณา LONG"
    if structural == "BEARISH":
        return "รอ rejection ที่แนวต้าน หรือ breakdown/retest ฝั่งลงก่อนพิจารณา SHORT"
    return "รอให้ราคาเลือกทางแล้วค่อยตาม confirmation"


def _fmt(value: float | None) -> str:
    return f"{value:,.2f}" if value is not None else "ระดับสำคัญ"


def _thesis_change(
    current: dict[str, Any],
    history: dict[str, Any] | None,
) -> dict[str, Any]:
    previous = ((history or {}).get("hour_ago") or {}).get("raw_series") or {}
    previous_state = previous.get("market_state") or {}
    previous_thesis = previous_state.get("thesis") or {}
    if not isinstance(previous_thesis, dict) or not previous_thesis:
        return {
            "status": "NO_BASELINE",
            "headline": "ยังไม่มี baseline thesis จากรอบก่อนที่เชื่อมได้",
            "previous_view": None,
            "current_view": current.get("market_view"),
        }

    prev_view = str(previous_thesis.get("market_view") or "MIXED").upper()
    curr_view = str(current.get("market_view") or "MIXED").upper()
    prev_regime = str(previous_thesis.get("regime") or "").upper()
    curr_regime = str(current.get("regime") or "").upper()
    prev_execution = str(previous_thesis.get("execution_state") or "").upper()
    curr_execution = str(current.get("execution_state") or "").upper()

    if prev_view != curr_view:
        view_map = {
            "BULLISH": "ขาขึ้น",
            "BEARISH": "ขาลง",
            "MIXED": "ยังไม่เลือกทาง",
        }
        headline = (
            f"มุมมองเปลี่ยนจาก{view_map.get(prev_view, prev_view)} "
            f"เป็น{view_map.get(curr_view, curr_view)}"
        )
        status = "VIEW_SHIFT"
    elif prev_regime != curr_regime:
        headline = f"regime เปลี่ยนจาก {prev_regime or 'UNKNOWN'} เป็น {curr_regime or 'UNKNOWN'}"
        status = "REGIME_SHIFT"
    elif prev_execution != curr_execution:
        headline = f"จังหวะ execution เปลี่ยนจาก {prev_execution or 'UNKNOWN'} เป็น {curr_execution or 'UNKNOWN'}"
        status = "EXECUTION_SHIFT"
    else:
        headline = "thesis หลักยังไม่เปลี่ยน เพียงแต่หลักฐานรอบล่าสุดอาจทำให้น้ำหนักเพิ่มหรือลด"
        status = "STABLE"

    return {
        "status": status,
        "headline": headline,
        "previous_view": prev_view,
        "previous_regime": prev_regime,
        "previous_execution_state": prev_execution,
        "current_view": curr_view,
        "current_regime": curr_regime,
        "current_execution_state": curr_execution,
    }


def build_market_thesis(state: dict[str, Any], history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build one deterministic thesis packet from the canonical market state."""
    decision = _decision(state)
    price = _price(state)
    support, resistance = _boundaries(state)
    inside = _inside(price, support, resistance)
    regime = _regime(decision, state, inside)
    primary, key_side = _primary_thesis(decision, state, regime, support, resistance, price)
    execution = _execution_state(decision, state)
    bull, bear = _confirmations(decision, state, support, resistance)
    contradictions = _contradictions(state, decision, regime)
    news_context = _news_context(state)

    structural = str(decision.get("structural_bias") or "MIXED").upper()
    invalidation = None
    if structural == "BULLISH":
        invalidation = {
            "condition": "หลุดแนวรับสำคัญแล้ว reclaim ไม่ได้",
            "level": support,
        }
    elif structural == "BEARISH":
        invalidation = {
            "condition": "ยืนเหนือแนวต้านสำคัญแล้ว acceptance ได้ต่อเนื่อง",
            "level": resistance,
        }
    else:
        invalidation = {
            "condition": "ตลาดเลือกทางด้วย acceptance นอกกรอบและ M5 confirmation",
            "level": resistance if price is not None and resistance is not None and price < resistance else support,
        }

    status = "VALID"
    missing = []
    if price is None:
        missing.append("current_price")
    if not decision:
        missing.append("decision")
    if missing:
        status = "PARTIAL"

    result = {
        "version": "market-thesis-v1",
        "status": status,
        "regime": regime,
        "market_view": structural,
        "execution_state": execution,
        "primary_thesis": primary,
        "key_level": {
            "side": key_side,
            "support": support,
            "resistance": resistance,
            "current": price,
        },
        "evidence": _evidence(state, decision),
        "contradictions": contradictions,
        "bull_case": {
            "confirm": bull,
            "action": "เพิ่มน้ำหนัก LONG หลัง acceptance + retest ไม่หลุด",
        },
        "bear_case": {
            "confirm": bear,
            "action": "เพิ่มน้ำหนัก SHORT หลัง rejection/breakdown + retest ไม่ผ่าน",
        },
        "invalidation": invalidation,
        "preferred_action": _preferred_action(decision, regime, execution, support, resistance),
        "news": news_context,
        "auction_context": _auction_context(state),
        "gamma_liquidity": state.get("gamma_liquidity") or {
            "status": "UNAVAILABLE",
            "reason": "GAMMA_LIQUIDITY_CONTEXT_NOT_AVAILABLE",
        },
        "rules": [
            "One thesis before indicator detail.",
            "Market view is separate from execution.",
            "OI/Delta OI never identifies aggressor identity.",
            "Gamma/IV/liquidity explain the mechanism; price confirmation controls execution.",
            "Every thesis exposes confirmation and invalidation.",
            "News is a risk/context layer; it does not create an entry without price/volatility confirmation.",
        ],
        "missing": missing,
    }
    result["thesis_change"] = _thesis_change(result, history)
    return result


__all__ = ["build_market_thesis"]
