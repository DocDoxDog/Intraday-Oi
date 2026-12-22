"""LINE delivery for the GOLD Market Analyst."""

from __future__ import annotations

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
    plain = re.sub(r"<[^>]+>", "", news_text)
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
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN ไม่ได้ตั้งค่า")

    messages: list[dict] = []
    if gamma_table_url:
        messages.append(_image_message(gamma_table_url))
    if gamma_table_full_url:
        messages.append(_image_message(gamma_table_full_url))
    if screenshot_url:
        messages.append(_image_message(screenshot_url))
    decision = build_decision_object(parsed, ai_result)
    for section in (
        format_message(parsed, ai_result, decision=decision),
        _levels_message(parsed, ai_result, decision=decision),
        _trade_plan_message(parsed, ai_result, decision=decision),
    ):
        messages.extend(_text_messages(section))

    errors: list[str] = []
    quota_exhausted = False
    if recipient_ids:
        recipient_ids = sorted({str(value).strip() for value in recipient_ids if str(value).strip()})
        for recipient_id in recipient_ids:
            sent_messages = 0
            for i in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
                chunk = messages[i:i + MAX_MESSAGES_PER_REQUEST]
                try:
                    _post_push(token, recipient_id, chunk)
                    sent_messages += len(chunk)
                    print(f"✅ ส่ง LINE push สำเร็จให้ {recipient_id} ({len(chunk)} ข้อความ)")
                except Exception as exc:
                    if _is_monthly_limit_error(exc):
                        print("⏭️ ข้าม LINE ที่เหลือ: LINE OA monthly message limit reached")
                        quota_exhausted = True
                        break
                    print(f"❌ ส่ง LINE push ล้มเหลวให้ {recipient_id}: {exc}")
                    errors.append(str(exc))
                time.sleep(0.5)
            if audit_callback:
                audit_callback(
                    "SENT" if sent_messages == len(messages) else "PARTIAL" if sent_messages > 0 else "FAILED",
                    recipient_id,
                    sent_messages,
                    None if sent_messages == len(messages) else "DELIVERY_INCOMPLETE",
                )
            if quota_exhausted:
                break
    elif public_broadcast:
        for i in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
            chunk = messages[i:i + MAX_MESSAGES_PER_REQUEST]
            try:
                _post_broadcast(token, chunk)
                print(f"✅ ส่ง LINE public broadcast สำเร็จ ({len(chunk)} ข้อความ)")
            except Exception as exc:
                if _is_monthly_limit_error(exc):
                    print("⏭️ ข้าม LINE ที่เหลือ: LINE OA monthly message limit reached")
                    quota_exhausted = True
                    break
                print(f"❌ ส่ง LINE broadcast ล้มเหลว: {exc}")
                errors.append(str(exc))
            time.sleep(0.5)
    else:
        print("⏭️ ข้าม LINE: ไม่มี authorized line_user_id และ public broadcast ไม่ได้เปิด")

    if group_id and not quota_exhausted:
        try:
            for i in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
                chunk = messages[i:i + MAX_MESSAGES_PER_REQUEST]
                _post_push(token, group_id, chunk)
                print(f"✅ ส่ง LINE group push สำเร็จ ({len(chunk)} ข้อความ)")
        except Exception as exc:
            if _is_monthly_limit_error(exc):
                print("⏭️ ข้าม LINE group push: LINE OA monthly message limit reached")
                quota_exhausted = True
            else:
                print(f"❌ ส่ง LINE group push ล้มเหลว: {exc}")
                errors.append(str(exc))

    if errors:
        raise RuntimeError(
            f"LINE delivery ล้มเหลว {len(errors)} chunk(s): " + " | ".join(errors)
        )
