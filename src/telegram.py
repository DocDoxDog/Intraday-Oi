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
    brief_style,
    build_decision_object,
    render_market_analysis_card,
    render_trade_plan_card,
)
from src.market_state import desk_note_schedule
from src.telegram_delivery import post_json_with_retry, post_multipart_with_retry
from src.recipient_memory import forget_cached_chat_id, quarantine_chat_id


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
    text = str(text or "")
    if not text.strip():
        return []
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
        return render_market_analysis_card(decision, allow_brief=True)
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
    """Render a safe unified analysis card when the primary wrapper fails."""
    try:
        decision = ai_result.get("_decision_object_internal") or build_decision_object(parsed, ai_result)
        return render_market_analysis_card(decision, allow_brief=True)
    except Exception:
        observed = parsed.get("observed_at") or parsed.get("retrieved_at")
        schedule = ai_result.get("desk_note_context") or desk_note_schedule(observed)
        slot = str(schedule.get("slot") or "-")
        valid_until = str(ai_result.get("valid_until_label") or schedule.get("valid_until_label") or "-")
        cfd = _show(parsed.get("cfd_price"))
        fut = _show(parsed.get("future_price"))
        basis = _show(parsed.get("basis_diff"))
        iv = _show(parsed.get("vol"))
        dte = _show(parsed.get("dte"))
        return "\n".join([
            "<b>OI BOT:</b>",
            f"📊 <b>XAUUSD MARKET ANALYSIS — {slot}</b>",
            "<b>สถานะตลาด:</b> Data Degraded · <b>คำสั่งตอนนี้:</b> รอ · <b>ความมั่นใจ:</b> ต่ำ",
            _escape(f"CFD {cfd} · Futures {fut} · Basis {basis} · IV {iv}% · DTE {dte}d"),
            "ข้อมูลพร้อมบางส่วน แต่ระบบไม่สามารถสร้างบทสรุปที่ตรวจสอบแล้วได้ จึงงดเปิดสถานะใหม่",
            _escape(f"แผนหมดอายุ: {valid_until}"),
        ])

def _fallback_trade_plan_message(parsed: dict, ai_result: dict) -> str:
    """Render a safe unified trade-plan card when the primary wrapper fails."""
    try:
        decision = ai_result.get("_decision_object_internal") or build_decision_object(parsed, ai_result)
        return render_trade_plan_card(decision)
    except Exception:
        return (
            "<b>🎯 XAUUSD TRADE PLAN</b>\n"
            "สถานะ: NO TRADE\n"
            "ยังไม่เปิดสถานะใหม่จนกว่าระบบจะสร้างแผนที่ตรวจสอบได้"
        )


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
        # Write the persistent quarantine record explicitly before pruning the
        # degraded recipient cache. The same absolute path is used by Actions
        # to encrypt/cache the record between ephemeral runners.
        persisted = quarantine_chat_id(chat_id)
        changed = forget_cached_chat_id(chat_id)
        print(
            "🧹 Telegram recipient quarantined after permanent API rejection "
            f"(persisted={persisted}, cache_removed={changed}) reason={type(exc).__name__}",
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
    for cid in [str(x).strip() for x in chat_ids if str(x).strip()]:
        sent_messages = 0
        try:
            for chunk in _chunk(news_text):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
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
    for cid in [str(x).strip() for x in chat_ids if str(x).strip() and str(x).strip() not in already_sent]:
        sent_messages = 0
        try:
            for chunk in _chunk(message):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
                time.sleep(0.25)

            already_sent.add(cid)
            delivery_state["customer_news_card_sent_for"] = sorted(already_sent)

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


def _render_unified_customer_messages(
    parsed: dict,
    ai_result: dict,
    decision: DecisionObject,
    *,
    include_news: bool = True,
) -> tuple[str, str, str]:
    """Render one paragraph-style Market Analysis, one deterministic Trade Plan, and gated news."""
    from src.market_analyst_v4 import render_customer_report

    try:
        analysis_message, trade_plan_message = render_customer_report(
            parsed, ai_result, decision
        )
    except Exception as exc:
        print(
            f"⚠️ Customer report renderer failed: {type(exc).__name__}: {exc}; "
            "using fail-closed report and trade plan",
            flush=True,
        )
        as_of = decision.as_of_ict or "--:--"
        analysis_message = "\n".join([
            "<b>OI BOT:</b>",
            f"🏛️ <b>XAUUSD ANALYSIS — {as_of} น.</b>",
            "<b>สถานะตลาด:</b> ข้อมูลยังไม่พร้อม · <b>คำสั่งตอนนี้:</b> NO TRADE · <b>ความมั่นใจ:</b> ต่ำ",
            "รอบนี้ระบบไม่สามารถสร้างบทวิเคราะห์ที่ผ่านการตรวจสอบได้ จึงไม่ใช้ข้อความเก่าหรือข้อมูลสำรองมาสรุปแทน",
            "กรุณารอรอบวิเคราะห์ใหม่ก่อนพิจารณาเปิดสถานะ",
        ])
        trade_plan_message = "\n".join([
            f"🎯 <b>XAUUSD TRADE PLAN — {as_of} น.</b>",
            "<b>สถานะ:</b> งดเปิดสถานะใหม่ — Customer Report renderer ทำงานไม่สำเร็จ",
            "ไม่แสดง Entry, SL หรือ TP จากรอบที่สร้างรายงานไม่สมบูรณ์",
        ])

    # A missing Trade Plan is never a valid customer-facing outcome. If the
    # report renderer accidentally returns an empty section, rebuild the
    # fail-closed status/ticket from the same canonical DecisionObject.
    if not str(trade_plan_message or "").strip():
        print(
            "🟠 Customer Trade Plan renderer returned empty; rebuilding status card from DecisionObject",
            flush=True,
        )
        trade_plan_message = render_trade_plan_card(decision)
    if not str(trade_plan_message or "").strip():
        trade_plan_message = "\n".join([
            f"🎯 <b>XAUUSD TRADE PLAN — {decision.as_of_ict} น.</b>",
            "<b>สถานะ:</b> NO TRADE — REPORT FALLBACK",
            "<b>คำสั่งใหม่:</b> ไม่มี",
            "ระบบไม่สามารถยืนยันแผนที่ผ่าน validation ได้ จึงไม่แสดง Entry / SL / TP",
        ])

    # Customer delivery is intentionally limited to two text messages.
    # News and economic releases are incorporated into narrative.market_analysis;
    # render_macro_news remains available for explicit event-alert workflows.
    _ = include_news
    news_message = ""
    return analysis_message, trade_plan_message, news_message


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
    extra_cards: list[tuple[str, bytes, str]] | None = None,
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
    recipient_success_callback: Callable[[str], None] | None = None,
    include_news: bool = True,
) -> None:
    """Send two customer text reports followed by four fixed-order charts.

    1. Unified XAUUSD Market Analysis (including macro/news)
    2. Deterministic XAUUSD Trade Plan
    3. Four charts: QuikStrike OI, Market Story, H1 Story, Price Action

    Gamma table generation and data remain available internally but are not
    part of customer delivery. Both reports use one DecisionObject per cycle.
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
    analysis_message, trade_plan_message, news_message = _render_unified_customer_messages(
        parsed, ai_result, decision, include_news=include_news
    )
    if decision is not None and decision.data_truth == "FRESH":
        from src.llm_note import desk_commentary

        analysis_message += desk_commentary(analysis_message, parsed)
    print(
        "📦 Customer report versions: analyst=market-analyst-v5 "
        "renderer=telegram-unified-market-story-v5",
        flush=True,
    )
    errors: list[str] = []
    brief = brief_style()
    brief_map: bytes | None = None
    if brief and decision is not None:
        try:
            from src.decision_map_chart import render_decision_map
            brief_map = render_decision_map(decision)
        except Exception as exc:  # noqa: BLE001 - optional chart failure must not block message delivery.
            print(f"🟠 Decision map render failed: {type(exc).__name__}: {exc}", flush=True)
    for cid in chat_ids:
        sent_messages = 0
        photo_failures: list[str] = []
        try:
            # 1. Paragraph-style Market Analysis
            for chunk in _chunk(analysis_message):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
                time.sleep(0.25)

            # 2. Deterministic XAUUSD Trade Plan (not part of the brief style)
            for chunk in ([] if brief else _chunk(trade_plan_message)):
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

            # 4. Customer charts — fixed four-image order.
            # Gamma table inputs/generators are intentionally retained but not delivered.
            photo_jobs = [
                (screenshot_bytes, screenshot_url, "QUIKSTRIKE OI — Source Screenshot"),
                (market_story_bytes or volatility_profile_bytes, None, "GOLD MARKET STORY — Price Journey & Positioning"),
                (market_story_h1_bytes, None, "GOLD MARKET STORY H1 — Context & Positioning"),
                (smc_chart_bytes, None, "GOLD PRICE ACTION — MARKET STRUCTURE"),
            ]

            photo_requested = any(image_bytes or image_url for image_bytes, image_url, _ in photo_jobs)
            if brief:
                photo_jobs = [(brief_map, None, "XAUUSD DECISION MAP")] if brief_map else []
                photo_requested = bool(photo_jobs)
            else:
                photo_jobs += [(png, None, caption) for _, png, caption in (extra_cards or [])]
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
            # The notification cooldown tracks successful delivery of the
            # text analysis/plan, not completion of every optional chart. A
            # missing screenshot must remain PARTIAL in the audit, but must not
            # cause the same text report to be resent on every heartbeat.
            if recipient_success_callback and sent_messages > 0:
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

    if errors:
        raise RuntimeError("Telegram delivery failed for one or more recipients: " + " | ".join(errors))
