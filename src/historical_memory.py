"""Point-in-time market memory sourced from the canonical Supabase OHLCV warehouse.

The warehouse stores one normalized row shape in public.market_ohlcv:
(symbol, timeframe, ts_utc, OHLCV, is_closed). Daily/weekly/monthly bars are
derived from closed H1 bars; no second market_bars table is required.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any

from .supabase_client import get_client

try:
    from zoneinfo import ZoneInfo
    BANGKOK = ZoneInfo("Asia/Bangkok")
except Exception:  # pragma: no cover
    BANGKOK = timezone(timedelta(hours=7))


def _f(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _ts(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _symbol_key(instrument: str) -> str:
    """Map legacy plan/feed instrument labels to the OHLCV warehouse symbols."""
    raw = str(instrument or "").strip().upper()
    compact = raw.replace("/", "").replace("-", "").replace("_", "")
    if compact in {"XAUUSD", "XAUUSDM", "GOLD"}:
        return "XAUUSD"
    if compact.startswith("GC"):
        return "GC"
    return compact


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(rows, key=lambda row: str(row.get("bar_time") or ""))
    if not rows:
        return {"status": "NO_DATA", "bars": 0}

    closes = [value for row in rows if (value := _f(row.get("close"))) is not None]
    highs = [value for row in rows if (value := _f(row.get("high"))) is not None]
    lows = [value for row in rows if (value := _f(row.get("low"))) is not None]
    first = closes[0] if closes else None
    last = closes[-1] if closes else None
    result = {
        "status": "VALID" if closes else "PARTIAL",
        "bars": len(rows),
        "first_time": rows[0].get("bar_time"),
        "last_time": rows[-1].get("bar_time"),
        "first_close": first,
        "last_close": last,
        "return": (
            last / first - 1.0
            if first not in (None, 0) and last is not None else None
        ),
        "high": max(highs) if highs else None,
        "low": min(lows) if lows else None,
    }
    return result


def _fetch_tf(
    client: Any,
    instrument: str,
    timeframe: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Read closed bars from market_ohlcv and expose the legacy bar_time key."""
    try:
        query = (
            client.table("market_ohlcv")
            .select("ts_utc,open,high,low,close,volume,timeframe,is_closed")
            .eq("symbol", _symbol_key(instrument))
            .eq("timeframe", str(timeframe).lower())
            .eq("is_closed", True)
            .order("ts_utc", desc=True)
            .limit(max(1, min(int(limit), 20000)))
        )
        if start is not None:
            query = query.gte("ts_utc", start.astimezone(timezone.utc).isoformat())
        if end is not None:
            query = query.lt("ts_utc", end.astimezone(timezone.utc).isoformat())
        rows = query.execute().data or []
    except Exception:
        return []

    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        stamp = _ts(row.get("ts_utc"))
        if stamp is None:
            continue
        out.append({
            **row,
            "bar_time": stamp.isoformat(),
        })
    out.sort(key=lambda row: row["bar_time"])
    return out


def _bucket_key(value: Any, period: str) -> str | None:
    stamp = _ts(value)
    if stamp is None:
        return None
    local = stamp.astimezone(BANGKOK)
    if period == "day":
        return local.date().isoformat()
    if period == "week":
        monday = local.date() - timedelta(days=local.weekday())
        return monday.isoformat()
    if period == "month":
        return local.strftime("%Y-%m")
    raise ValueError(f"UNSUPPORTED_OHLCV_BUCKET:{period}")


def _aggregate_rows(rows: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    """Aggregate closed H1 bars into ICT day/week/month OHLC bars."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows or []:
        key = _bucket_key(row.get("bar_time") or row.get("ts_utc"), period)
        if key is not None:
            buckets.setdefault(key, []).append(row)

    result = []
    for key, members in sorted(buckets.items()):
        members.sort(key=lambda row: str(row.get("bar_time") or row.get("ts_utc") or ""))
        opens = [_f(row.get("open")) for row in members]
        highs = [_f(row.get("high")) for row in members]
        lows = [_f(row.get("low")) for row in members]
        closes = [_f(row.get("close")) for row in members]
        valid_opens = [value for value in opens if value is not None]
        valid_highs = [value for value in highs if value is not None]
        valid_lows = [value for value in lows if value is not None]
        valid_closes = [value for value in closes if value is not None]
        if not valid_opens or not valid_highs or not valid_lows or not valid_closes:
            continue
        volumes = [_f(row.get("volume")) for row in members]
        known_volumes = [value for value in volumes if value is not None]
        result.append({
            "bar_time": members[0].get("bar_time") or members[0].get("ts_utc"),
            "open": valid_opens[0],
            "high": max(valid_highs),
            "low": min(valid_lows),
            "close": valid_closes[-1],
            "volume": sum(known_volumes) if known_volumes else None,
            "timeframe": f"h1_aggregated_{period}",
            "aggregation": f"closed_h1_to_{period}",
            "bucket": key,
        })
    return result


def _filter_from(
    rows: list[dict[str, Any]],
    *,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    start_utc = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)
    out = []
    for row in rows:
        stamp = _ts(row.get("bar_time"))
        if stamp is not None and start_utc <= stamp < end_utc:
            out.append(row)
    return out


def _day_bounds(now: datetime) -> tuple[datetime, datetime, datetime]:
    local_now = now.astimezone(BANGKOK)
    start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    next_day = start + timedelta(days=1)
    previous = start - timedelta(days=1)
    return start, next_day, previous


def load_multi_timeframe_memory(
    instrument: str = "XAU/USD",
    limit: int = 500,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Load one canonical OHLCV history and derive higher calendar horizons from H1."""
    client = get_client()
    current = _ts(now) or datetime.now(timezone.utc)
    today_start, today_end, yesterday_start = _day_bounds(current)

    local_now = current.astimezone(BANGKOK)
    week_start = (local_now - timedelta(days=local_now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    year_start = local_now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)

    # H1 gives one consistent basis for daily/weekly/monthly/year-to-date
    # aggregates. 12,000 rows cover more than one calendar year of hourly bars.
    hourly_history = _fetch_tf(
        client,
        instrument,
        "h1",
        start=year_start,
        end=today_end,
        limit=max(12000, min(int(limit), 20000)),
    )
    recent_hourly = hourly_history[-max(1, min(int(limit), 20000)):]
    four_hour_rows = _fetch_tf(client, instrument, "h4", limit=limit)

    daily_bars = _aggregate_rows(hourly_history, "day")
    weekly_bars = _aggregate_rows(hourly_history, "week")
    monthly_bars = _aggregate_rows(hourly_history, "month")

    intraday_rows = _fetch_tf(
        client,
        instrument,
        "m15",
        start=today_start,
        end=today_end,
        limit=max(limit, 200),
    )
    yesterday_rows = _fetch_tf(
        client,
        instrument,
        "m15",
        start=yesterday_start,
        end=today_start,
        limit=max(limit, 200),
    )

    week_rows = _filter_from(
        daily_bars, start=week_start, end=today_end
    )
    month_rows = _filter_from(
        daily_bars, start=month_start, end=today_end
    )
    year_rows = _filter_from(
        daily_bars, start=year_start, end=today_end
    )

    horizons = {
        "1H": {**_summary(recent_hourly), "source_timeframe": "h1"},
        "4H": {**_summary(four_hour_rows), "source_timeframe": "h4"},
        "1D": {**_summary(daily_bars[-max(1, limit):]), "source_timeframe": "h1_aggregated_daily"},
        "1W": {**_summary(weekly_bars[-max(1, limit):]), "source_timeframe": "h1_aggregated_weekly"},
        "1M": {**_summary(monthly_bars[-max(1, limit):]), "source_timeframe": "h1_aggregated_monthly"},
        "today": {**_summary(intraday_rows), "source_timeframe": "m15"},
        "yesterday": {**_summary(yesterday_rows), "source_timeframe": "m15"},
        "week": {**_summary(week_rows), "source_timeframe": "h1_aggregated_daily"},
        "month": {**_summary(month_rows), "source_timeframe": "h1_aggregated_daily"},
        "year": {**_summary(year_rows), "source_timeframe": "h1_aggregated_daily"},
    }

    return {
        "version": "historical-memory-v3",
        "instrument": instrument,
        "symbol": _symbol_key(instrument),
        "source": "market_ohlcv",
        "as_of": current.isoformat(),
        "horizons": horizons,
        "history_quality": {
            "status": "VALID" if hourly_history else "NO_DATA",
            "h1_rows": len(hourly_history),
            "daily_buckets": len(daily_bars),
            "weekly_buckets": len(weekly_bars),
            "monthly_buckets": len(monthly_bars),
            "derived_timeframes": ["1D", "1W", "1M", "week", "month", "year"],
            "limitations": [
                "Daily/weekly/monthly bars are aggregates of observed closed H1 bars.",
                "Holiday and session gaps are retained; this is not a synthetic continuous 24/7 series.",
                "No OHLCV values are inferred when a timeframe is absent.",
            ],
        },
    }


__all__ = ["load_multi_timeframe_memory"]
