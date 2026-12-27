"""Point-in-time market memory for intraday and multi-horizon Gold analysis.

The canonical customer memory contract keeps the requested horizons together:
1H, 4H, today, yesterday, week, month and year. Legacy 1D/1W/1M keys remain
available for downstream compatibility.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .supabase_client import get_client

try:
    from zoneinfo import ZoneInfo
    BANGKOK = ZoneInfo("Asia/Bangkok")
except Exception:  # pragma: no cover
    BANGKOK = timezone(timedelta(hours=7))

ALIASES = {
    "1H": ["1h", "h1", "1H"],
    "4H": ["4h", "h4", "4H"],
    "1D": ["1d", "d1", "D1"],
    "1W": ["1w", "w1", "W1"],
    "1M": ["1mo", "1m", "mo1", "1M"],
}


def _f(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(rows, key=lambda x: str(x.get("bar_time") or ""))
    if not rows:
        return {"status": "NO_DATA", "bars": 0}
    closes = [_f(x.get("close")) for x in rows]
    closes = [x for x in closes if x is not None]
    highs = [_f(x.get("high")) for x in rows]
    highs = [x for x in highs if x is not None]
    lows = [_f(x.get("low")) for x in rows]
    lows = [x for x in lows if x is not None]
    first = closes[0] if closes else None
    last = closes[-1] if closes else None
    ret = (last / first - 1.0) if first not in (None, 0) and last is not None else None
    return {
        "status": "VALID",
        "bars": len(rows),
        "first_time": rows[0].get("bar_time"),
        "last_time": rows[-1].get("bar_time"),
        "first_close": first,
        "last_close": last,
        "return": ret,
        "high": max(highs) if highs else None,
        "low": min(lows) if lows else None,
    }


def _fetch_tf(
    client: Any,
    instrument: str,
    timeframe: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    query = (
        client.table("market_bars")
        .select("bar_time,open,high,low,close,volume,timeframe")
        .eq("source", "twelve_data")
        .eq("instrument", instrument)
        .eq("timeframe", timeframe)
        .eq("is_final", True)
        .order("bar_time", desc=True)
        .limit(limit)
    )
    if start is not None:
        query = query.gte("bar_time", start.astimezone(timezone.utc).isoformat())
    if end is not None:
        query = query.lt("bar_time", end.astimezone(timezone.utc).isoformat())
    try:
        return query.execute().data or []
    except Exception:
        return []


def _load_alias_group(client: Any, instrument: str, aliases: list[str], limit: int) -> tuple[list[dict[str, Any]], str | None]:
    for tf in aliases:
        rows = _fetch_tf(client, instrument, tf, limit=limit)
        if rows:
            return rows, tf
    return [], None


def _day_bounds(now: datetime) -> tuple[datetime, datetime, datetime]:
    local_now = now.astimezone(BANGKOK)
    start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    next_day = start + timedelta(days=1)
    previous = start - timedelta(days=1)
    return start, next_day, previous


def load_multi_timeframe_memory(instrument: str = "XAU/USD", limit: int = 500) -> dict[str, Any]:
    client = get_client()
    now = datetime.now(timezone.utc)
    today_start, today_end, yesterday_start = _day_bounds(now)

    out = {
        "version": "historical-memory-v2",
        "instrument": instrument,
        "as_of": now.isoformat(),
        "horizons": {},
    }

    # Keep legacy point-in-time timeframe summaries.
    for horizon, aliases in ALIASES.items():
        rows, source_tf = _load_alias_group(client, instrument, aliases, limit)
        summary = _summary(rows)
        summary["source_timeframe"] = source_tf
        out["horizons"][horizon] = summary

    # Intraday windows use 15m bars; calendar windows use 1D bars.
    intraday_rows = _fetch_tf(client, instrument, "m15", start=today_start, end=today_end, limit=max(limit, 200))
    yesterday_rows = _fetch_tf(client, instrument, "m15", start=yesterday_start, end=today_start, limit=max(limit, 200))

    out["horizons"]["today"] = _summary(intraday_rows)
    out["horizons"]["today"]["source_timeframe"] = "m15"
    out["horizons"]["yesterday"] = _summary(yesterday_rows)
    out["horizons"]["yesterday"]["source_timeframe"] = "15m"

    local_now = now.astimezone(BANGKOK)
    week_start = (local_now - timedelta(days=local_now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    year_start = local_now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)

    daily_rows, daily_tf = _load_alias_group(
        client, instrument, ALIASES["1D"], max(limit, 450)
    )
    out["horizons"]["week"] = _summary([
        row for row in daily_rows
        if str(row.get("bar_time") or "") >= week_start.astimezone(timezone.utc).isoformat()
    ])
    out["horizons"]["week"]["source_timeframe"] = daily_tf
    out["horizons"]["month"] = _summary([
        row for row in daily_rows
        if str(row.get("bar_time") or "") >= month_start.astimezone(timezone.utc).isoformat()
    ])
    out["horizons"]["month"]["source_timeframe"] = daily_tf
    out["horizons"]["year"] = _summary(daily_rows)
    out["horizons"]["year"]["source_timeframe"] = daily_tf

    return out


__all__ = ["load_multi_timeframe_memory"]
