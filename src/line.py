"""LINE delivery for the GOLD Market Analyst."""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests
from typing import Callable

from src.customer_narrative import _friendly_bias, _friendly_regime
from src.decision_object import (
    build_decision_object,
    render_market_analysis_card,
    render_trade_plan_card,
)


LINE_BROADCAST_API = "https://api.line.me/v2/bot/message/broadcast"
LINE_PUSH_API = "https://api.line.me/v2/bot/message/push"
MAX_MESSAGES_PER_REQUEST = 5


LINE_MAX_TEXT_LENGTH = 5000


def _utf16_len(value: str) -> int:
    """LINE counts UTF-16 code units, so most emoji count as two."""
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def _text_message(text: str) -> dict:
    value = str(text or "")
    if _utf16_len(value) > LINE_MAX_TEXT_LENGTH:
        raise ValueError("LINE_TEXT_MESSAGE_TOO_LONG")
    return {"type": "text", "text": value}


def _text_messages(text: str) -> list[dict]:
    value = str(text or "")
    chunks: list[str] = []
    while _utf16_len(value) > LINE_MAX_TEXT_LENGTH:
        limit = units = 0
        for char in value:
            units += 2 if ord(char) > 0xFFFF else 1
            if units > LINE_MAX_TEXT_LENGTH:
                break
            limit += 1
        boundary = value.rfind("\n", 0, limit)
        boundary = boundary + 1 if boundary > 0 else limit
        chunks.append(value[:boundary])
        value = value[boundary:]
    if value or not chunks:
        chunks.append(value)
    return [_text_message(chunk) for chunk in chunks]


def _image_message(url: str) -> dict:
    return {
        "type": "image",
        "originalContentUrl": url,
        "previewImageUrl": url,
    }


def _thai_datetime_str(dt: datetime | None = None) -> str:
    months = [
        "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
        "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
    ]
    dt = (dt or datetime.now(timezone.utc)).astimezone(timezone(timedelta(hours=7)))
    return f"วันที่ {dt.day} {months[dt.month]} {dt.year + 543} | เวลา {dt:%H:%M} น."

def _show(value, digits=2) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, (int, float)):
        return f"{float(value):,.{digits}f}"
    text = str(value).strip()
    try:
        return f"{float(text):,.{digits}f}"
    except ValueError:
        return text


def format_message(
    parsed: dict,
    ai_result: dict,
    *,
    decision: object | None = None,
) -> str:
    """Render LINE Card 1 from the canonical DecisionObject."""
    decision = decision or build_decision_object(parsed, ai_result)
    return render_market_analysis_card(decision)


def narrative_regime(value: object) -> str:
    return _friendly_regime(value)


def narrative_bias(value: object) -> str:
    return _friendly_bias(value)


def _levels_message(
    parsed: dict,
    ai_result: dict,
    *,
    decision: object | None = None,
) -> str:
    """Render the canonical level map as one short sentence for LINE."""
    decision = decision or build_decision_object(parsed, ai_result)
    parts = []
    for item in list(decision.key_levels)[:5]:
        price = item.get("price")
        label = str(item.get("label") or "ระดับสำคัญ")
        try:
            price_text = f"{float(price):,.2f}"
        except (TypeError, ValueError):
            continue
        parts.append(f"{label} {price_text}")
    if not parts:
        return "ระดับราคาที่ควรติดตามยังไม่ชัดเจนจากข้อมูลรอบนี้"
    return "ระดับราคาที่ตลาดกำลังจับตา ได้แก่ " + ", ".join(parts) + "."


def _trade_plan_message(
    parsed: dict,
    ai_result: dict,
    *,
    decision: object | None = None,
) -> str:
    """Render LINE Card 2 from the canonical DecisionObject."""
    decision = decision or build_decision_object(parsed, ai_result)
    return render_trade_plan_card(decision)

def _post_broadcast(token: str, messages: list[dict]) -> None:
    response = requests.post(
        LINE_BROADCAST_API,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"messages": messages},
        timeout=20,
    )
    if response.status_code != 200:
        raise RuntimeError(f"LINE broadcast ล้มเหลว [{response.status_code}]: {response.text}")


def _post_push(token: str, to: str, messages: list[dict]) -> None:
    response = requests.post(
        LINE_PUSH_API,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"to": to, "messages": messages},
        timeout=20,
    )
    if response.status_code != 200:
        raise RuntimeError(f"LINE group push ล้มเหลว [{response.status_code}]: {response.text}")


def send_news(
    news_text: str,
    *,
    recipient_ids: list[str] | None = None,
    public_broadcast: bool = False,
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
) -> None:
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN ไม่ได้ตั้งค่า")
    plain = html.unescape(re.sub(r"<[^>]+>", "", news_text))
    messages = _text_messages(plain)

    if recipient_ids:
        errors: list[str] = []
        for recipient_id in sorted({str(x).strip() for x in recipient_ids if str(x).strip()}):
            sent_messages = 0
            delivery_error = None
            for start in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
                chunk = messages[start:start + MAX_MESSAGES_PER_REQUEST]
                try:
                    _post_push(token, recipient_id, chunk)
                    sent_messages += len(chunk)
                except Exception as exc:
                    delivery_error = str(exc)
                    errors.append(f"{recipient_id}: {exc}")
                    print(f"⚠️ LINE NEWS PUSH ล้มเหลวให้ {recipient_id}: {exc}")
                    break
            complete = sent_messages == len(messages)
            if audit_callback:
                status = "SENT" if complete else "PARTIAL" if sent_messages else "FAILED"
                audit_callback(
                    status,
                    recipient_id,
                    sent_messages,
                    None if complete else delivery_error or f"DELIVERY_INCOMPLETE:{sent_messages}/{len(messages)}",
                )
            if complete:
                print(f"✅ ส่ง LINE NEWS PUSH สำเร็จให้ {recipient_id} ({sent_messages} ข้อความ)")
        if errors:
            raise RuntimeError("LINE news delivery failed: " + " | ".join(errors))
        return

    if not public_broadcast:
        print("⏭️ ข้าม LINE NEWS: ไม่มี authorized recipient และ public broadcast ไม่ได้เปิด")
        return

    for start in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
        _post_broadcast(token, messages[start:start + MAX_MESSAGES_PER_REQUEST])
    print(f"✅ ส่ง LINE NEWS public broadcast สำเร็จ ({len(messages)} ข้อความ)")


def _is_monthly_limit_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "monthly limit" in text or "monthly_limit" in text




def _compact_text(value: object, limit: int = 180) -> str:
    """Convert a dynamic customer field to safe, single-line plain text."""
    text = html.unescape(re.sub(r"<[^>]*>", "", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        return text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _format_ict(value: object) -> str:
    """Format a timezone-aware source timestamp in Bangkok time."""
    try:
        if isinstance(value, datetime):
            dt = value
        else:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return "เวลาไม่ระบุ"
        return dt.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m %H:%M ICT")
    except (TypeError, ValueError):
        return "เวลาไม่ระบุ"


def _clip_utf16(text: str, limit: int = 4700) -> str:
    """Keep a compact report in one LINE text message without splitting UTF-16 pairs."""
    value = str(text or "")
    if _utf16_len(value) <= limit:
        return value
    suffix = "\n… (ย่อข้อความเพื่อให้อยู่ในขีดจำกัด LINE)"
    budget = max(0, limit - _utf16_len(suffix))
    output: list[str] = []
    used = 0
    for char in value:
        units = 2 if ord(char) > 0xFFFF else 1
        if used + units > budget:
            break
        output.append(char)
        used += units
    clipped = "".join(output)
    boundary = clipped.rfind("\n")
    if boundary >= int(len(clipped) * 0.55):
        clipped = clipped[:boundary]
    return clipped.rstrip() + suffix


def format_compact_digest(
    parsed: dict,
    ai_result: dict,
    *,
    decision: object | None = None,
) -> str:
    """Render one mobile-first LINE digest from the canonical DecisionObject."""
    decision = decision or build_decision_object(parsed, ai_result)
    telemetry = getattr(decision, "telemetry", {}) or {}
    options = getattr(decision, "options", {}) or {}
    freshness = getattr(decision, "source_freshness", {}) or {}
    catalyst = getattr(decision, "catalyst", {}) or {}
    levels = list(getattr(decision, "key_levels", ()) or [])

    as_of = str(getattr(decision, "as_of_ict", "--:--") or "--:--")
    action = str(getattr(decision, "action", "WAIT") or "WAIT").upper()
    action_label = {
        "BUY": "BUY — รอเงื่อนไขยืนยันก่อนดำเนินการ",
        "SELL": "SELL — รอเงื่อนไขยืนยันก่อนดำเนินการ",
        "WAIT": "WAIT — ยังไม่เข้าเงื่อนไข",
        "NO TRADE": "NO TRADE — งดเปิดสถานะใหม่",
    }.get(action, "WAIT — ยังไม่เข้าเงื่อนไข")
    confidence = str(getattr(decision, "confidence", "LOW") or "LOW").upper()
    confidence_label = {"LOW": "ต่ำ", "MODERATE": "ปานกลาง", "HIGH": "สูง"}.get(confidence, "ต่ำ")
    truth = str(getattr(decision, "data_truth", "INVALID") or "INVALID").upper()
    market_state = _compact_text(getattr(decision, "market_state", "ข้อมูลยังไม่พร้อม"), 100)

    lines = [
        f"XAUUSD | {as_of} ICT",
        f"ข้อมูล: {truth} · ความมั่นใจ: {confidence_label}",
        f"ภาพตลาด: {market_state}",
        f"มุมมองระบบ: {action_label}",
    ]

    cfd = telemetry.get("cfd") if isinstance(telemetry, dict) else None
    futures = telemetry.get("fut") if isinstance(telemetry, dict) else None
    basis = telemetry.get("basis") if isinstance(telemetry, dict) else None
    iv = telemetry.get("atm_iv") if isinstance(telemetry, dict) else None
    dte = telemetry.get("dte") if isinstance(telemetry, dict) else None
    volatility = getattr(decision, "volatility", {}) or {}
    prices = []
    if cfd is not None:
        prices.append(f"CFD {_show(cfd)}")
    if futures is not None:
        prices.append(f"Futures {_show(futures)}")
    if basis is not None:
        prices.append(f"Basis {_show(basis)}")
    if iv is not None:
        prices.append(f"IV {_show(iv)}%")
    if dte is not None:
        prices.append(f"DTE {_show(dte)}d")
    if prices:
        lines.append("ราคา: " + " · ".join(prices))

    voice = getattr(decision, "voice", {}) or {}
    journey = voice.get("price_journey") if isinstance(voice, dict) else {}
    windows = journey.get("windows") if isinstance(journey, dict) else {}
    path_items = []
    for key, label in (("1h", "1h"), ("15m", "15m"), ("5m", "5m"), ("1m", "1m")):
        window = (windows or {}).get(key) or {}
        if str(window.get("status") or "").upper() != "VALID":
            continue
        start, end, move = window.get("start_price"), window.get("end_price"), window.get("move")
        try:
            delta = float(move)
            path_items.append(f"{label} {_show(start)}→{_show(end)} ({delta:+.2f})")
        except (TypeError, ValueError):
            continue
    if path_items:
        lines.append("เส้นทางราคา XAU/USD: " + " · ".join(path_items))
    if voice.get("oi_is_daily_snapshot"):
        lines.append("Positioning: OI Snapshot ใช้ดูโครงสร้างสะสม ไม่ระบุ aggressor หรือทิศทางคำสั่งระหว่างวัน")

    supports = [
        item for item in levels
        if isinstance(item, dict) and str(item.get("role") or "").upper() == "SUPPORT"
    ][:2]
    resistances = [
        item for item in levels
        if isinstance(item, dict) and str(item.get("role") or "").upper() == "RESISTANCE"
    ][:2]
    oi_zones = [
        item for item in levels
        if isinstance(item, dict) and str(item.get("role") or "").upper() == "OI_ZONE"
    ][:1]

    def render_levels(items: list[dict]) -> str:
        return " / ".join(
            f"{_compact_text(item.get('label') or 'ระดับสำคัญ', 28)} {_show(item.get('price'))}"
            for item in items
            if item.get("price") not in (None, "")
        )

    level_parts = []
    support_text = render_levels(supports)
    resistance_text = render_levels(resistances)
    zone_text = render_levels(oi_zones)
    if support_text:
        level_parts.append("รับ " + support_text)
    if resistance_text:
        level_parts.append("ต้าน " + resistance_text)
    if zone_text:
        level_parts.append("OI Zone " + zone_text)
    lines.append("ระดับสำคัญ: " + (" · ".join(level_parts) if level_parts else "ยังไม่มีระดับที่ยืนยันได้"))

    net_gex = options.get("net_gex") if isinstance(options, dict) else None
    gamma_regime = _compact_text(options.get("gamma_regime"), 32) if isinstance(options, dict) else ""
    gamma_flip = options.get("gamma_flip") if isinstance(options, dict) else None
    gamma_parts = []
    try:
        if net_gex not in (None, ""):
            gamma_parts.append(f"Net GEX {float(net_gex) / 1_000_000:+.1f}M USD")
    except (TypeError, ValueError):
        pass
    if gamma_regime:
        gamma_parts.append(f"Gamma {gamma_regime}")
    if gamma_flip not in (None, ""):
        gamma_parts.append(f"Flip {_show(gamma_flip)}")
    for key, label in (("put_wall", "Put Wall"), ("call_wall", "Call Wall")):
        if options.get(key) not in (None, ""):
            gamma_parts.append(f"{label} {_show(options.get(key))}")
    max_pain = options.get("max_pain") if isinstance(options, dict) else None
    if max_pain not in (None, ""):
        gamma_parts.append(f"Max Pain {_show(max_pain)}")
    if gamma_parts:
        lines.append("Options: " + " · ".join(gamma_parts))
    vol_summary = _compact_text(volatility.get("summary") or volatility.get("rv_state"), 120) if isinstance(volatility, dict) else ""
    if vol_summary:
        lines.append("Volatility: " + vol_summary)

    events = catalyst.get("items") if isinstance(catalyst, dict) else []
    if isinstance(events, list) and events:
        event_lines = []
        for item in events[:2]:
            if not isinstance(item, dict):
                continue
            headline = _compact_text(item.get("headline") or "ข่าวไม่มีหัวข้อ", 100)
            impact = _compact_text(item.get("impact") or "UNKNOWN", 16).upper()
            when = _format_ict(item.get("event_time") or item.get("published_at"))
            event_detail = _compact_text(item.get("actual_forecast"), 90)
            suffix = f" · {event_detail}" if event_detail else ""
            event_lines.append(f"{impact} · {when} · {headline}{suffix}")
        if event_lines:
            lines.append("Catalyst: " + " | ".join(event_lines))
    elif isinstance(catalyst, dict) and catalyst.get("summary"):
        lines.append("ข่าว: " + _compact_text(catalyst.get("summary"), 180))

    degraded_sources = [
        f"{_compact_text(name, 32)}={_compact_text(status, 16).upper()}"
        for name, status in freshness.items()
        if str(status or "").upper() in {"STALE", "INVALID", "PARTIAL", "UNKNOWN"}
    ][:4] if isinstance(freshness, dict) else []
    if degraded_sources:
        lines.append("แหล่งข้อมูลที่ต้องระวัง: " + " · ".join(degraded_sources))

    no_trade_reason = _compact_text(getattr(decision, "no_trade_reason", ""), 180)
    if no_trade_reason and action in {"WAIT", "NO TRADE"}:
        lines.append("เหตุผล: " + no_trade_reason)

    scenario = getattr(decision, "primary_scenario", {}) or {}
    conditions = scenario.get("conditions") if isinstance(scenario, dict) else []
    if isinstance(conditions, (list, tuple)) and conditions:
        lines.append("เงื่อนไขถัดไป: " + " / ".join(_compact_text(x, 90) for x in conditions[:2]))

    lines.append("รายงานนี้เป็นภาพตลาด ณ เวลาที่ระบุ ไม่ใช่คำสั่งซื้อขายอัตโนมัติ")
    return _clip_utf16("\n".join(lines))


def format_daily_plan_digest(
    plan: dict,
    *,
    decision: object | None = None,
) -> str:
    """Render the dedicated Daily Plan as one compact LINE text message."""
    market = plan.get("market") if isinstance(plan.get("market"), dict) else {}
    today = plan.get("today") if isinstance(plan.get("today"), dict) else {}
    trade = plan.get("trade") if isinstance(plan.get("trade"), dict) else {}
    analyst = plan.get("analyst") if isinstance(plan.get("analyst"), dict) else {}

    action = str(getattr(decision, "action", "") or "").upper()
    if not action:
        action = str(trade.get("permission") or "NO TRADE").upper()
    action_label = {
        "BUY": "BUY",
        "SELL": "SELL",
        "WAIT": "WAIT",
        "NO TRADE": "NO TRADE",
        "NO_TRADE": "NO TRADE",
        "CONTINGENCY_ONLY": "WAIT",
    }.get(action, action)

    as_of = _format_ict(plan.get("as_of"))
    lines = [
        f"🧭 GOLD DAILY PLAN | {as_of}",
        f"ข้อมูล: {str(getattr(decision, 'data_truth', 'UNKNOWN') or 'UNKNOWN').upper()}",
        f"Bias: {_compact_text(market.get('structural_bias') or 'MIXED', 24)}",
        f"ระบบ: {action_label} · Permission: {_compact_text(trade.get('permission') or 'NO_TRADE', 24)}",
    ]

    prices = []
    for label, key in (("CFD", "cfd"), ("Futures", "futures"), ("Basis", "basis"), ("IV", "iv")):
        value = market.get(key)
        if value is not None:
            prices.append(f"{label} {_show(value)}" + ("%" if key == "iv" else ""))
    if prices:
        lines.append("ตลาด: " + " · ".join(prices))

    walls = []
    if market.get("put_wall") is not None:
        walls.append(f"Put Wall {_show(market.get('put_wall'))}")
    if market.get("call_wall") is not None:
        walls.append(f"Call Wall {_show(market.get('call_wall'))}")
    if market.get("net_gex") is not None:
        try:
            walls.append(f"Net GEX {float(market.get('net_gex')) / 1_000_000:+.1f}M USD")
        except (TypeError, ValueError):
            pass
    if walls:
        lines.append("ระดับ / Gamma: " + " · ".join(walls))

    events = today.get("events") or []
    lines.append("EVENT RISK:")
    if isinstance(events, list) and events:
        for row in events[:3]:
            if not isinstance(row, dict):
                continue
            values = []
            for label, key in (("Actual", "actual"), ("Fcst", "forecast"), ("Prev", "previous")):
                if row.get(key) not in (None, ""):
                    values.append(f"{label} {_compact_text(row.get(key), 32)}")
            gold_bias = _compact_text(row.get("gold_bias"), 44)
            detail = " · " + " / ".join(values) if values else ""
            if gold_bias and gold_bias.upper() not in {"UNKNOWN", "MIXED"}:
                detail += f" · Gold {gold_bias}"
            lines.append(
                f"• {_compact_text(row.get('event_time_ict') or _format_ict(row.get('event_time')), 28)}"
                f" · {_compact_text(row.get('impact') or 'UNKNOWN', 16)}"
                f" · {_compact_text(row.get('headline') or 'ข่าวไม่มีหัวข้อ', 110)}{detail}"
            )
    else:
        lines.append("• ไม่พบ high-impact scheduled event ที่ยืนยันได้")

    reason = _compact_text(getattr(decision, "no_trade_reason", ""), 150)
    if reason and action in {"WAIT", "NO TRADE"}:
        lines.append("เหตุผลที่ยังไม่เปิดสถานะ: " + reason)

    scenarios = []
    for label, key in (("Bull", "bull_case"), ("Bear", "bear_case"), ("Sideway", "sideway_case")):
        value = _compact_text(analyst.get(key), 130)
        if value:
            scenarios.append(f"{label}: {value}")
    if scenarios:
        lines.append("SCENARIOS: " + " | ".join(scenarios))

    lines.append("รอให้เงื่อนไขและ Risk Gate ยืนยันก่อนดำเนินการทุกครั้ง")
    return _clip_utf16("\n".join(lines))


def _deliver_customer_messages(
    messages: list[dict],
    *,
    token: str,
    recipient_ids: list[str] | None,
    public_broadcast: bool,
    group_id: str | None,
    audit_callback: Callable[[str, str, int, str | None], None] | None,
    label: str,
) -> None:
    """Deliver a pre-rendered customer bundle with the existing recipient policy."""
    if not messages:
        return
    errors: list[str] = []
    quota_exhausted = False
    recipients = sorted({str(value).strip() for value in (recipient_ids or []) if str(value).strip()})

    if recipients:
        for recipient_id in recipients:
            sent_messages = 0
            for start in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
                chunk = messages[start:start + MAX_MESSAGES_PER_REQUEST]
                try:
                    _post_push(token, recipient_id, chunk)
                    sent_messages += len(chunk)
                    time.sleep(0.5)
                except Exception as exc:
                    if _is_monthly_limit_error(exc):
                        print(f"⏭️ ข้าม LINE ที่เหลือ: LINE OA monthly message limit reached ({label})")
                        quota_exhausted = True
                        break
                    errors.append(f"{recipient_id}: {exc}")
                    print(f"❌ ส่ง LINE {label} ล้มเหลวให้ {recipient_id}: {exc}")
            if audit_callback:
                complete = sent_messages == len(messages)
                audit_callback(
                    "SENT" if complete else "PARTIAL" if sent_messages else "FAILED",
                    recipient_id,
                    sent_messages,
                    None if complete else f"DELIVERY_INCOMPLETE:{sent_messages}/{len(messages)}",
                )
            if quota_exhausted:
                break
    elif public_broadcast:
        for start in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
            try:
                _post_broadcast(token, messages[start:start + MAX_MESSAGES_PER_REQUEST])
                time.sleep(0.5)
            except Exception as exc:
                if _is_monthly_limit_error(exc):
                    print(f"⏭️ ข้าม LINE ที่เหลือ: LINE OA monthly message limit reached ({label})")
                    quota_exhausted = True
                    break
                errors.append(str(exc))
                print(f"❌ ส่ง LINE broadcast {label} ล้มเหลว: {exc}")
    else:
        print(f"⏭️ ข้าม LINE {label}: ไม่มี authorized recipient และ public broadcast ไม่ได้เปิด")

    if group_id and not quota_exhausted:
        try:
            for start in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
                _post_push(token, group_id, messages[start:start + MAX_MESSAGES_PER_REQUEST])
                time.sleep(0.5)
        except Exception as exc:
            if _is_monthly_limit_error(exc):
                print(f"⏭️ ข้าม LINE group {label}: LINE OA monthly message limit reached")
                quota_exhausted = True
            else:
                errors.append(f"group:{group_id}: {exc}")
                print(f"❌ ส่ง LINE group {label} ล้มเหลว: {exc}")

    if errors:
        raise RuntimeError(f"LINE {label} delivery failed: " + " | ".join(errors))


def send_daily_plan(
    plan: dict,
    *,
    parsed: dict | None = None,
    ai_result: dict | None = None,
    decision: object | None = None,
    recipient_ids: list[str] | None = None,
    public_broadcast: bool = False,
    group_id: str | None = None,
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
) -> None:
    """Send the dedicated mobile-first Daily Plan (one text message, no chart pack)."""
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN ไม่ได้ตั้งค่า")
    if decision is None and parsed is not None:
        decision = build_decision_object(parsed, ai_result or {})
    message = format_daily_plan_digest(plan, decision=decision)
    _deliver_customer_messages(
        [_text_message(message)],
        token=token,
        recipient_ids=recipient_ids,
        public_broadcast=public_broadcast,
        group_id=group_id,
        audit_callback=audit_callback,
        label="DAILY PLAN",
    )


def send(
    parsed: dict,
    ai_result: dict,
    screenshot_url: str | None = None,
    gamma_table_url: str | None = None,
    gamma_table_full_url: str | None = None,
    recipient_ids: list[str] | None = None,
    public_broadcast: bool = False,
    group_id: str | None = None,
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
) -> None:
    """Send one compact LINE digest and at most one primary chart image."""
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN ไม่ได้ตั้งค่า")

    decision = build_decision_object(parsed, ai_result)
    digest = format_compact_digest(parsed, ai_result, decision=decision)
    messages = [_text_message(digest)]

    # Prefer the source OI screenshot as the single customer-facing visual;
    # fall back to the compact Gamma overview if it is unavailable.
    primary_image = next(
        (
            str(url).strip()
            for url in (screenshot_url, gamma_table_url, gamma_table_full_url)
            if str(url or "").strip().lower().startswith("https://")
        ),
        None,
    )
    if primary_image:
        messages.append(_image_message(primary_image))

    _deliver_customer_messages(
        messages,
        token=token,
        recipient_ids=recipient_ids,
        public_broadcast=public_broadcast,
        group_id=group_id,
        audit_callback=audit_callback,
        label="ANALYST DIGEST",
    )

