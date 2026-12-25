"""Shared freshness and eligibility contract for customer-facing news.

All customer channels use the same selected event set. Provider health remains a
separate signal: an empty list is only a verified no-news result when collection
completed successfully.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import re
from typing import Any


_IMPACT_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
_STALE_STATES = {"STALE", "EXPIRED", "OLD"}
_CURRENT_STATES = {"FRESH", "NEW", "CURRENT", "RELEASED"}
_PAST_WINDOW = timedelta(hours=24)
_FUTURE_HEADLINE_WINDOW = timedelta(hours=24)
_FUTURE_EVENT_WINDOW = timedelta(days=7)


def _datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _observed_at(parsed: dict[str, Any]) -> datetime:
    raw = parsed.get("observed_at") or parsed.get("retrieved_at")
    return _datetime(raw) or datetime.now(timezone.utc)


def news_health(parsed: dict[str, Any]) -> dict[str, str]:
    """Return explicit provider/pipeline health without inventing success."""
    raw = parsed.get("raw_series") or {}
    health = raw.get("news_source_health")
    if not isinstance(health, dict):
        return {"status": "UNKNOWN", "pipeline_status": "UNKNOWN"}

    status = str(health.get("status") or "UNKNOWN").strip().upper()
    pipeline = str(health.get("pipeline_status") or "UNKNOWN").strip().upper()
    if status not in {"HEALTHY", "NO_NEWS", "PARTIAL", "FAILED"}:
        status = "UNKNOWN"
    if pipeline not in {"OK", "FAILED"}:
        pipeline = "UNKNOWN"
    return {"status": status, "pipeline_status": pipeline}


def _impact(item: dict[str, Any]) -> str:
    return str(
        item.get("impact_tier")
        or item.get("impact")
        or item.get("event_priority")
        or item.get("severity")
        or ""
    ).strip().upper()


def _event_timestamp(item: dict[str, Any], now: datetime) -> tuple[datetime | None, bool]:
    """Prefer a future schedule within seven days; otherwise use publication time."""
    event_time = _datetime(
        item.get("event_time")
        or item.get("scheduled_at_utc")
        or item.get("scheduled_time")
    )
    if event_time is not None and event_time > now:
        # Never fall back to a recent publication timestamp for an event that
        # is scheduled beyond our seven-day customer calendar horizon.
        return event_time, True

    # The event clock embeds the canonical scheduled timestamp in the
    # event key. Some lifecycle alert rows carry no separate event_time field,
    # so recover that source timestamp before deciding the item is undated.
    for key_name in ("event_key", "canonical_event_id", "external_id"):
        key_value = str(item.get(key_name) or "")
        match = re.search(
            r"\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?(?:Z|[+-]\\d{2}:\\d{2})",
            key_value,
        )
        if match:
            keyed_time = _datetime(match.group(0))
            if keyed_time is not None:
                return keyed_time, keyed_time > now

    published = _datetime(item.get("published_at") or item.get("published_at_utc"))
    if published is not None:
        return published, False
    return event_time, False


def _event_key(item: dict[str, Any]) -> str:
    for key in ("canonical_event_id", "event_key", "external_id", "event_id"):
        value = str(item.get(key) or "").strip()
        if value:
            return value.casefold()
    currency = str(item.get("currency") or item.get("ccy") or item.get("country") or "").strip().upper()
    headline = str(item.get("headline") or item.get("title") or "").strip().casefold()
    normalized = re.sub(r"[^a-z0-9ก-๙]+", " ", headline).strip()
    return f"{currency}:{normalized}"


def _completeness(item: dict[str, Any]) -> int:
    calendar = item.get("calendar") if isinstance(item.get("calendar"), dict) else {}
    fields = ("source", "actual", "forecast", "previous", "gold_bias", "event_time")
    return sum(
        1
        for key in fields
        if item.get(key) not in (None, "") or calendar.get(key) not in (None, "")
    )


def select_customer_news(
    parsed: dict[str, Any],
    *,
    limit: int = 10,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Merge, validate, deduplicate and rank the one shared customer news list.

    Published headlines use a rolling 24-hour window. Scheduled events can be
    shown up to seven days ahead, while events older than 24 hours are excluded.
    """
    raw = parsed.get("raw_series") or {}
    event = raw.get("news_event") or {}
    observed = _datetime(now) if now is not None else _observed_at(parsed)
    if observed is None:
        observed = _observed_at(parsed)

    candidates: list[dict[str, Any]] = []
    for rows in (
        event.get("customer_card_alert_actions"),
        event.get("alert_actions"),
        parsed.get("news_context"),
        raw.get("news_context"),
    ):
        if isinstance(rows, list):
            candidates.extend(row for row in rows if isinstance(row, dict))

    selected: dict[str, dict[str, Any]] = {}
    sort_details: dict[str, tuple[int, float, float, str]] = {}
    for original in candidates:
        headline = str(original.get("headline") or original.get("title") or "").strip()
        impact = _impact(original)
        freshness = str(
            original.get("freshness") or original.get("novelty") or ""
        ).strip().upper()
        if not headline or impact not in _IMPACT_RANK or freshness in _STALE_STATES:
            continue

        timestamp, scheduled = _event_timestamp(original, observed)
        if timestamp is not None:
            age = observed - timestamp
            future_window = _FUTURE_EVENT_WINDOW if scheduled else _FUTURE_HEADLINE_WINDOW
            if age > _PAST_WINDOW or age < -future_window:
                continue
        elif freshness not in _CURRENT_STATES:
            # No timestamp and no explicit freshness means the item cannot be
            # promoted to a current customer-facing catalyst.
            continue

        key = _event_key(original)
        if not key or key.endswith(":"):
            continue

        item = dict(original)
        calendar = item.get("calendar") if isinstance(item.get("calendar"), dict) else {}
        for field in ("actual", "forecast", "previous"):
            if item.get(field) in (None, "") and calendar.get(field) not in (None, ""):
                item[field] = calendar[field]
        item["headline"] = headline
        item["impact_tier"] = impact
        item["event_time"] = (
            original.get("event_time")
            or original.get("scheduled_at_utc")
            or original.get("scheduled_time")
            or (timestamp.isoformat() if scheduled and timestamp is not None else None)
        )
        item["published_at"] = (
            original.get("published_at")
            or original.get("published_at_utc")
            or original.get("event_time")
        )

        previous = selected.get(key)
        if previous is not None:
            merged = dict(previous)
            for field, value in item.items():
                if merged.get(field) in (None, "") and value not in (None, ""):
                    merged[field] = value
            if _completeness(item) > _completeness(previous):
                merged.update({k: v for k, v in item.items() if v not in (None, "")})
            selected[key] = merged
        else:
            selected[key] = item

        timestamp_distance = (
            abs((timestamp - observed).total_seconds()) if timestamp is not None else math.inf
        )
        try:
            score = float(item.get("news_score") or 0.0)
            if not math.isfinite(score):
                score = 0.0
        except (TypeError, ValueError):
            score = 0.0
        sort_details[key] = (
            _IMPACT_RANK[impact],
            timestamp_distance,
            -score,
            headline.casefold(),
        )

    ordered_keys = sorted(selected, key=lambda key: sort_details[key])
    health = news_health(parsed)
    items = [selected[key] for key in ordered_keys[: max(0, int(limit))]]
    # A verified empty feed cannot truthfully coexist with eligible customer
    # events in a separate action/context queue.
    if health["status"] == "NO_NEWS" and items:
        health["status"] = "PARTIAL"
    return {**health, "items": items}


def format_customer_news_lines(selection: dict[str, Any], *, limit: int = 3) -> list[str]:
    """Format selected events consistently for the desk-note voice."""
    lines: list[str] = []
    for item in (selection.get("items") or [])[: max(0, int(limit))]:
        impact = str(item.get("impact_tier") or _impact(item)).upper()
        headline = str(item.get("headline") or item.get("title") or "").strip()
        currency = str(item.get("currency") or item.get("ccy") or "").strip().upper()
        line = f"• [{impact}] {currency} — {headline}" if currency else f"• [{impact}] {headline}"
        for label, key in (("จริง", "actual"), ("คาด", "forecast"), ("ก่อน", "previous")):
            value = item.get(key)
            if value not in (None, ""):
                line += f" · {label} {value}"
        bias = str(item.get("gold_bias") or "").upper()
        if "BULL" in bias or "POSITIVE" in bias or "SUPPORT" in bias:
            line += " → หนุนทอง"
        elif "BEAR" in bias or "NEGATIVE" in bias:
            line += " → กดทอง"
        lines.append(line)
    return lines


__all__ = ["format_customer_news_lines", "news_health", "select_customer_news"]
