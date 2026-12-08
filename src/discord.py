"""Discord webhook delivery for event-based market analysis.

Telegram remains the 15-minute live feed. Discord is deliberately event-driven:
session opens, pre/post high-impact news, and material market-state changes.
The analysis text is the same deterministic customer narrative used by Telegram.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from zoneinfo import ZoneInfo

from src.customer_narrative import build_customer_narrative
from src.customer_narrative_writer import build_human_article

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


def _session_due(now: datetime, tz: ZoneInfo, hour: int, minute: int) -> bool:
    local = now.astimezone(tz)
    opened = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    elapsed = (local - opened).total_seconds() / 60.0
    return 0.0 <= elapsed < 30.0


def _session_events(now: datetime) -> list[dict[str, str]]:
    events: list[dict[str, str]] = []
    # Tokyo 09:00 JST = 07:00 ICT.
    if _session_due(now, TOKYO, 9, 0):
        events.append({"kind": "session", "name": "ASIA", "label": "🌏 ASIA OPEN"})
    # London 08:00 local; zoneinfo handles DST.
    if _session_due(now, LONDON, 8, 0):
        events.append({"kind": "session", "name": "LONDON", "label": "🇬🇧 LONDON OPEN"})
    # New York cash/futures session reference: 09:30 local; zoneinfo handles DST.
    if _session_due(now, NEW_YORK, 9, 30):
        events.append({"kind": "session", "name": "NEW_YORK", "label": "🇺🇸 NEW YORK OPEN"})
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
        if phase not in preferred:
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
    if previous and previous != signature:
        local_date = current.astimezone(ICT).date().isoformat()
        plan.append(
            {
                "key": f"structure:{local_date}:{signature}",
                "title": "🚨 MARKET STRUCTURE CHANGE",
                "context": "STRUCTURE_CHANGE",
            }
        )
    return plan


def _format_header(parsed: dict[str, Any], context: str) -> str:
    current = _now_from_parsed(parsed).astimezone(ICT)
    cfd = parsed.get("cfd_price")
    fut = parsed.get("future_price")
    basis = parsed.get("basis_diff") if parsed.get("basis_diff") is not None else parsed.get("basis")
    iv = parsed.get("vol")
    dte = parsed.get("dte")
    def n(value: Any) -> str:
        try:
            return f"{float(value):,.2f}"
        except (TypeError, ValueError):
            return "—"
    return (
        f"**{context}**\n"
        f"**GOLD MARKET — {current:%H:%M} ICT**\n"
        f"CFD {n(cfd)} | FUT {n(fut)} | BASIS {n(basis)} | IV {n(iv)}% | DTE {n(dte)}"
    )


def _context_note(item: dict[str, Any]) -> str:
    action = item.get("action")
    if not action:
        return ""
    headline = str(action.get("headline") or "").strip()
    phase = str(action.get("event_phase") or "").upper()
    event_time = str(action.get("event_time") or "").strip()
    extra = []
    if headline:
        extra.append(f"**Event:** {headline}")
    if event_time:
        extra.append(f"**Event time:** {event_time}")
    if phase:
        extra.append(f"**Phase:** {phase}")
    return "\n".join(extra)


def _trade_plan_text(ai_result: dict[str, Any]) -> str:
    """Render the same source-derived execution plan used by Telegram, compactly."""
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending = [
        x
        for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict) and x.get("entry") is not None
    ]
    lines = ["**🎯 TRADE PLAN**"]
    if pending:
        for order in pending[:4]:
            order_type = str(order.get("order_type") or "PENDING").upper()
            entry = order.get("entry")
            stop = order.get("stop")
            targets = [x for x in (order.get("targets") or []) if x is not None][:4]
            line = f"{order_type} {entry}"
            if stop is not None:
                line += f" | SL {stop}"
            for idx, target in enumerate(targets, 1):
                line += f" | TP{idx} {target}"
            lines.append(line)
        lines.append("ใช้เมื่อ trigger และ Risk Gate ของ execution plan ผ่าน")
        return "\n".join(lines)

    primary = execution.get("primary_setup") or {}
    if isinstance(primary, dict) and (
        primary.get("trigger") is not None
        or primary.get("entry_reference") is not None
        or primary.get("entry") is not None
    ):
        entry = primary.get("trigger") or primary.get("entry_reference") or primary.get("entry")
        lines.append(f"รอเงื่อนไขที่ **{entry}**")
        if primary.get("stop") is not None:
            lines.append(f"SL **{primary.get('stop')}**")
        for idx, target in enumerate(
            [x for x in (primary.get("targets") or []) if x is not None][:4], 1
        ):
            lines.append(f"TP{idx} **{target}**")
        lines.append("ยังไม่ส่งคำสั่งจนกว่า execution gate จะผ่าน")
        return "\n".join(lines)

    direction = str((ai_result.get("trade_plan") or {}).get("direction") or "WAIT").upper()
    lines.append(f"สถานะ **{direction}**")
    lines.append("ยังไม่มี source-derived Entry/SL/TP ที่ยืนยันได้")
    return "\n".join(lines)


def _post_webhook(
    content: str,
    *,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> None:
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("DISCORD_WEBHOOK_URL is not configured")

    payload = {
        "username": os.environ.get("DISCORD_USERNAME", "Intraday-Oi"),
        "content": content[:1900],
        "allowed_mentions": {"parse": []},
    }
    files: list[tuple[str, tuple[str, bytes, str]]] = []
    if attachments:
        payload["attachments"] = [
            {"id": str(index), "filename": filename}
            for index, (filename, _, _) in enumerate(attachments)
        ]
        files = [
            (f"files[{index}]", (filename, data, mime))
            for index, (filename, data, mime) in enumerate(attachments)
            if data
        ]

    timeout = max(5, int(os.environ.get("DISCORD_TIMEOUT_SECONDS", "15")))
    if files:
        response = requests.post(
            url,
            data={"payload_json": json.dumps(payload, ensure_ascii=False)},
            files=files,
            timeout=timeout,
        )
    else:
        response = requests.post(url, json=payload, timeout=timeout)
    response.raise_for_status()


def _build_attachments(
    *,
    gamma_table_bytes: bytes | None = None,
    gamma_table_full_bytes: bytes | None = None,
    screenshot_bytes: bytes | None = None,
    market_story_bytes: bytes | None = None,
    volatility_profile_bytes: bytes | None = None,
) -> list[tuple[str, bytes, str]]:
    """Build the four-image Discord bundle directly from in-memory chart bytes."""
    candidates = [
        ("01_gamma.png", gamma_table_bytes),
        ("02_gamma_full.png", gamma_table_full_bytes),
        ("03_oi_source.png", screenshot_bytes),
        ("04_market_story.png", market_story_bytes or volatility_profile_bytes),
    ]
    return [
        (filename, data, "image/png")
        for filename, data in candidates
        if data
    ]


def send_event_updates(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    event_actions: list[dict[str, Any]] | None = None,
    *,
    gamma_table_bytes: bytes | None = None,
    gamma_table_full_bytes: bytes | None = None,
    screenshot_bytes: bytes | None = None,
    market_story_bytes: bytes | None = None,
    volatility_profile_bytes: bytes | None = None,
) -> list[str]:
    """Send only due Discord events; return successfully delivered event keys."""
    if not enabled():
        return []

    now = _now_from_parsed(parsed)
    state = _load_state()
    _prune_sent(state, now)
    plan = build_event_plan(
        parsed,
        ai_result,
        event_actions,
        now=now,
        state=state,
    )
    delivered: list[str] = []

    try:
        narrative = build_customer_narrative(parsed, ai_result)
        article = build_human_article(parsed, narrative, ai_result).strip()
    except Exception as exc:
        article = str(
            ai_result.get("market_overview")
            or ai_result.get("liquidity_story")
            or ai_result.get("what")
            or ""
        ).strip()
        print(f"🟠 Discord narrative renderer degraded: {type(exc).__name__}: {exc}", flush=True)
    if not article:
        article = "ข้อมูลตลาดพร้อมแล้ว แต่รอบนี้ยังสร้างบทวิเคราะห์ฉบับเต็มไม่ได้"

    for item in plan:
        key = str(item["key"])
        if key in state["sent"]:
            continue
        context = str(item["title"])
        parts = [_format_header(parsed, context)]
        note = _context_note(item)
        if note:
            parts.append(note)
        parts.append(article.strip())
        parts.append(_trade_plan_text(ai_result))
        content = "\n\n".join(x for x in parts if x)
        attachments = _build_attachments(
            gamma_table_bytes=gamma_table_bytes,
            gamma_table_full_bytes=gamma_table_full_bytes,
            screenshot_bytes=screenshot_bytes,
            market_story_bytes=market_story_bytes,
            volatility_profile_bytes=volatility_profile_bytes,
        )
        try:
            if attachments:
                _post_webhook(content, attachments=attachments)
            else:
                _post_webhook(content)
        except Exception as exc:
            print(f"⚠️ Discord delivery failed for {key}: {exc}", flush=True)
            continue
        state["sent"][key] = now.astimezone(UTC).isoformat()
        delivered.append(key)
        print(f"✅ Discord delivered: {key}", flush=True)

    # Only advance the structure signature after a successful Discord
    # delivery. If the webhook is temporarily unavailable, keep the previous
    # signature so the same material structure change is retried on the next
    # 15-minute heartbeat instead of being lost permanently.
    structure_keys = {
        str(item["key"])
        for item in plan
        if str(item.get("context") or "") == "STRUCTURE_CHANGE"
    }
    if structure_keys.intersection(delivered):
        state["last_signature"] = _market_signature(parsed, ai_result)
    try:
        _save_state(state)
    except OSError as exc:
        print(f"🟠 Discord event state save failed: {exc}", flush=True)
    return delivered
