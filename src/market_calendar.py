"""DST-aware Gold session calendar shared by storage, analytics and charts."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any

UTC = timezone.utc
NEW_YORK = ZoneInfo("America/New_York")
CHICAGO = ZoneInfo("America/Chicago")
BAR_MINUTES = {"m1":1,"m5":5,"m15":15,"m30":30,"h1":60,"h4":240,"d1":1440}


def parse_market_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif value not in (None, ""):
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _minute_of_day(dt: datetime) -> float:
    return dt.hour * 60 + dt.minute + dt.second / 60 + dt.microsecond / 60_000_000


def exness_xauusd_status(value: Any) -> str:
    """Regular standard XAUUSD sessions; NY local clock handles US DST.

    Published 2026 winter schedule: Mon-Thu closed 16:58-18:00:30 New York,
    close-only 18:00:30-18:02; Friday closes at 16:58; Sunday close-only
    starts 18:01:30 and trading resumes at 18:05.
    """
    dt = parse_market_timestamp(value)
    if dt is None:
        return "UNKNOWN"
    local = dt.astimezone(NEW_YORK)
    day, minute = local.weekday(), _minute_of_day(local)
    if day == 5:
        return "CLOSED"
    if day == 6:
        if minute < 18 * 60 + 1.5:
            return "CLOSED"
        if minute < 18 * 60 + 5:
            return "CLOSE_ONLY"
        return "OPEN"
    if day == 4 and minute >= 16 * 60 + 58:
        return "CLOSED"
    if day in (0, 1, 2, 3):
        if 16 * 60 + 58 <= minute < 18 * 60 + 0.5:
            return "CLOSED"
        if 18 * 60 + 0.5 <= minute < 18 * 60 + 2:
            return "CLOSE_ONLY"
    return "OPEN"


def cme_gc_status(value: Any) -> str:
    """COMEX 100-oz Gold (GC) Globex regular session in America/Chicago."""
    dt = parse_market_timestamp(value)
    if dt is None:
        return "UNKNOWN"
    local = dt.astimezone(CHICAGO)
    day, minute = local.weekday(), _minute_of_day(local)
    if day == 5:
        return "CLOSED"
    if day == 6:
        return "OPEN" if minute >= 17 * 60 else "CLOSED"
    if day == 4:
        return "OPEN" if minute < 16 * 60 else "CLOSED"
    if 16 * 60 <= minute < 17 * 60:
        return "CLOSED"
    return "OPEN"


def is_holiday_closed(value: Any) -> bool:
    """Full closures and year-end early closes (Chicago clock).

    Covers Dec 2026 - Mar 2027. Add more full-day closures with
    OI_MARKET_HOLIDAYS=YYYY-MM-DD,YYYY-MM-DD. US-holiday early halts
    are not modelled.
    """
    dt = parse_market_timestamp(value)
    if dt is None:
        return False
    local = dt.astimezone(CHICAGO)
    day, minute = local.date().isoformat(), _minute_of_day(local)
    closed = {"2026-12-25", "2027-01-01", "2027-03-26"}
    closed.update(x.strip() for x in os.environ.get("OI_MARKET_HOLIDAYS", "").split(",") if x.strip())
    if day in closed:
        return True
    if day == "2026-12-24":
        return minute >= 12 * 60 + 45
    return day == "2026-12-31" and minute >= 16 * 60


def market_status(value: Any, profile: str = "GOLD_COMPOSITE") -> str:
    profile = str(profile or "GOLD_COMPOSITE").upper()
    if is_holiday_closed(value):
        return "CLOSED"
    if profile in {"EXNESS_XAUUSD", "XAUUSD", "XAUUSD_M"}:
        return exness_xauusd_status(value)
    if profile in {"CME_GC", "GC"}:
        return cme_gc_status(value)
    if profile in {"GOLD_COMPOSITE", "XAUUSD_SPOT_COMPOSITE", "INTRADAY_OI"}:
        exness = exness_xauusd_status(value)
        cme = cme_gc_status(value)
        if "UNKNOWN" in {exness, cme}:
            return "UNKNOWN"
        if "CLOSED" in {exness, cme}:
            return "CLOSED"
        if "CLOSE_ONLY" in {exness, cme}:
            return "CLOSE_ONLY"
        return "OPEN"
    raise ValueError(f"UNKNOWN_MARKET_PROFILE:{profile}")


def is_market_open(value: Any, profile: str = "GOLD_COMPOSITE") -> bool:
    return market_status(value, profile) == "OPEN"


def is_bar_open(value: Any, timeframe: str, profile: str = "GOLD_COMPOSITE") -> bool:
    """True only when every minute of a provider bar interval is OPEN."""
    start = parse_market_timestamp(value)
    tf = str(timeframe or "").lower()
    if start is None or tf not in BAR_MINUTES:
        return False
    duration = BAR_MINUTES[tf]
    for offset in range(duration):
        if not is_market_open(start + timedelta(minutes=offset), profile):
            return False
    return is_market_open(start + timedelta(minutes=duration) - timedelta(microseconds=1), profile)
