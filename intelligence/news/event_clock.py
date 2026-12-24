"""Event-driven macro news clock for the GOLD OI bot.

This module is deliberately independent from persistence. It converts verified
calendar/headline evidence into lifecycle phases so the 15-minute heartbeat can
announce and analyze important events consistently.

Phases:
- PRE_T90   : preparation around 90 minutes before release
- PRE_T15   : high-risk preparation around 15 minutes before release
- LOCK      : release-risk lock immediately around the release timestamp
- RELEASE   : actual/initial release window
- POST_T5   : first post-release market reaction window
- POST_T30  : follow-through / stabilization window
- BREAKING  : unscheduled high-impact headline detected as new/update
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any

UTC = timezone.utc

# Windows intentionally fit a 15-minute heartbeat. A phase should normally
# be eligible on one heartbeat, not on every heartbeat for an hour.
_PHASE_WINDOWS = (
    # The production heartbeat is 15 minutes. Keep each lifecycle phase close
    # to one heartbeat so the same event is not selected on multiple runs.
    ("PRE_T90", 82.5, 97.5),
    ("PRE_T15", 7.5, 22.5),
    ("LOCK", -4.0, 7.5),
    ("RELEASE", -4.0, 4.0),
    ("POST_T5", 4.0, 22.5),
    ("POST_T30", 22.5, 37.5),
)


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif value:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    else:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(UTC)


def _minutes_to_event(event_time: Any, now: datetime) -> float | None:
    event_dt = _dt(event_time)
    if event_dt is None:
        return None
    return (event_dt - now.astimezone(UTC)).total_seconds() / 60.0


def _event_priority(item: dict[str, Any]) -> str:
    impact = str(item.get("impact_tier") or "").upper()
    severity = str(item.get("severity") or "").upper()
    if impact == "CRITICAL" or severity == "CRITICAL":
        return "CRITICAL"
    if impact == "HIGH" or severity == "HIGH":
        return "HIGH"
    if impact == "MEDIUM" or severity == "MEDIUM":
        return "MEDIUM"
    return "LOW"


def _is_scheduled(item: dict[str, Any]) -> bool:
    return bool(_dt(item.get("event_time"))) or str(item.get("event_type") or "").upper() == "SCHEDULED_CALENDAR"


def _is_high_impact(item: dict[str, Any]) -> bool:
    return _event_priority(item) in {"CRITICAL", "HIGH"}


def phase_for_event(item: dict[str, Any], *, now: datetime) -> str | None:
    """Return the one event lifecycle phase due on this heartbeat."""
    if not _is_high_impact(item):
        return None

    event_time = _dt(item.get("event_time"))
    actual = item.get("actual")
    novelty = str(item.get("novelty") or "").upper()
    event_type = str(item.get("event_type") or "").upper()

    # Unscheduled breaking news: alert immediately only while the headline is
    # genuinely new/recent. A stale "NEW" record restored from a cache must not
    # keep firing on every 15-minute heartbeat.
    if event_time is None:
        published = _dt(item.get("published_at"))
        if event_type == "UNSCHEDULED_BREAKING" and novelty in {"NEW", "UPDATE"}:
            if published is None:
                return "BREAKING"
            age_minutes = max(
                0.0,
                (now.astimezone(UTC) - published).total_seconds() / 60.0,
            )
            return "BREAKING" if age_minutes <= 20.0 else None
        return None

    minutes = _minutes_to_event(event_time, now)
    if minutes is None:
        return None

    # Once an Actual exists, the story has crossed the release boundary.
    # The release phase is deliberately preferred over the lock phase.
    if actual not in (None, "") and -4.0 <= minutes <= 4.0:
        return "RELEASE"

    # For calendar feeds with delayed Actual values, keep the release-time lock
    # visible rather than pretending an unverified release value exists.
    if -4.0 <= minutes <= 7.5 and actual in (None, ""):
        return "LOCK"

    # Post-release windows are intentionally centered on the next 15-minute
    # heartbeat rather than spanning several heartbeats.
    if 4.0 < -minutes <= 22.5:
        return "POST_T5"
    if 22.5 < -minutes <= 37.5:
        return "POST_T30"

    # Pre-release windows.
    if 82.5 <= minutes <= 97.5:
        return "PRE_T90"
    if 7.5 <= minutes <= 22.5:
        return "PRE_T15"

    return None


def canonical_event_id(item: dict[str, Any]) -> str:
    """Build a cross-source ID for scheduled events with verifiable time/title.

    Provider IDs remain the fallback for unscheduled or incomplete records;
    source names are deliberately excluded only when a scheduled event has
    enough normalized evidence to establish a shared identity.
    """
    for field in ("canonical_event_id", "event_uid"):
        explicit = str(item.get(field) or "").strip()
        if explicit:
            return f"uid:{explicit}"

    event_time = _dt(item.get("event_time"))
    headline = str(item.get("headline") or item.get("title") or "").strip()
    if event_time and headline:
        currency = str(
            item.get("currency") or item.get("currency_code") or item.get("country") or ""
        ).strip().upper()
        title_source = headline
        leading_currency = re.match(r"^([A-Z]{3})\s*[-–—:]\s*(.+)$", title_source, flags=re.I)
        if leading_currency:
            currency = currency or leading_currency.group(1).upper()
            title_source = leading_currency.group(2)
        normalized_title = " ".join(re.findall(r"\w+", title_source.casefold(), flags=re.UNICODE))
        if normalized_title:
            material = "|".join((
                event_time.isoformat(timespec="seconds"),
                currency,
                normalized_title,
            ))
            digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
            return f"calendar:{digest}"

    source = str(item.get("source") or "UNKNOWN").strip().upper()
    external_id = str(item.get("external_id") or item.get("news_id") or "").strip()
    event_time_raw = event_time.isoformat(timespec="seconds") if event_time else str(item.get("event_time") or "").strip()
    fallback = external_id or hashlib.sha256(
        str(headline or item.get("published_at") or "unknown").encode("utf-8")
    ).hexdigest()[:24]
    return f"source:{source}:{fallback}:{event_time_raw}"


def event_key(item: dict[str, Any], phase: str) -> str:
    return f"{canonical_event_id(item)}|{str(phase).strip().upper()}"


def select_event_actions(
    items: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Select at most one action per event/phase for this heartbeat."""
    current = (now or datetime.now(UTC)).astimezone(UTC)
    candidates: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        phase = phase_for_event(item, now=current)
        if not phase:
            continue
        row = dict(item)
        row["event_phase"] = phase
        row["canonical_event_id"] = canonical_event_id(row)
        row["event_key"] = event_key(row, phase)
        event_dt = _dt(row.get("event_time"))
        if event_dt:
            row["minutes_to_event"] = round((event_dt - current).total_seconds() / 60.0, 2)
        row["event_priority"] = _event_priority(row)
        candidates.append(row)

    # Prefer release/breaking events over preparatory reminders, then score,
    # then nearest event. This prevents several low-value calendar rows from
    # crowding out the actual market-moving release.
    phase_rank = {
        "RELEASE": 0,
        "BREAKING": 0,
        "LOCK": 1,
        "POST_T5": 2,
        "POST_T30": 3,
        "PRE_T15": 4,
        "PRE_T90": 5,
    }
    candidates.sort(
        key=lambda row: (
            phase_rank.get(str(row.get("event_phase")), 99),
            -(2 if row.get("event_priority") == "CRITICAL" else 1),
            -float(row.get("news_score") or 0),
            abs(float(row.get("minutes_to_event") or 99999)),
        )
    )

    seen: set[str] = set()
    output: list[dict[str, Any]] = []
    for row in candidates:
        key = str(row.get("event_key") or "")
        if key in seen:
            continue
        seen.add(key)
        output.append(row)
        if len(output) >= max(1, int(limit)):
            break
    return output


def build_event_state(
    actions: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    alert_actions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    current = (now or datetime.now(UTC)).astimezone(UTC)
    deliverable = list(alert_actions or [])
    return {
        "version": "news-event-clock-v1",
        "as_of": current.isoformat(),
        "active": bool(actions),
        "phases": sorted({str(x.get("event_phase")) for x in actions}),
        "actions": actions,
        "count": len(actions),
        "alert_actions": deliverable,
        "alert_suppressed_count": max(0, len(actions) - len(deliverable)),
    }


def select_customer_news_card_actions(
    items: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Select one customer-news-card trigger per event stage.

    Stages are intentionally different from the lifecycle event clock:
    NEW (first appearance), PRE_EVENT (within 30m), RELEASED (actual appears).
    The resulting event_key is compatible with news_event_memory.
    """
    current = (now or datetime.now(UTC)).astimezone(UTC)
    candidates: list[dict[str, Any]] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        priority = _event_priority(item)
        # MEDIUM events stay in background research/digests; immediate customer
        # notifications are reserved for high-consequence events.
        if priority not in {"CRITICAL", "HIGH"}:
            continue

        actual = item.get("actual")
        event_dt = _dt(item.get("event_time"))
        novelty = str(item.get("novelty") or "").upper()
        stage: str | None = None
        if actual not in (None, ""):
            stage = "RELEASED"
        elif event_dt is not None:
            minutes = (event_dt - current).total_seconds() / 60.0
            if 0 < minutes <= 30:
                stage = "PRE_EVENT"
            elif novelty == "NEW":
                stage = "NEW"
        elif novelty == "NEW":
            stage = "NEW"

        if stage is None:
            continue

        row = dict(item)
        row["event_phase"] = stage
        source = str(row.get("source") or "UNKNOWN").strip()
        external_id = str(row.get("external_id") or row.get("news_id") or "").strip()
        event_time = str(row.get("event_time") or "").strip()
        row["event_key"] = f"customer_news|{source}|{external_id}|{event_time}|{stage}"
        if event_dt is not None:
            row["minutes_to_event"] = round((event_dt - current).total_seconds() / 60.0, 2)
        row["event_priority"] = priority
        candidates.append(row)

    stage_rank = {"RELEASED": 0, "PRE_EVENT": 1, "NEW": 2}
    candidates.sort(
        key=lambda row: (
            stage_rank.get(str(row.get("event_phase")), 99),
            -(2 if row.get("event_priority") == "CRITICAL" else 1),
            abs(float(row.get("minutes_to_event") or 99999)),
        )
    )
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in candidates:
        key = str(row.get("event_key") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        output.append(row)
        if len(output) >= max(1, int(limit)):
            break
    return output
