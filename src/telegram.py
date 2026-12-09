"""Telegram delivery and presentation for the GOLD Market Analyst."""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import requests

from src.customer_briefing import render_market_commentary, render_trade_plan, render_macro_news
from src.decision_object import (
    DecisionObject,
    build_decision_object,
    render_market_analysis_card,
    render_trade_plan_card,
)
from src.market_state import desk_note_schedule
from src.telegram_delivery import post_json_with_retry, post_multipart_with_retry
from src.recipient_memory import forget_cached_chat_id


TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_PHOTO_API = "https://api.telegram.org/bot{token}/sendPhoto"
BANGKOK_TZ = timezone(timedelta(hours=7))
MAX_MESSAGE_LEN = 3900


def _thai_datetime_str(dt: datetime | None = None) -> str:
    months = [
        "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
        "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
    ]
    dt = (dt or datetime.now(timezone.utc)).astimezone(BANGKOK_TZ)
    return f"วันที่ {dt.day} {months[dt.month]} {dt.year + 543} | เวลา {dt:%H:%M} น."


def _escape(value: object) -> str:
    return html.escape(str(value or "-"), quote=False)


def _show(value: object, digits: int = 2) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, (int, float)):
        return f"{float(value):,.{digits}f}"
    text = str(value).strip()
    try:
        return f"{float(text):,.{digits}f}"
    except ValueError:
        return text


def _text(value: object) -> str:
    return str(value or "-").strip()


def _chunk(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return chunks


def _clean_article_text(value: object) -> str:
    """Remove raw telemetry/data-dump fragments from the customer article."""
    text = str(value or "").strip()
    if not text:
        return ""
    kept: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if re.match(r"^(?:1H|2H|TODAY|YESTERDAY)\s*:", paragraph, flags=re.IGNORECASE):
            continue
        if re.match(r"^(?:OI|GEX|IV|TECHNICAL|MACRO|NEWS)\s*:", paragraph, flags=re.IGNORECASE):
            continue
        kept.append(paragraph)
    unique: list[str] = []
    seen: set[str] = set()
    for paragraph in kept:
        key = re.sub(r"\s+", " ", paragraph).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(paragraph)
    return "\n\n".join(unique)


def _single_line(value: object) -> str:
    """Flatten analyst prose into one Desk Note line without raw telemetry."""  # [run-live] verify placeholder filter
    text = _clean_article_text(value)
    text = re.sub(r"(?:^|\n)(?:NOW|CHANGE|CAUSE|CONFLICT|ACTION)\s*[:\-]?", " ", text, flags=re.IGNORECASE)
    # Customer-facing copy must never expose unresolved telemetry placeholders.
    text = re.sub(r"\bUNKNOWN\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bN/?A\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*บริเวณ\s*(?=แล้ว|และ|แต่|ก่อน|หลัง|$)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _note_levels(parsed: dict, ai_result: dict) -> tuple[list[float], list[float]]:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    market_map = ai_result.get("market_map") or {}
    level_sources = [
        market_map.get("R1"), market_map.get("R2"),
        market_map.get("S1"), market_map.get("S2"),
        (state.get("levels") or {}).get("resistance_current"),
        (state.get("levels") or {}).get("support_current"),
        (state.get("levels") or {}).get("resistance_main"),
        (state.get("levels") or {}).get("support_main"),
        (state.get("levels") or {}).get("gamma_wall_up_next"),
        (state.get("levels") or {}).get("gamma_wall_down_next"),
        *((state.get("levels") or {}).get("gamma_wall_up_chain") or [])[:3],
        *((state.get("levels") or {}).get("gamma_wall_down_chain") or [])[:3],
    ]
    resist = []
    support = []
    current = parsed.get("cfd_price")
    try:
        current_f = float(current) if current is not None else None
    except (TypeError, ValueError):
        current_f = None
    for value in level_sources:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if current_f is None or number > current_f:
            if number not in resist:
                resist.append(number)
        elif number < current_f:
            if number not in support:
                support.append(number)
    return sorted(resist)[:2], sorted(support, reverse=True)[:2]


def _format_analysis_message(
    parsed: dict,
    ai_result: dict,
    *,
    decision: DecisionObject | None = None,
) -> str:
    """Render Card 1 from one canonical DecisionObject when supplied."""
    if decision is None:
        decision = ai_result.get("_decision_object_internal")
    if decision is not None:
        return render_market_analysis_card(decision)
    try:
        return render_market_commentary(parsed, ai_result)
    except Exception as exc:
        print(f"⚠️ Telegram legacy commentary renderer failed: {type(exc).__name__}: {exc}", flush=True)
        return _fallback_analysis_message(parsed, ai_result)


def _format_trade_plan_message(
    parsed: dict,
    ai_result: dict,
    *,
    decision: DecisionObject | None = None,
) -> str:
    """Render Card 2 from the same canonical DecisionObject as Card 1."""
    if decision is None:
        decision = ai_result.get("_decision_object_internal")
    if decision is not None:
        return render_trade_plan_card(decision)
    try:
        return render_trade_plan(parsed, ai_result)
    except Exception as exc:
        print(f"⚠️ Telegram legacy trade-plan renderer failed: {type(exc).__name__}: {exc}", flush=True)
        return _fallback_trade_plan_message(parsed, ai_result)


def _fallback_analysis_message(parsed: dict, ai_result: dict) -> str:
    """Render a minimal deterministic customer message when narrative rendering fails."""
    observed = parsed.get("observed_at") or parsed.get("retrieved_at")
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(observed)
    slot = str(schedule.get("slot") or "-")
    valid_until = str(ai_result.get("valid_until_label") or schedule.get("valid_until_label") or "-")
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    decision = state.get("decision") or {}
    levels = state.get("levels") or {}
    cfd = _show(parsed.get("cfd_price"))
    fut = _show(parsed.get("future_price"))
    basis = _show(parsed.get("basis_diff"))
    iv = _show(parsed.get("vol"))
    dte = _show(parsed.get("dte"))
    bias = str(
        decision.get("structural_bias")
        or ai_result.get("structural_bias")
        or ai_result.get("bias")
        or "MIXED"
    ).upper()
    overview = _single_line(
        ai_result.get("market_overview")
        or ai_result.get("liquidity_story")
        or ai_result.get("what")
        or "ข้อมูลตลาดพร้อมแล้ว แต่บทวิเคราะห์ฉบับเต็มมีปัญหาชั่วคราว"
    )
    support = levels.get("support_current")
    resistance = levels.get("resistance_current")
    location = []
    if support is not None:
        location.append(f"Support {_show(support)}")
    if resistance is not None:
        location.append(f"Resistance {_show(resistance)}")
    context = " | ".join(x for x in location if x)
    lines = [
        f"<b>GOLD MARKET — {slot}</b>",
        _escape(f"CFD {cfd} | FUT. {fut} | BASIS {basis} | IV {iv}% | DTE {dte}"),
        _escape(f"Bias: {bias}"),
        _escape(overview),
    ]
    if context:
        lines.append(_escape(context))
    lines.append("⚠️ บทวิเคราะห์ฉบับเต็มขัดข้องชั่วคราว จึงใช้ deterministic fallback และยังไม่สรุปทิศทางจาก OI เพียงอย่างเดียว")
    lines.append(_escape(f"ใช้ได้ถึง: {valid_until}"))
    return "\n".join(lines)


def _fallback_trade_plan_message(parsed: dict, ai_result: dict) -> str:
    """Render a deterministic trade-plan fallback without invoking narrative code."""
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending = [
        x for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict) and x.get("entry") is not None
    ]
    if pending:
        lines = ["<b>🎯 TRADE PLAN</b>", "แผน Pending จาก execution engine:"]
        for order in pending[:4]:
            order_type = str(order.get("order_type") or "PENDING").upper()
            entry = _show(order.get("entry"))
            stop = _show(order.get("stop"))
            targets = [x for x in (order.get("targets") or []) if x is not None][:4]
            line = f"{order_type} {entry}"
            if order.get("stop") is not None:
                line += f" | SL {_escape(stop)}"
            for i, target in enumerate(targets, 1):
                line += f" | TP{i} {_escape(_show(target))}"
            lines.append(line)
        lines.append("ใช้เฉพาะเมื่อ trigger และ Risk Gate ของ execution plan ผ่าน")
        return "\n".join(lines)
    primary = execution.get("primary_setup") or {}
    if isinstance(primary, dict) and (primary.get("trigger") is not None or primary.get("entry_reference") is not None):
        entry = primary.get("trigger") or primary.get("entry_reference")
        lines = ["<b>🎯 TRADE PLAN</b>", f"รอเงื่อนไขที่ {_escape(_show(entry))}"]
        if primary.get("stop") is not None:
            lines.append(f"SL {_escape(_show(primary.get('stop')))}")
        targets = [x for x in (primary.get("targets") or []) if x is not None][:4]
        for i, target in enumerate(targets, 1):
            lines.append(f"TP{i} {_escape(_show(target))}")
        lines.append("ยังไม่ส่งคำสั่งจนกว่า execution gate จะผ่าน")
        return "\n".join(lines)
    return "<b>🎯 TRADE PLAN</b>\nยังไม่มี execution plan ที่ยืนยันได้ — รอข้อมูลรอบถัดไป"


def _format_levels_message(parsed: dict, ai_result: dict) -> str:
    """Backward-compatible key-level card for legacy callers."""
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}
    rows = (raw.get("multi_expiry_gamma") or {}).get("columns") or []
    lines = ["<b>KEY LEVELS</b>"]
    if levels.get("support_current") is not None:
        lines.append(f"SUP {_show(levels.get('support_current'))}")
    if levels.get("resistance_current") is not None:
        lines.append(f"RES {_show(levels.get('resistance_current'))}")
    if gamma.get("gamma_flip") is not None:
        lines.append(f"FLIP {_show(gamma.get('gamma_flip'))}")
    if rows:
        lines.append(f"Multi-expiry Gamma: {len(rows)} expiries")
    return "\n".join(lines)


def format_message(parsed: dict, ai_result: dict) -> str:
    return _format_analysis_message(parsed, ai_result)

def _post_with_retry(url: str, payload: dict, timeout: int = 20) -> None:
    """POST to Telegram with bounded retries and HTML-safe fallback."""
    try:
        post_json_with_retry(url, payload, timeout=timeout)
        return
    except RuntimeError as exc:
        if payload.get("parse_mode") != "HTML" or "HTTP 400" not in str(exc):
            raise

    plain_payload = dict(payload)
    plain_payload.pop("parse_mode", None)
    plain_payload["text"] = re.sub(
        r"<[^>]*>", "", str(plain_payload.get("text") or "")
    )
    post_json_with_retry(url, plain_payload, timeout=timeout)


def _is_permanent_recipient_error(exc: Exception) -> bool:
    """Return True for Telegram errors that make a cached recipient unusable."""
    text = str(exc or "").lower()
    permanent_markers = (
        "chat not found",
        "user is deactivated",
        "bot was blocked by the user",
        "forbidden: bot was kicked",
        "forbidden: the group",
        "peer_id_invalid",
    )
    return any(marker in text for marker in permanent_markers)


def _quarantine_recipient(chat_id: str, exc: Exception) -> bool:
    """Remove only stale cached IDs; active authorization remains untouched."""
    if not _is_permanent_recipient_error(exc):
        return False
    try:
        changed = forget_cached_chat_id(chat_id)
        print(
            f"🧹 Telegram recipient quarantined: {chat_id} "
            f"(cache_removed={changed}) reason={type(exc).__name__}",
            flush=True,
        )
    except Exception as cleanup_error:
        print(
            f"⚠️ Telegram recipient quarantine cleanup failed for {chat_id}: "
            f"{cleanup_error}",
            flush=True,
        )
    return True


def send_news(
    news_text: str,
    *,
    chat_ids: list[str],
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ไม่ได้ตั้งค่า")
    errors: list[str] = []
    for cid in [
        str(x).strip()
        for x in chat_ids
        if str(x).strip() and str(x).strip() not in already_sent
    ]:
        sent_messages = 0
        try:
            for chunk in _chunk(news_text):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
            already_sent.add(cid)
            delivery_state["customer_news_card_sent_for"] = sorted(already_sent)
            if audit_callback:
                audit_callback("SENT", cid, sent_messages, None)
            print(f"✅ Telegram NEWS ANNOUNCEMENT sent to {cid}")
        except Exception as exc:
            if _quarantine_recipient(cid, exc):
                if audit_callback:
                    audit_callback("QUARANTINED", cid, sent_messages, str(exc))
                continue
            if audit_callback:
                audit_callback(
                    "PARTIAL" if sent_messages > 0 else "FAILED",
                    cid,
                    sent_messages,
                    str(exc),
                )
            errors.append(f"{cid}: {exc}")
            print(f"⚠️ Telegram NEWS ANNOUNCEMENT failed for {cid}: {exc}", flush=True)
    if errors:
        raise RuntimeError("Telegram news delivery failed: " + " | ".join(errors))


def send_customer_news_card(
    parsed: dict,
    ai_result: dict,
    *,
    chat_ids: list[str],
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
    recipient_success_callback: Callable[[str], None] | None = None,
) -> None:
    """Compatibility path for Card 3 with per-recipient deduplication."""
    delivery_state = parsed.setdefault("_delivery", {})
    already_sent = {
        str(x).strip()
        for x in (delivery_state.get("customer_news_card_sent_for") or [])
        if str(x).strip()
    }
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ไม่ได้ตั้งค่า")
    message = render_macro_news(parsed, ai_result)
    if not message.strip():
        return

    errors: list[str] = []
    for cid in [str(x).strip() for x in chat_ids if str(x).strip()]:
        sent_messages = 0
        try:
            for chunk in _chunk(message):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
                time.sleep(0.25)
            if audit_callback:
                audit_callback("SENT", cid, sent_messages, None)
            if recipient_success_callback:
                try:
                    recipient_success_callback(cid)
                except Exception as callback_error:
                    print(
                        f"⚠️ Telegram macro news recipient callback failed for {cid}: {callback_error}",
                        flush=True,
                    )
            print(f"✅ Telegram MACRO NEWS CARD sent to {cid}")
        except Exception as exc:
            if _quarantine_recipient(cid, exc):
                if audit_callback:
                    audit_callback("QUARANTINED", cid, sent_messages, str(exc))
                continue
            if audit_callback:
                audit_callback(
                    "PARTIAL" if sent_messages > 0 else "FAILED",
                    cid,
                    sent_messages,
                    str(exc),
                )
            errors.append(f"{cid}: {exc}")
            print(f"⚠️ Telegram MACRO NEWS CARD failed for {cid}: {exc}", flush=True)
    if errors:
        raise RuntimeError("Telegram macro news card delivery failed: " + " | ".join(errors))

def _prepare_telegram_photo(image_bytes: bytes) -> tuple[bytes, str, str]:
    """Preserve chart text sharpness; JPEG is only a size fallback."""
    try:
        from io import BytesIO
        from PIL import Image

        source = Image.open(BytesIO(image_bytes))
        source.load()
        source.thumbnail((4500, 4500), Image.Resampling.LANCZOS)
        if source.mode not in {"RGB", "RGBA"}:
            source = source.convert("RGB")

        png_output = BytesIO()
        source.save(png_output, format="PNG", optimize=True)
        png_bytes = png_output.getvalue()
        if len(png_bytes) <= 9_500_000:
            return png_bytes, "chart.png", "image/png"

        rgb = source.convert("RGB")
        jpg_output = BytesIO()
        rgb.save(jpg_output, format="JPEG", quality=95, optimize=True)
        return jpg_output.getvalue(), "chart.jpg", "image/jpeg"
    except Exception:
        return image_bytes, "image.png", "image/png"


def _send_photo_with_fallback(token: str, chat_id: str, photo_url: str, caption: str, image_bytes: bytes | None = None) -> None:
    """Prefer direct multipart delivery so Telegram does not fetch private Supabase URLs."""
    url = TELEGRAM_PHOTO_API.format(token=token)
    if image_bytes:
        upload_bytes, filename, content_type = _prepare_telegram_photo(image_bytes)
        post_multipart_with_retry(
            url,
            data={"chat_id": chat_id, "caption": caption},
            files={"photo": (filename, upload_bytes, content_type)},
            timeout=30,
        )
        return
    response = requests.post(
        url,
        json={"chat_id": chat_id, "photo": photo_url, "caption": caption},
        timeout=20,
    )
    if response.status_code < 400:
        return
    if response.status_code != 400:
        response.raise_for_status()
    try:
        image = requests.get(photo_url, timeout=20)
        image.raise_for_status()
        upload_bytes, filename, content_type = _prepare_telegram_photo(image.content)
        post_multipart_with_retry(
            url,
            data={"chat_id": chat_id, "caption": caption},
            files={"photo": (filename, upload_bytes, content_type)},
            timeout=30,
        )
    except Exception as exc:
        raise RuntimeError(
            f"Telegram photo URL rejected HTTP 400; multipart fallback failed: {exc}"
        ) from exc


def send(
    parsed: dict,
    ai_result: dict,
    screenshot_url: str | None = None,
    chat_ids: list[str] | None = None,
    gamma_table_url: str | None = None,
    gamma_table_full_url: str | None = None,
    screenshot_bytes: bytes | None = None,
    gamma_table_bytes: bytes | None = None,
    gamma_table_full_bytes: bytes | None = None,
    volatility_profile_bytes: bytes | None = None,
    market_story_bytes: bytes | None = None,
    market_story_h1_bytes: bytes | None = None,
    smc_chart_bytes: bytes | None = None,
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
    recipient_success_callback: Callable[[str], None] | None = None,
) -> None:
    """Send the analyst bundle in deterministic customer order.

    1. Market Analysis
    2. Trade Plan
    3. News / Event
    4. Charts

    Card 1 and Card 2 are rendered from one DecisionObject created once per
    delivery cycle. Charts remain presentation-only.
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ไม่ได้ตั้งค่า")
    if chat_ids is None:
        raise RuntimeError("ต้องระบุ chat_ids ที่ผ่านการอนุมัติจาก customer registry")

    chat_ids = [str(cid).strip() for cid in chat_ids if str(cid).strip()]
    if not chat_ids:
        raise RuntimeError("ไม่มี authorized chat_ids ให้ส่ง")

    decision = build_decision_object(parsed, ai_result)
    ai_result["_decision_object_internal"] = decision
    try:
        analysis_message = _format_analysis_message(parsed, ai_result)
    except Exception as exc:
        print(
            f"⚠️ Telegram analysis card failed: {type(exc).__name__}: {exc}; using deterministic fallback",
            flush=True,
        )
        analysis_message = _fallback_analysis_message(parsed, ai_result)
    try:
        trade_plan_message = _format_trade_plan_message(parsed, ai_result)
    except Exception as exc:
        print(
            f"⚠️ Telegram trade-plan card failed: {type(exc).__name__}: {exc}; using deterministic fallback",
            flush=True,
        )
        trade_plan_message = _fallback_trade_plan_message(parsed, ai_result)

    event_state = (parsed.get("raw_series") or {}).get("news_event") or {}
    card3_due = bool(event_state.get("customer_card_alert_actions"))
    news_message = render_macro_news(parsed, ai_result) if card3_due else ""

    # Keep the canonical object available only while renderers are called.
    # It is removed before returning so it cannot leak into persistence payloads.
    errors: list[str] = []
    for cid in chat_ids:
        sent_messages = 0
        photo_failures: list[str] = []
        try:
            # 1. Market Analysis
            for chunk in _chunk(analysis_message):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
                time.sleep(0.25)

            # 2. Trade Plan
            for chunk in _chunk(trade_plan_message):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
                time.sleep(0.25)

            # 3. News / Event
            if news_message.strip():
                for chunk in _chunk(news_message):
                    _post_with_retry(
                        TELEGRAM_API.format(token=token),
                        {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                    )
                    sent_messages += 1
                    time.sleep(0.25)
                delivery_state = parsed.setdefault("_delivery", {})
                sent_for = {
                    str(x).strip()
                    for x in (delivery_state.get("customer_news_card_sent_for") or [])
                    if str(x).strip()
                }
                sent_for.add(cid)
                delivery_state["customer_news_card_sent_for"] = sorted(sent_for)

            # 4. Charts
            photo_jobs = [
                (gamma_table_bytes, gamma_table_url, "GOLD GAMMA TABLE — Multi-Expiration"),
                (gamma_table_full_bytes, gamma_table_full_url, "GOLD GAMMA TABLE — FULL DATA"),
                (screenshot_bytes, screenshot_url, "QUIKSTRIKE OI — Source Screenshot"),
                (market_story_bytes or volatility_profile_bytes, None, "GOLD MARKET STORY — Price Journey & Positioning"),
            ]
            if market_story_h1_bytes:
                photo_jobs.append(
                    (market_story_h1_bytes, None, "GOLD MARKET STORY H1 — Context & Positioning")
                )
            photo_jobs.append(
                (smc_chart_bytes, None, "GOLD PRICE ACTION — SMC / CISD / ORB / MSNR / WYCKOFF")
            )

            photo_requested = any(image_bytes or image_url for image_bytes, image_url, _ in photo_jobs)
            for image_bytes, image_url, caption in photo_jobs:
                if not (image_bytes or image_url):
                    photo_failures.append(f"{caption}: MISSING_SOURCE")
                    print(f"⚠️ Telegram photo missing ({caption}) for {cid}", flush=True)
                    continue
                try:
                    _send_photo_with_fallback(
                        token, cid, image_url or "", caption, image_bytes=image_bytes
                    )
                except Exception as exc:
                    photo_failures.append(f"{caption}: {exc}")
                    print(f"⚠️ Telegram photo failed ({caption}) for {cid}: {exc}", flush=True)

            if audit_callback:
                audit_callback(
                    "PARTIAL" if photo_failures else "SENT",
                    cid,
                    sent_messages,
                    " | ".join(photo_failures) if photo_failures else None,
                )
            if recipient_success_callback and (not photo_requested or not photo_failures):
                try:
                    recipient_success_callback(cid)
                except Exception as callback_error:
                    print(
                        f"⚠️ recipient success callback failed for {cid}: {callback_error}",
                        flush=True,
                    )
            if photo_failures:
                print(
                    f"🟠 Telegram analyst bundle sent partially to {cid}; "
                    f"photo failures={len(photo_failures)}",
                    flush=True,
                )
            else:
                print(f"✅ Telegram unified analyst bundle sent to {cid}")
        except Exception as exc:
            if _quarantine_recipient(cid, exc):
                if audit_callback:
                    audit_callback("QUARANTINED", cid, sent_messages, str(exc))
                continue
            if audit_callback:
                audit_callback(
                    "PARTIAL" if sent_messages > 0 else "FAILED",
                    cid,
                    sent_messages,
                    str(exc),
                )
            errors.append(f"{cid}: {exc}")
            print(f"⚠️ Telegram analyst bundle failed for {cid}: {exc}", flush=True)

    ai_result.pop("_decision_object_internal", None)
    if errors:
        raise RuntimeError("Telegram delivery failed for one or more recipients: " + " | ".join(errors))
