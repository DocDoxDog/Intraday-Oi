"""Gold benchmark windows, defined in their home time zones so DST is automatic."""
from __future__ import annotations

from datetime import datetime, time, timedelta, UTC
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")

# name, zone, anchor, minutes before, minutes after
WINDOWS = (
    ("LBMA_AM", LONDON, time(10, 30), 10, 10),
    ("LBMA_PM", LONDON, time(15, 0), 10, 10),
    ("COMEX_SETTLEMENT", NEW_YORK, time(13, 29), 4, 1),
    ("CME_MAINTENANCE", NEW_YORK, time(17, 0), 0, 60),
)


def session_context(now: datetime) -> dict:
    """Active windows and minutes to the next one. Holidays are not modelled."""
    if now.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    now = now.astimezone(UTC)
    active: list[str] = []
    upcoming: list[tuple[datetime, str]] = []
    for name, zone, anchor, before, after in WINDOWS:
        local_date = now.astimezone(zone).date()
        for offset in range(0, 5):
            day = local_date + timedelta(days=offset)
            if day.weekday() >= 5:
                continue
            at = datetime.combine(day, anchor, zone).astimezone(UTC)
            start, end = at - timedelta(minutes=before), at + timedelta(minutes=after)
            if start <= now < end:
                active.append(name)
            elif start > now:
                upcoming.append((start, name))
                break
    start, name = min(upcoming) if upcoming else (None, None)
    return {
        "active": active,
        "next": name,
        "minutes_to_next": int((start - now).total_seconds() // 60) if start else None,
    }
