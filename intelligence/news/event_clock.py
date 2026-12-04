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

from datetime import datetime, timedelta, timezone
from typing import Any

UTC = timezone.utc

# Windows intentionally fit a 15-minute heartbeat. A phase should normally
# be eligible on one heartbeat, not on every heartbeat for an hour.
_PHASE_WINDOWS = (
    ("PRE_T90", 78, 105),   # minutes before event
    ("PRE_T15", 7, 23),
    ("LOCK", -2, 7),        # straddles release by a few minutes
    ("RELEASE", 0, 4),      # actual is expected in this first window
    ("POST_T5", 4, 18),     # next available heartbeat after release
    ("POST_T30", 22, 41),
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

    # Unscheduled breaking news: alert immediately when genuinely new or updated.
    if event_time is None:
        if event_type == "UNSCHEDULED_BREAKING" and novelty in {"NEW", "UPDATE"}:
            return "BREAKING"
        return None

    minutes = _minutes_to_event(event_time, now)
    if minutes is None:
        return None

    # Once an Actual exists, the story has crossed the release boundary.
    # The release phase is deliberately preferred over the lock phase.
    if actual not in (None, "") and -0.5 <= minutes <= 4:
        return "RELEASE"

    # For calendar feeds with delayed Actual values, keep the release-time lock
    # visible rather than pretending an unverified release value exists.
    if -2 <= minutes <= 7 and actual in (None, ""):
        return "LOCK"

    # Post-release windows should only happen after the scheduled timestamp.
    if actual not in (None, ""):
        if -0.5 > minutes >= -4:
            return "RELEASE"
        if 4 < -minutes <= 18:
            return "POST_T5"
        if 22 < -minutes <= 41:
            return "POST_T30"

    # Pre-release windows.
    if 78 <= minutes <= 105:
        return "PRE_T90"
    if 7 <= minutes <= 23:
        return "PRE_T15"

    return None


def event_key(item: dict[str, Any], phase: str) -> str:
    source = str(item.get("source") or "UNKNOWN").strip()
    external_id = str(item.get("external_id") or item.get("news_id") or "").strip()
    event_time = str(item.get("event_time") or "").strip()
    return f"{source}|{external_id}|{event_time}|{phase}"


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


def build_event_state(actions: list[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    current = (now or datetime.now(UTC)).astimezone(UTC)
    return {
        "version": "news-event-clock-v1",
        "as_of": current.isoformat(),
        "active": bool(actions),
        "phases": sorted({str(x.get("event_phase")) for x in actions}),
        "actions": actions,
        "count": len(actions),
    }
