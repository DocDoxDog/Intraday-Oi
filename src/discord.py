"""Discord webhook delivery for event-based market analysis.

Telegram remains the 15-minute live feed. Discord is deliberately event-driven:
session opens, pre/post high-impact news, and material market-state changes.
The analysis text is the same deterministic customer narrative used by Telegram.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from zoneinfo import ZoneInfo

from src.customer_briefing import render_market_commentary, render_trade_plan, render_macro_news


def build_customer_narrative(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    """Compatibility surface: Discord now sources customer copy from customer_briefing."""
    return {"commentary": render_market_commentary(parsed, ai_result)}


def build_human_article(
    parsed: dict[str, Any],
    narrative: dict[str, Any] | None,
    ai_result: dict[str, Any],
) -> str:
    """Shared customer-language adapter used by Discord and Telegram."""
    return render_market_commentary(parsed, ai_result)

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
        return {"sent": {}, "last_signature": None, "last_delivery_at": None}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"sent": {}, "last_signature": None}
    if not isinstance(payload, dict):
        return {"sent": {}, "last_signature": None}
    return {
        "sent": payload.get("sent") if isinstance(payload.get("sent"), dict) else {},
        "last_signature": payload.get("last_signature"),
        "last_delivery_at": payload.get("last_delivery_at"),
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
        _dt((parsed.get("price_conversion") or {}).get("source_timestamp"))
        or _dt(parsed.get("observed_at"))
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
    oi_time = _dt(parsed.get("observed_at") or parsed.get("retrieved_at"))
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

    quote_clock = (
        f"SPOT AS OF {current:%H:%M:%S} ICT | OI SNAPSHOT {oi_time.astimezone(ICT):%H:%M} ICT"
        if oi_time else f"SPOT AS OF {current:%H:%M:%S} ICT"
    )
    return (
        f"**{context}**\n"
        f"**GOLD MARKET**\n"
        f"{quote_clock}\n"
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


DISCORD_MESSAGE_LIMIT = 1900          # webhook hard limit is 2000 chars; keep headroom
DISCORD_MAX_FILES = 10                # Discord allows up to 10 attachments per message
_RETRY_CAP_SECONDS = 15.0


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
) -> list[str]:
    """Send only due Discord events; return successfully delivered event keys.

    ``images`` are optional (filename, PNG bytes) charts attached to each event
    after the text. Missing/None entries are skipped."""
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
    # Discord is a lower-frequency mirror, not a second 15-minute Telegram feed.
    # Limit normal events to one digest every 45 minutes; urgent news can bypass.
    try:
        cooldown_minutes = max(0, int(os.environ.get("DISCORD_GLOBAL_COOLDOWN_MINUTES", "45")))
    except (TypeError, ValueError):
        cooldown_minutes = 45
    last_delivery = _dt(state.get("last_delivery_at"))
    cooldown_active = bool(
        last_delivery
        and cooldown_minutes > 0
        and (now.astimezone(UTC) - last_delivery).total_seconds() < cooldown_minutes * 60
    )
    priority = {"BREAKING": 0, "POST_T5": 1, "PRE_T15": 2, "STRUCTURE_CHANGE": 3}
    urgent = [item for item in plan if str(item.get("context") or "").upper() in {"BREAKING", "POST_T5"}]
    if cooldown_active:
        plan = urgent[:1]
    elif plan:
        plan = sorted(
            plan,
            key=lambda item: priority.get(str(item.get("context") or "").upper(), 4),
        )[:1]
    delivered: list[str] = []

    try:
        # Discord uses the same three customer briefing cards as Telegram.
        cards = [
            ("analysis", render_market_commentary(parsed, ai_result)),
            ("trade_plan", render_trade_plan(parsed, ai_result)),
            ("macro_news", render_macro_news(parsed, ai_result)),
        ]
    except Exception as exc:
        cards = []
        print(f"🟠 Discord customer briefing renderer degraded: {type(exc).__name__}: {exc}", flush=True)

    attach = os.environ.get("DISCORD_ATTACH_CHARTS", "1").strip().lower() not in {"0", "false", "no", "off"}
    supplied_images = {
        str(name): _prepare_discord_attachment(str(name), data)
        for name, data in (images or [])
        if data
    }
    required_names = (
        "01_gamma.png",
        "02_gamma_full.png",
        "03_oi_source.png",
        "04_market_story_m15.png",
        "05_chart_h1.png",
        "06_smc_structure.png",
    )
    require_bundle = os.environ.get("DISCORD_REQUIRE_FOUR_IMAGES", "1").strip().lower() not in {
        "0", "false", "no", "off"
    }
    missing_images = [name for name in required_names if not supplied_images.get(name)]
    image_files = (
        [(name, supplied_images[name]) for name in required_names]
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
        if attach and require_bundle and missing_images:
            # Do not acknowledge an event when its required chart package is
            # incomplete. The next 15-minute heartbeat can retry the same event
            # after rendering/data recovery.
            continue
        context = str(item["title"])
        parts = [_format_header(parsed, context)]
        note = _context_note(item)
        if note:
            parts.append(note)

        for card_name, card_text in cards:
            if not str(card_text or "").strip():
                continue
            card_header = {
                "analysis": "🟦 CARD 1 — MARKET COMMENTARY",
                "trade_plan": "🟩 CARD 2 — TRADE PLAN",
                "macro_news": "🟨 CARD 3 — MACRO & NEWS",
            }.get(card_name, card_name)
            parts.append(f"<b>{card_header}</b>")
            parts.append(str(card_text).strip())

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

        if delivery_complete and image_files:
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
        state["last_delivery_at"] = now.astimezone(UTC).isoformat()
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



def send_weekly_report(
    mode: str,
    report: str,
    *,
    now: datetime | None = None,
) -> bool:
    """Send a single Saturday/Sunday Discord digest, deduplicated by report date."""
    if not enabled() or not str(report or "").strip():
        return False
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    current = current.astimezone(UTC)
    local_date = current.astimezone(ICT).date().isoformat()
    key = f"weekly:{mode}:{local_date}"
    state = _load_state()
    _prune_sent(state, current)
    if key in state["sent"]:
        return False
    label = "WEEKLY PERFORMANCE REVIEW" if mode == "weekly_recap" else "NEXT WEEK MARKET PLAN"
    chunks = _split_message(f"**GOLD — {label}**\n\n{report}")
    try:
        for chunk in chunks:
            _post_webhook(chunk)
    except Exception as exc:
        print(f"⚠️ Discord weekly digest failed ({key}): {exc}", flush=True)
        return False
    state["sent"][key] = current.isoformat()
    state["last_delivery_at"] = current.isoformat()
    _save_state(state)
    print(f"✅ Discord weekly digest delivered: {key}", flush=True)
    return True
