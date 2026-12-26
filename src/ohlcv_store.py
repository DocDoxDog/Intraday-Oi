"""Persistent OHLCV warehouse helpers for Supabase and GitHub archives."""
from __future__ import annotations

import csv
import gzip
import io
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.market_calendar import is_bar_open, is_market_open


ICT_OFFSET_HOURS = 7
SUPPORTED_TIMEFRAMES = {"m5", "m15", "h1", "h4"}


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _ts(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def is_market_closed_bar(ts_utc: datetime, profile: str = "GOLD_COMPOSITE") -> bool:
    return not is_market_open(ts_utc, profile)


def clean_ohlcv_rows(
    rows: list[dict[str, Any]],
    *,
    timeframe: str,
    market_profile: str = "GOLD_COMPOSITE",
) -> list[dict[str, Any]]:
    tf = str(timeframe).lower()
    if tf not in SUPPORTED_TIMEFRAMES:
        return []
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ts = _ts(row.get("datetime") or row.get("time") or row.get("ts_utc"))
        o, h, l, c = (_num(row.get(k)) for k in ("open", "high", "low", "close"))
        if ts is None or None in (o, h, l, c):
            continue
        if not is_bar_open(ts, tf, market_profile):
            continue
        if h < l or o <= 0 or h <= 0 or l <= 0 or c <= 0:
            continue
        out.append({
            "ts_utc": ts.isoformat(),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": _num(row.get("volume")),
            "is_closed": bool(row.get("is_closed", True)),
        })
    out.sort(key=lambda x: x["ts_utc"])
    return out


def upsert_market_ohlcv(
    client: Any,
    technical_context: dict[str, Any],
    *,
    symbol: str = "XAU/USD",
    futures_symbol: str = "GC",
    basis: float | None = None,
) -> int:
    """Compatibility wrapper writing Twelve Data spot bars to canonical market_bars.

    Futures OHLC is ignored unless an explicit source is supplied. QuikStrike
    options references are not promoted into price bars.
    """
    ohlcv = (technical_context or {}).get("ohlcv") or {}
    rows: list[dict[str, Any]] = []
    for timeframe in SUPPORTED_TIMEFRAMES:
        cleaned = clean_ohlcv_rows(
            ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or [],
            timeframe=timeframe,
            market_profile="EXNESS_XAUUSD",
        )
        for row in cleaned:
            rows.append({
                "source": "twelve_data",
                "instrument": symbol,
                "timeframe": timeframe,
                "bar_time": row["ts_utc"],
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row.get("volume"),
                "is_final": bool(row.get("is_closed", True)),
                "timezone": "UTC",
                "provenance": {
                    "source": "twelve_data",
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "quality": "validated_ohlc",
                    "basis_reference": basis,
                },
            })

    # Do not persist an un-attributed futures series. The canonical spot
    # warehouse is source-tagged and must remain Twelve Data only.
    if not rows:
        return 0

    unique_rows: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in rows:
        key = (
            row["source"],
            row["instrument"],
            row["timeframe"],
            row["bar_time"],
        )
        unique_rows[key] = row

    payload = list(unique_rows.values())
    written = 0
    for offset in range(0, len(payload), 500):
        batch = payload[offset:offset + 500]
        result = client.table("market_bars").upsert(
            batch,
            on_conflict="source,instrument,timeframe,bar_time",
        ).execute()
        written += len(result.data or batch)
    return written


def load_market_ohlcv(
    client: Any,
    *,
    symbol: str,
    timeframe: str,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    """Read the canonical market_bars table using the legacy result shape."""
    query = (
        client.table("market_bars")
        .select("instrument,timeframe,bar_time,open,high,low,close,volume,is_final,provenance")
        .eq("source", "twelve_data")
        .eq("instrument", symbol)
        .eq("timeframe", timeframe.lower())
        .order("bar_time", desc=True)
        .limit(max(1, min(int(limit), 20000)))
    )
    if start_utc is not None:
        query = query.gte("bar_time", start_utc.astimezone(timezone.utc).isoformat())
    if end_utc is not None:
        query = query.lte("bar_time", end_utc.astimezone(timezone.utc).isoformat())
    result = query.execute()
    rows = result.data or []
    normalized = [
        {
            "symbol": row.get("instrument"),
            "timeframe": row.get("timeframe"),
            "ts_utc": row.get("bar_time"),
            "open": row.get("open"),
            "high": row.get("high"),
            "low": row.get("low"),
            "close": row.get("close"),
            "volume": row.get("volume"),
            "basis": (row.get("provenance") or {}).get("basis_reference"),
            "is_closed": bool(row.get("is_final", True)),
        }
        for row in rows
    ]
    return list(reversed(normalized))


def export_monthly_csv_gz(
    rows: list[dict[str, Any]],
    *,
    symbol: str,
    timeframe: str,
    output_root: str | Path = "data/ohlcv",
) -> list[Path]:
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        dt = _ts(row.get("ts_utc") or row.get("datetime"))
        if dt is None:
            continue
        bucket = dt.strftime("%Y-%m")
        buckets.setdefault(bucket, []).append(row)

    paths: list[Path] = []
    for month, bucket_rows in sorted(buckets.items()):
        path = root / f"{symbol}_{timeframe.upper()}_{month}.csv.gz"
        fields = ["symbol", "timeframe", "ts_utc", "open", "high", "low", "close", "volume", "basis", "is_closed"]
        with gzip.open(path, "wt", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for row in bucket_rows:
                writer.writerow({field: row.get(field) for field in fields})
        paths.append(path)
    return paths
