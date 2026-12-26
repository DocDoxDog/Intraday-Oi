"""Low-noise Discord delivery for scheduled gold-market deep dives.

The 15-minute engine heartbeat is not a Discord notification cadence. London
and New York receive full research packets; Asia, high-impact news and material
structure changes receive compact text-only pulses.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from html.parser import HTMLParser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from zoneinfo import ZoneInfo

from src.decision_object import (
    brief_style,
    build_decision_object,
    render_market_analysis_card,
    render_trade_plan_card,
)
from src.customer_briefing import render_macro_news
from src.market_calendar import is_holiday_closed


def build_customer_narrative(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    """Compatibility surface: Discord sources Card 1 from DecisionObject."""
    decision = build_decision_object(parsed, ai_result)
    return {"commentary": render_market_analysis_card(decision)}


def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any] | None,
    ai_result: dict[str, Any],
) -> str:
    """Shared customer-language adapter backed by the canonical DecisionObject."""
    decision = build_decision_object(parsed, ai_result)
    return render_market_analysis_card(decision)

UTC = timezone.utc
ICT = ZoneInfo("Asia/Bangkok")
TOKYO = ZoneInfo("Asia/Tokyo")
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")

DEFAULT_STATE_PATH = Path(".runtime/discord_event_delivery.json")
MAX_AGE_HOURS = 72


def enabled() -> bool:
    return (
        os.environ.get("V4_DISCORD", "0").strip().lower() in {"1", "true", "yes", "on"}
        and bool(os.environ.get("DISCORD_WEBHOOK_URL", "").strip())
    )


def _state_path() -> Path:
    return Path(os.environ.get("OI_DISCORD_EVENT_STATE_PATH") or DEFAULT_STATE_PATH)


def _load_state() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return {"sent": {}, "last_signature": None}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"sent": {}, "last_signature": None}
    if not isinstance(payload, dict):
        return {"sent": {}, "last_signature": None}
    return {
        "sent": payload.get("sent") if isinstance(payload.get("sent"), dict) else {},
        "last_signature": payload.get("last_signature"),
        "last_structure_alert_at": payload.get("last_structure_alert_at"),
    }


def _save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


def _prune_sent(state: dict[str, Any], now: datetime) -> None:
    cutoff = now.astimezone(UTC) - timedelta(hours=MAX_AGE_HOURS)
    kept: dict[str, str] = {}
    for key, value in (state.get("sent") or {}).items():
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if dt.tzinfo is not None and dt >= cutoff:
            kept[str(key)] = dt.astimezone(UTC).isoformat()
    state["sent"] = kept


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(UTC)


def _now_from_parsed(parsed: dict[str, Any]) -> datetime:
    return (
        _dt(parsed.get("observed_at"))
        or _dt(parsed.get("retrieved_at"))
        or datetime.now(UTC)
    )


def _session_due(
    now: datetime,
    tz: ZoneInfo,
    hour: int,
    minute: int,
    *,
    report_delay_minutes: int = 15,
) -> bool:
    """Fire once in a wide heartbeat window, 15 minutes after the local open."""
    local = now.astimezone(tz)
    if local.weekday() >= 5:
        return False
    opened = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    report_at = opened + timedelta(minutes=report_delay_minutes)
    elapsed = (local - report_at).total_seconds() / 60.0
    return 0.0 <= elapsed < 30.0


def _session_events(now: datetime) -> list[dict[str, str]]:
    events: list[dict[str, str]] = []
    if is_holiday_closed(now):
        return events
    # Tokyo 09:00 JST. Send a compact Asia pulse after the first 15 minutes.
    if _session_due(now, TOKYO, 9, 0):
        events.append({"kind": "session", "name": "ASIA", "label": "🌏 ASIA SESSION PULSE"})
    # London 08:00 local; the full deep dive is timed for 08:15 local.
    if _session_due(now, LONDON, 8, 0):
        events.append({"kind": "session", "name": "LONDON", "label": "🇬🇧 LONDON DEEP-DIVE"})
    # New York 09:30 local; the full deep dive is timed for 09:45 local.
    if _session_due(now, NEW_YORK, 9, 30):
        events.append({"kind": "session", "name": "NEW_YORK", "label": "🇺🇸 NEW YORK DEEP-DIVE"})
    return events


def _market_signature(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    decision = state.get("decision") or {}
    gamma = state.get("gamma") or {}
    levels = state.get("levels") or {}
    liquidity = state.get("liquidity") or {}
    squeeze = (raw.get("market_psychology") or {}).get("squeeze") or {}

    price = parsed.get("cfd_price")
    support = levels.get("support_current")
    resistance = levels.get("resistance_current")
    try:
        p = float(price)
        s = float(support) if support is not None else None
        r = float(resistance) if resistance is not None else None
        price_zone = "ABOVE" if r is not None and p >= r else "BELOW" if s is not None and p <= s else "INSIDE"
    except (TypeError, ValueError):
        price_zone = "UNKNOWN"

    try:
        gex = float(gamma.get("net_gex"))
        gamma_regime = "POSITIVE" if gex > 0 else "NEGATIVE" if gex < 0 else "NEUTRAL"
    except (TypeError, ValueError):
        gamma_regime = "UNKNOWN"

    return "|".join(
        [
            str(decision.get("structural_bias") or "UNKNOWN").upper(),
            str((ai_result.get("trade_plan") or {}).get("direction") or "UNKNOWN").upper(),
            price_zone,
            gamma_regime,
            str(liquidity.get("gate") or "UNKNOWN").upper(),
            str(squeeze.get("status") or "UNKNOWN").upper(),
        ]
    )


def _is_material_structure_change(previous: Any, current: Any) -> bool:
    """Only alert Discord when a state change can materially alter the market thesis."""
    old = str(previous or "").split("|")
    new = str(current or "").split("|")
    if len(old) != 6 or len(new) != 6:
        return False

    old_bias, new_bias = old[0], new[0]
    if new_bias in {"BULLISH", "BEARISH"} and new_bias != old_bias:
        return True

    old_direction, new_direction = old[1], new[1]
    if new_direction in {"BUY", "SELL", "LONG", "SHORT"} and new_direction != old_direction:
        return True

    old_zone, new_zone = old[2], new[2]
    if new_zone in {"ABOVE", "BELOW"} and new_zone != old_zone:
        return True

    old_gamma, new_gamma = old[3], new[3]
    if {old_gamma, new_gamma} == {"POSITIVE", "NEGATIVE"}:
        return True

    old_liquidity, new_liquidity = old[4], new[4]
    if new_liquidity == "SWEEP_DETECTED" and old_liquidity != new_liquidity:
        return True

    old_squeeze, new_squeeze = old[5], new[5]
    if "SQUEEZE" in new_squeeze and "SQUEEZE" not in old_squeeze:
        return True

    return False


def _event_severity(action: dict[str, Any]) -> str:
    """Read explicit, upstream severity; absent/unknown severity is not a Discord alert."""
    for key in ("impact_tier", "impact", "event_priority", "severity"):
        value = str(action.get(key) or "").strip().upper()
        if value in {"CRITICAL", "HIGH"}:
            return value
    return "LOW"


def build_event_plan(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    event_actions: list[dict[str, Any]] | None = None,
    *,
    now: datetime | None = None,
    state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    current = now or _now_from_parsed(parsed)
    memory = state or {"sent": {}, "last_signature": None}
    plan: list[dict[str, Any]] = []

    for item in _session_events(current):
        local_date = current.astimezone(ICT).date().isoformat()
        plan.append(
            {
                "key": f"session:{item['name']}:{local_date}",
                "title": item["label"],
                "context": item["name"],
            }
        )

    # Discord gets one useful pre-news snapshot and one first post-news snapshot.
    # RELEASE/LOCK remain available to Telegram's existing lifecycle delivery.
    actions = event_actions or []
    preferred = {"PRE_T15": 0, "POST_T5": 1, "BREAKING": 2}
    selected: dict[str, dict[str, Any]] = {}
    for action in actions:
        phase = str(action.get("event_phase") or "").upper()
        if phase not in preferred or _event_severity(action) != "CRITICAL":
            continue
        existing = selected.get(phase)
        if existing is None or float(action.get("news_score") or 0) > float(existing.get("news_score") or 0):
            selected[phase] = action

    for phase, action in selected.items():
        event_key = str(
            action.get("event_key")
            or action.get("external_id")
            or action.get("headline")
            or "event"
        )
        plan.append(
            {
                "key": f"news:{event_key}:discord",
                "title": "📰 PRE-NEWS" if phase == "PRE_T15" else "⚡ POST-NEWS" if phase == "POST_T5" else "🚨 BREAKING NEWS",
                "context": phase,
                "action": action,
            }
        )

    signature = _market_signature(parsed, ai_result)
    previous = memory.get("last_signature")
    local_date = current.astimezone(ICT).date().isoformat()
    sent = memory.get("sent") if isinstance(memory.get("sent"), dict) else {}
    today_structure = [
        (key, value)
        for key, value in sent.items()
        if str(key).startswith(f"structure:{local_date}:")
    ]
    try:
        cooldown_minutes = int(os.environ.get("OI_DISCORD_STRUCTURE_COOLDOWN_MINUTES", "240"))
    except (TypeError, ValueError):
        cooldown_minutes = 240
    cooldown_minutes = min(720, max(60, cooldown_minutes))
    last_structure = _dt(memory.get("last_structure_alert_at"))
    if last_structure is None:
        sent_times = [_dt(value) for _, value in sent.items() if str(_).startswith("structure:")]
        valid_times = [value for value in sent_times if value is not None]
        last_structure = max(valid_times) if valid_times else None
    cooldown_clear = (
        last_structure is None
        or (current - last_structure).total_seconds() >= cooldown_minutes * 60
    )
    # Keep Discord useful, not noisy: at most two text-only structure changes
    # per Bangkok calendar day, with a four-hour default cooldown. If a deep
    # dive succeeds in this heartbeat, its full report will coalesce the pulse.
    if (
        _is_material_structure_change(previous, signature)
        and cooldown_clear
        and len(today_structure) < 2
    ):
        plan.append(
            {
                "key": f"structure:{local_date}:{signature}",
                "title": "🚨 MARKET STRUCTURE CHANGE",
                "context": "STRUCTURE_CHANGE",
                "signature": signature,
            }
        )
    return plan


def _format_header(parsed: dict[str, Any], context: str) -> str:
    current = _now_from_parsed(parsed).astimezone(ICT)
    return f"**{context}** · ทองคำ ณ {current:%H:%M} ICT"

def _context_note(item: dict[str, Any]) -> str:
    action = item.get("action")
    if not action:
        return ""
    headline = str(action.get("headline") or "").strip()
    phase = str(action.get("event_phase") or "").upper()
    event_time = str(action.get("event_time") or "").strip()
    if not headline and not event_time:
        return ""
    parts = []
    if headline:
        parts.append(f"เหตุการณ์ที่กำลังติดตามคือ {headline}")
    if event_time:
        parts.append(f"มีกำหนดเวลา {event_time}")
    if phase:
        phase_label = {
            "PRE_T15": "ช่วงก่อนประกาศ",
            "POST_T5": "ช่วงหลังประกาศ",
            "BREAKING": "ข่าวด่วน",
        }.get(phase, phase.replace("_", " ").lower())
        parts.append(f"ขณะนี้อยู่ในช่วง{phase_label}")
    return " โดย" + " และ".join(parts) + "."


def _compact_event_text(
    parsed: dict[str, Any],
    item: dict[str, Any],
    decision: Any | None = None,
) -> str:
    """One-message text pulse for Asia, critical news and structure changes."""
    context = str(item.get("context") or "").upper()
    telemetry = getattr(decision, "telemetry", {}) or {}
    action_name = str(getattr(decision, "action", "") or "").upper()
    confidence = str(getattr(decision, "confidence", "") or "").upper()
    truth = str(getattr(decision, "data_truth", "") or "").upper()
    spot = telemetry.get("cfd") if isinstance(telemetry, dict) else None
    futures = telemetry.get("fut") if isinstance(telemetry, dict) else None
    spot = parsed.get("cfd_price") if spot is None else spot
    futures = parsed.get("future_price") if futures is None else futures
    price_line = (
        f"CFD {_fmt_price(spot)} · Futures {_fmt_price(futures)}"
        if spot is not None or futures is not None else "ราคาอ้างอิงยังไม่พร้อม"
    )

    if context in {"PRE_T15", "POST_T5", "BREAKING"}:
        event = item.get("action") or {}
        headline = str(event.get("headline") or event.get("title") or "ข่าวสำคัญ").strip()
        phase = str(event.get("event_phase") or context).upper()
        currency = str(event.get("currency") or event.get("ccy") or "").strip().upper()
        source = str(event.get("source") or "").strip()
        event_time = str(
            event.get("event_time")
            or event.get("scheduled_at_utc")
            or event.get("scheduled_time")
            or ""
        ).strip()
        calendar = event.get("calendar") if isinstance(event.get("calendar"), dict) else {}
        values = []
        for label, key in (("Actual", "actual"), ("Forecast", "forecast"), ("Previous", "previous")):
            value = event.get(key)
            if value in (None, ""):
                value = calendar.get(key)
            if value not in (None, ""):
                values.append(f"{label} {value}")
        phase_label = {
            "PRE_T15": "ก่อนประกาศประมาณ 15 นาที",
            "POST_T5": "หลังประกาศประมาณ 5 นาที",
            "BREAKING": "ข่าวด่วน",
        }.get(phase, phase)
        lines = [
            f"**{item.get('title') or '📰 IMPORTANT NEWS'}**",
            f"**{headline}**" + (f" · {currency}" if currency else ""),
            f"ระดับผลกระทบ: {str(event.get('impact_tier') or event.get('impact') or 'CRITICAL').upper()} · {phase_label}",
        ]
        if event_time:
            lines.append(f"กำหนดการ: {event_time}")
        if values:
            lines.append(" · ".join(values))
        if source:
            lines.append(f"แหล่งข้อมูล: {source}")
        gold_bias = str(event.get("gold_bias") or "").strip()
        if gold_bias:
            lines.append(f"มุมมองทองจาก metadata: {gold_bias}")
        lines.extend([price_line, f"ข้อมูลตลาด: {truth or 'ไม่ระบุ'} · คำสั่งระบบ: {action_name or 'ไม่ระบุ'} · ความเชื่อมั่น: {confidence or 'ไม่ระบุ'}"])
        lines.append("หมายเหตุ: ข่าวเป็น catalyst; รอการยืนยันจากราคา, USD และ Treasury yields ก่อนใช้แผน")
        return "\n".join(lines)

    if context == "STRUCTURE_CHANGE":
        parts = str(item.get("signature") or "").split("|")
        names = ("Structural bias", "Plan direction", "Price zone", "Gamma regime", "Liquidity", "Squeeze")
        lines = [f"**{item.get('title') or '🚨 MARKET STRUCTURE CHANGE'}**"]
        for name, value in zip(names, parts):
            lines.append(f"{name}: {value}")
        lines.extend([price_line, f"Data truth: {truth or 'UNKNOWN'} · Action: {action_name or 'WAIT'} · Confidence: {confidence or 'LOW'}"])
        lines.append("นี่คือการเปลี่ยนสถานะที่มีนัยสำคัญ ไม่ใช่สัญญาณให้เปิดออเดอร์ทันที")
        return "\n".join(lines)

    # Asia is intentionally a short pulse; it does not carry the six-chart bundle.
    decision_state = str(getattr(decision, "market_state", "") or "").strip()
    option_state = getattr(decision, "options", {}) or {}
    option_summary = option_state.get("summary") if isinstance(option_state, dict) else ""
    lines = [
        f"**{item.get('title') or '🌏 ASIA SESSION PULSE'}**",
        price_line,
        f"Market state: {decision_state or 'ยังไม่มีข้อสรุป'}",
        f"Data truth: {truth or 'UNKNOWN'} · Action: {action_name or 'WAIT'} · Confidence: {confidence or 'LOW'}",
    ]
    if option_summary:
        lines.append(str(option_summary))
    lines.append("Full research packet จะส่งในรอบ London และ New York")
    return "\n".join(lines)

DISCORD_MESSAGE_LIMIT = 1900          # webhook hard limit is 2000 chars; keep headroom
DISCORD_MAX_FILES = 10                # Discord allows up to 10 attachments per message
_RETRY_CAP_SECONDS = 15.0


class _DiscordMarkdownParser(HTMLParser):
    """Convert the Telegram-oriented HTML subset into native Discord Markdown."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"b", "strong"}:
            self.parts.append("**")
        elif tag in {"i", "em"}:
            self.parts.append("*")
        elif tag == "code":
            self.parts.append("`")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in {"p", "div", "ul", "ol", "h1", "h2", "h3"}:
            if self.parts and not self.parts[-1].endswith("\n"):
                self.parts.append("\n")
        elif tag == "li":
            if self.parts and not self.parts[-1].endswith("\n"):
                self.parts.append("\n")
            self.parts.append("• ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"b", "strong"}:
            self.parts.append("**")
        elif tag in {"i", "em"}:
            self.parts.append("*")
        elif tag == "code":
            self.parts.append("`")
        elif tag in {"p", "div", "li", "ul", "ol", "h1", "h2", "h3"}:
            if not self.parts or not self.parts[-1].endswith("\n"):
                self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _to_discord_markdown(value: str) -> str:
    """Translate shared Telegram HTML card markup before posting to Discord."""
    parser = _DiscordMarkdownParser()
    parser.feed(str(value or ""))
    parser.close()
    text = "".join(parser.parts)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    normalized: list[str] = []
    blank_count = 0
    for line in lines:
        if line.strip():
            normalized.append(line)
            blank_count = 0
        elif blank_count < 2:
            normalized.append("")
            blank_count += 1
    return "\n".join(normalized).strip()


def _split_message(text: str, limit: int = DISCORD_MESSAGE_LIMIT) -> list[str]:
    """Split text into <=limit chunks on paragraph, then line, then word boundaries.

    The old sender cut the article at 1900 characters and silently dropped the rest."""
    text = (text or "").strip()
    if not text:
        return []
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    def pieces(block: str, sep: str) -> list[str]:
        parts = block.split(sep)
        return [p + (sep if i < len(parts) - 1 else "") for i, p in enumerate(parts)]

    for para in pieces(text, "\n\n"):
        if len(current) + len(para) <= limit:
            current += para
            continue
        flush()
        if len(para) <= limit:
            current = para
            continue
        for line in pieces(para, "\n"):
            if len(current) + len(line) <= limit:
                current += line
                continue
            flush()
            if len(line) <= limit:
                current = line
                continue
            for word in pieces(line, " "):
                while len(word) > limit:           # one unbroken token longer than limit
                    if current:
                        flush()
                    chunks.append(word[:limit])
                    word = word[limit:]
                if len(current) + len(word) > limit:
                    flush()
                current += word
    flush()
    return chunks


def _retry_delay(response: Any, attempt: int) -> float:
    delay = None
    try:
        delay = float(response.json().get("retry_after"))
    except Exception:
        pass
    if delay is None:
        try:
            delay = float(response.headers.get("Retry-After"))
        except (TypeError, ValueError, AttributeError):
            delay = None
    if delay is None:
        delay = 1.5 * (attempt + 1)
    return max(0.0, min(delay, _RETRY_CAP_SECONDS))


def _prepare_discord_attachment(name: str, image_bytes: bytes) -> bytes:
    """Keep Discord image attachments lossless and report their real pixel size.

    The renderer is responsible for resolution. This final layer must never resize
    or JPEG-compress chart pixels; it only validates PNG data and losslessly
    re-encodes it when possible.
    """
    try:
        from io import BytesIO
        from PIL import Image

        source = Image.open(BytesIO(image_bytes))
        source.load()
        width, height = source.size
        if width < 2400:
            print(f"⚠️ Discord image resolution low: {name}={width}x{height}", flush=True)
        else:
            print(f"✅ Discord image resolution: {name}={width}x{height}", flush=True)

        if source.mode not in {"RGB", "RGBA", "L", "LA"}:
            source = source.convert("RGBA")
        out = BytesIO()
        source.save(out, format="PNG", optimize=True, compress_level=9)
        return out.getvalue()
    except Exception as exc:
        # Never block live delivery because the optional quality audit failed.
        print(f"🟠 Discord image quality pass skipped for {name}: {type(exc).__name__}: {exc}", flush=True)
        return image_bytes


def _post_webhook(
    content: str,
    files: list[tuple[str, bytes]] | None = None,
    *,
    max_attempts: int = 3,
) -> None:
    """POST one webhook message. Retries 429 (honouring retry_after) and 5xx."""
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("DISCORD_WEBHOOK_URL is not configured")
    payload = {
        "username": os.environ.get("DISCORD_USERNAME", "Intraday-Oi"),
        "content": (content or "")[:2000],
        "allowed_mentions": {"parse": []},
    }
    timeout = max(5, int(os.environ.get("DISCORD_TIMEOUT_SECONDS", "15")))
    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            if files:
                response = requests.post(
                    url,
                    data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                    files={
                        f"files[{i}]": (name, data, "image/png")
                        for i, (name, data) in enumerate(files[:DISCORD_MAX_FILES])
                    },
                    timeout=timeout,
                )
            else:
                response = requests.post(url, json=payload, timeout=timeout)
        except requests.RequestException as exc:           # network blip: retry
            last_error = exc
            if attempt + 1 < max_attempts:
                time.sleep(min(1.5 * (attempt + 1), _RETRY_CAP_SECONDS))
            continue
        status = getattr(response, "status_code", 200)
        if status == 429 or status >= 500:
            last_error = RuntimeError(f"discord HTTP {status}")
            if attempt + 1 < max_attempts:
                time.sleep(_retry_delay(response, attempt))
            continue
        response.raise_for_status()
        return
    raise last_error or RuntimeError("discord delivery failed")


def send_weekly_report(
    mode: str,
    report: str,
    *,
    now: datetime | None = None,
) -> bool:
    """Send an idempotent weekly digest, retrying only unsent chunks."""
    if not enabled():
        return False
    if mode not in {"weekly_recap", "weekly_plan"}:
        raise ValueError(f"UNKNOWN_WEEKLY_MODE:{mode}")

    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("WEEKLY_REPORT_TIME_MUST_BE_TIMEZONE_AWARE")
    current = current.astimezone(UTC)
    content = _to_discord_markdown(report)
    chunks = _split_message(content)
    if not chunks:
        return False

    iso_year, iso_week, _ = current.isocalendar()
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    report_key = f"weekly:{mode}:{iso_year}-W{iso_week:02d}:{digest}"
    state = _load_state()
    _prune_sent(state, current)
    state.setdefault("sent", {})
    delivered_any = False

    for index, chunk in enumerate(chunks, start=1):
        chunk_key = f"{report_key}:part:{index}"
        if chunk_key in state["sent"]:
            continue
        _post_webhook(chunk)
        state["sent"][chunk_key] = current.isoformat()
        _save_state(state)
        delivered_any = True

    if delivered_any:
        print(
            f"✅ Discord weekly digest delivered: {mode} "
            f"{iso_year}-W{iso_week:02d} ({len(chunks)} parts)",
            flush=True,
        )
    return delivered_any


def _fmt_price(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "—"


def format_trade_scenarios(plan: dict[str, Any] | None) -> str:
    """Compact, deterministic Discord block for conditional trade scenarios.

    Every number comes from the engine's plan; nothing is derived here except
    the distance in dollars between entry and stop."""
    orders = [o for o in ((plan or {}).get("pending_orders") or []) if isinstance(o, dict)]
    if not orders:
        return ""
    lines = ["**TRADE SCENARIOS (conditional, not orders)**"]
    for order in orders[:2]:
        side = str(order.get("side") or "").upper().replace("_SUPPORT", "")
        role = "ALT" if str(order.get("role") or "").upper().startswith("ALT") else "PRIMARY"
        kind = str(order.get("order_type") or "").replace("_", " ")
        entry, stop = order.get("entry"), order.get("stop")
        try:
            risk = f" ({abs(float(entry) - float(stop)):.1f})"
        except (TypeError, ValueError):
            risk = ""
        lines.append(f"**{role} {side}** — {kind} {_fmt_price(entry)} | SL {_fmt_price(stop)}{risk}")
        rr_values = order.get("rr") or []
        tps = []
        for idx, target in enumerate(order.get("targets") or [], start=1):
            rr = rr_values[idx - 1] if idx - 1 < len(rr_values) else None
            tps.append(f"TP{idx} {_fmt_price(target)}" + (f" ({float(rr):.1f}R)" if rr not in (None, "") else ""))
        if tps:
            lines.append("   " + " · ".join(tps))
        warning = str(order.get("risk_warning") or "").strip()
        if warning:
            lines.append(f"   ⚠️ {warning}")
        cancel = str(order.get("cancel_if") or "").strip()
        if cancel:
            lines.append(f"   ✖ ยกเลิกถ้า: {cancel}")
    return "\n".join(lines)


def _scenario_block(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    """Render the canonical execution plan; never rebuild a second plan for Discord."""
    try:
        execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
        if not execution:
            execution = ((parsed.get("raw_series") or {}).get("canonical_execution_plan") or {})
        return format_trade_scenarios(execution)
    except Exception as exc:
        print(f"🟠 Discord trade-scenario block skipped: {type(exc).__name__}: {exc}", flush=True)
        return ""


def send_event_updates(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    event_actions: list[dict[str, Any]] | None = None,
    *,
    images: list[tuple[str, bytes | None]] | None = None,
    lifecycle_state: dict[str, Any] | None = None,
) -> list[str]:
    """Send only due Discord events; return successfully delivered event keys.

    ``images`` are optional (filename, PNG bytes) charts attached to each event
    after the text. Missing/None entries are skipped."""
    if not enabled():
        return []

    now = _now_from_parsed(parsed)
    state = _load_state()
    _prune_sent(state, now)
    lifecycle_event = (lifecycle_state or {}).get("lifecycle_event") or {}
    lifecycle_key = str(lifecycle_event.get("event_key") or "").strip()
    if lifecycle_key and lifecycle_key not in state["sent"]:
        try:
            from src.plan_lifecycle_delivery import build_discord_lifecycle_payload

            payload = build_discord_lifecycle_payload(lifecycle_state or {})
            event_type = str(payload.get("event_type") or "PLAN_UPDATE")
            broker_confirmed = bool(payload.get("broker_confirmed")) and str(payload.get("execution_mode") or "").upper() == "BROKER_CONFIRMED"
            if broker_confirmed:
                execution_line = "BROKER CONFIRMED — แสดงจาก event ของโบรกเกอร์"
                fill_line = f"Avg Entry: `{payload.get('avg_entry_price') or payload.get('avg_fill_price')}` | First Fill: `{payload.get('first_fill_at')}`"
                id_line = f"Order: `{payload.get('broker_order_id')}` | Position: `{payload.get('broker_position_id')}`"
                volume_line = f"Closed: `{payload.get('closed_volume')}` | Remaining: `{payload.get('open_volume')}`"
                pnl_line = f"Realized Net P&L: `{payload.get('realized_net_pnl')}` {payload.get('currency') or ''} | Floating: `{payload.get('floating_pnl')}`"
                tp_lines = [
                    f"TP{row.get('target_index')}: `{row.get('avg_executed_price')}` · `{row.get('executed_volume')}` lot · deals={row.get('deal_count')} · {row.get('first_executed_at')}"
                    for row in payload.get("executed_targets") or []
                    if isinstance(row, dict)
                ]
                reconciliation = payload.get("reconciliation_flags") or []
                reconciliation_line = f"Reconciliation: `{reconciliation}`" if reconciliation else "Reconciliation: OK"
                outcome_line = f"Realized R: `{payload.get('realized_r_multiple') or 'ยังไม่คำนวณ'}`"
            else:
                execution_line = "PAPER PATH ONLY — OHLC แตะระดับ ไม่ใช่หลักฐานว่าเกิด Fill หรือปิดสถานะจริง"
                fill_line = "Broker Fill: NOT CONFIRMED"
                id_line = "Broker Order/Position ID: NOT AVAILABLE"
                volume_line = "Actual closed/open volume: UNKNOWN"
                pnl_line = "Actual realized/floating P&L: UNKNOWN"
                tp_lines = [f"Paper OHLC target touches: `{payload.get('hit_tps') or []}`"]
                reconciliation_line = "No broker reconciliation"
                outcome_line = "Paper outcome only; not realized R"
            text = "\n".join([
                "**🔄 Trade-plan lifecycle update**",
                execution_line,
                f"Event: `{event_type}`",
                f"Plan: `{payload.get('plan_id')}`",
                f"State: `{payload.get('previous_status')}` → `{payload.get('new_status')}`",
                f"Route: `{payload.get('route')}` | Side: `{payload.get('side')}`",
                fill_line,
                id_line,
                volume_line,
                pnl_line,
                *tp_lines,
                reconciliation_line,
                outcome_line,
                f"Entry plan: `{payload.get('entry')}` | Current: `{payload.get('current_price')}`",
                f"Evidence: `{payload.get('evidence')}`",
            ])
            _post_webhook(_to_discord_markdown(text))
            state["sent"][lifecycle_key] = now.astimezone(UTC).isoformat()
            print(f"✅ Discord lifecycle delivered: {lifecycle_key}", flush=True)
        except Exception as exc:
            print(f"🟠 Discord lifecycle delivery failed for {lifecycle_key}: {exc}", flush=True)
    plan = build_event_plan(
        parsed,
        ai_result,
        event_actions,
        now=now,
        state=state,
    )
    delivered: list[str] = []

    decision = None
    try:
        # Build the canonical DecisionObject once; all customer cards consume it.
        decision = build_decision_object(parsed, ai_result)
        cards = [
            ("analysis", render_market_analysis_card(decision)),
            ("trade_plan", render_trade_plan_card(decision)),
            ("macro_news", render_macro_news(parsed, ai_result)),
        ]
        # The desk note already carries the news block.
        if os.environ.get("OI_CARD_STYLE", "desk").strip().lower() != "classic":
            cards = [c for c in cards if c[0] != "macro_news"]
        if brief_style():
            from src.brief_card import render_discord_detail
            cards = [("analysis", render_discord_detail(decision))]
    except Exception as exc:
        cards = []
        print(f"🟠 Discord customer briefing renderer degraded: {type(exc).__name__}: {exc}", flush=True)

    required_names: tuple[str, ...] = (
        "01_gamma.png", "02_gamma_full.png", "03_oi_source.png",
        "04_market_story_m15.png", "05_chart_h1.png", "06_smc_structure.png",
    )
    is_brief = brief_style()
    if is_brief:
        source = dict(images or []).get("03_oi_source.png")
        decision_map = None
        try:
            from src.decision_map_chart import render_decision_map
            decision_map = render_decision_map(decision)
        except Exception as exc:  # noqa: BLE001 - optional chart failure must not block message delivery.
            print(f"🟠 Discord decision map skipped: {type(exc).__name__}: {exc}", flush=True)
        images = [("00_decision_map.png", decision_map), ("03_oi_source.png", source)]
        required_names = ()
    attach = os.environ.get("DISCORD_ATTACH_CHARTS", "1").strip().lower() not in {"0", "false", "no", "off"}
    supplied_images = {
        str(name): _prepare_discord_attachment(str(name), data)
        for name, data in (images or [])
        if data
    }
    require_bundle = os.environ.get("DISCORD_REQUIRE_FOUR_IMAGES", "1").strip().lower() not in {
        "0", "false", "no", "off"
    }
    missing_images = [name for name in required_names if not supplied_images.get(name)]
    image_files = (
        (
            [(name, data) for name, data in sorted(supplied_images.items()) if data]
            if is_brief
            else [(name, supplied_images[name]) for name in required_names]
        )
        if attach and not missing_images
        else []
    )
    if attach and require_bundle and missing_images:
        print(
            "⚠️ Discord image bundle incomplete; event delivery is held for retry: "
            + ", ".join(missing_images),
            flush=True,
        )

    for item in plan:
        key = str(item["key"])
        if key in state["sent"]:
            continue
        context = str(item.get("context") or "").upper()
        if context == "STRUCTURE_CHANGE":
            # Coalesce only when a full deep-dive actually succeeded in this
            # same heartbeat. A held/failed deep-dive must not silence the pulse.
            deep_dive_delivered = any(
                str(scheduled.get("context") or "").upper() in {"LONDON", "NEW_YORK"}
                and str(scheduled.get("key") or "") in delivered
                for scheduled in plan
            )
            if deep_dive_delivered:
                state["sent"][key] = now.astimezone(UTC).isoformat()
                state["last_structure_alert_at"] = now.astimezone(UTC).isoformat()
                print(
                    f"⏭️ Discord structure pulse coalesced into scheduled deep-dive: {key}",
                    flush=True,
                )
                continue
        detailed_report = context in {"LONDON", "NEW_YORK"}
        if detailed_report and attach and require_bundle and missing_images:
            # Hold only the scheduled deep-dive when its required chart bundle
            # is incomplete. Compact event alerts remain deliverable.
            continue

        parts = [_format_header(parsed, str(item["title"]))]
        if detailed_report:
            for card_name, card_text in cards:
                if not str(card_text or "").strip():
                    continue
                card_header = {
                    "analysis": "🟦 ภาพตลาดทองคำ",
                    "trade_plan": "🟩 แผนการซื้อขาย",
                    "macro_news": "🟨 ข่าวเศรษฐกิจที่ควรติดตาม",
                }.get(card_name, card_name)
                parts.append(f"**{card_header}**")
                parts.append(_to_discord_markdown(str(card_text)))
        else:
            parts.append(_compact_event_text(parsed, item, decision))

        chunks = _split_message("\n\n".join(x for x in parts if x))
        sent_chunks = 0
        delivery_complete = True

        for position, chunk in enumerate(chunks):
            try:
                # Text is sent without attachments. Keeping charts out of the
                # text message prevents Discord's multi-image mosaic layout.
                _post_webhook(chunk)
            except Exception as exc:
                delivery_complete = False
                print(f"⚠️ Discord delivery failed for {key} (part {position + 1}/{len(chunks)}): {exc}", flush=True)
                break
            sent_chunks += 1

        if delivery_complete and detailed_report and image_files:
            for image_index, (image_name, image_data) in enumerate(image_files, start=1):
                try:
                    label = f"📈 {image_index}/{len(image_files)} — {image_name.rsplit('.', 1)[0]}"
                    _post_webhook(label, [(image_name, image_data)])
                    sent_chunks += 1
                except Exception as exc:
                    delivery_complete = False
                    print(
                        f"⚠️ Discord image delivery failed for {key} ({image_name}): {exc}",
                        flush=True,
                    )
                    break

        if not delivery_complete:
            print(
                f"🟠 Discord event {key} partially delivered ({sent_chunks} messages); "
                "state remains pending for retry",
                flush=True,
            )
            continue
        state["sent"][key] = now.astimezone(UTC).isoformat()   # avoid re-sending part 1 next run
        if key.startswith("structure:"):
            state["last_structure_alert_at"] = now.astimezone(UTC).isoformat()
        delivered.append(key)
        print(f"✅ Discord delivered: {key}", flush=True)

    # A structure-change event that failed to send must stay pending: if the
    # stored signature were advanced anyway, the change would never be detected
    # again and the alert would be lost for good.
    structure_pending = any(
        str(i["key"]).startswith("structure:") and str(i["key"]) not in state["sent"] for i in plan
    )
    if not structure_pending:
        state["last_signature"] = _market_signature(parsed, ai_result)
    try:
        _save_state(state)
    except OSError as exc:
        print(f"🟠 Discord event state save failed: {exc}", flush=True)
    return delivered
