"""LINE delivery for the GOLD Market Analyst."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests
from typing import Callable

from src.customer_narrative import build_customer_narrative, _friendly_bias, _friendly_regime
from src.telegram import _format_analysis_message as _format_desk_note_message, _format_trade_plan_message as _format_desk_trade_plan_message


LINE_BROADCAST_API = "https://api.line.me/v2/bot/message/broadcast"
LINE_PUSH_API = "https://api.line.me/v2/bot/message/push"
MAX_MESSAGES_PER_REQUEST = 5


def _text_message(text: str) -> dict:
    return {"type": "text", "text": text[:5000]}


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


def format_message(parsed: dict, ai_result: dict) -> str:
    """Use the same time-aware Desk Note narrative as Telegram."""
    formatted = _format_desk_note_message(parsed, ai_result)
    return re.sub(r"<[^>]+>", "", formatted)


def narrative_regime(value: object) -> str:
    return _friendly_regime(value)


def narrative_bias(value: object) -> str:
    return _friendly_bias(value)


def _levels_message(parsed: dict, ai_result: dict) -> str:
    raw = parsed.get("raw_series") or {}
    gamma = raw.get("multi_expiry_gamma") or {}
    zones = raw.get("multi_expiry_gamma_zones") or {}
    levels = ai_result.get("levels") or {}
    scenarios = ai_result.get("scenarios") or {}
    show = lambda v: _show(v)
    return "\n".join([
        "KEY LEVELS (CFD)",
        f"🔴 ต้านไกล: {show(levels.get('resistance_far'))}",
        f"🔴 ต้านหลัก: {show(levels.get('resistance_main'))}",
        f"🟠 ต้านใกล้: {show(levels.get('resistance_current'))}",
        f"🟢 รับใกล้: {show(levels.get('support_current'))}",
        f"🟢 รับหลัก: {show(levels.get('support_main'))}",
        f"🟢 รับลึก: {show(levels.get('support_deep'))}",
        "",
        "GAMMA TERM STRUCTURE",
        f"{len(gamma.get('columns') or [])} expirations | "
        f"+GEX zone {show(zones.get('highest_positive_gamma'))} | "
        f"-GEX zone {show(zones.get('highest_negative_gamma'))}",
        "",
        "SCENARIOS",
        f"🟢 Bull — {scenarios.get('bull') or '-'}",
        f"🔴 Bear — {scenarios.get('bear') or '-'}",
        f"🟡 Sideway — {scenarios.get('sideway') or '-'}",
        "",
        "CASE MAP",
        f"BASE — {ai_result.get('base_case') or '-'}",
        f"ALT — {ai_result.get('alternative_case') or '-'}",
        f"INVALIDATION — {ai_result.get('invalidation_case') or '-'}",
    ])


def _trade_plan_message(parsed: dict, ai_result: dict) -> str:
    """Reuse the same execution-gated customer trade contract as Telegram."""
    return re.sub(r"<[^>]+>", "", _format_desk_trade_plan_message(parsed, ai_result))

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
    message = [_text_message(plain)]

    if recipient_ids:
        errors: list[str] = []
        for recipient_id in sorted({str(x).strip() for x in recipient_ids if str(x).strip()}):
            try:
                _post_push(token, recipient_id, message)
                if audit_callback:
                    audit_callback("SENT", recipient_id, 1, None)
                print(f"✅ ส่ง LINE NEWS PUSH สำเร็จให้ {recipient_id}")
            except Exception as exc:
                if audit_callback:
                    audit_callback("FAILED", recipient_id, 0, str(exc))
                errors.append(f"{recipient_id}: {exc}")
                print(f"⚠️ LINE NEWS PUSH ล้มเหลวให้ {recipient_id}: {exc}")
        if errors:
            raise RuntimeError("LINE news delivery failed: " + " | ".join(errors))
        return

    if not public_broadcast:
        print("⏭️ ข้าม LINE NEWS: ไม่มี authorized recipient และ public broadcast ไม่ได้เปิด")
        return

    _post_broadcast(token, message)
    print("✅ ส่ง LINE NEWS public broadcast สำเร็จ")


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
    messages.extend([
        _text_message(format_message(parsed, ai_result)),
        _text_message(_levels_message(parsed, ai_result)),
        _text_message(_trade_plan_message(parsed, ai_result)),
    ])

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
