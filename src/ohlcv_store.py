"""Persistent OHLCV warehouse helpers for Supabase and GitHub archives."""
from __future__ import annotations

import csv
import gzip
import io
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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


def is_market_closed_bar(ts_utc: datetime) -> bool:
    local = ts_utc.astimezone(timezone.utc).replace(tzinfo=timezone.utc)
    # Convert to ICT without external dependencies.
    minutes = (local.hour + ICT_OFFSET_HOURS) % 24 * 60 + local.minute
    weekday = (local.weekday())  # Mon=0..Sun=6
    weekend = (
        weekday == 5
        or weekday == 6
        or (weekday == 0 and minutes < 5 * 60)
        or (weekday == 4 and minutes >= 5 * 60)
    )
    daily_break = 4 * 60 <= minutes < 5 * 60
    return weekend or daily_break


def clean_ohlcv_rows(rows: list[dict[str, Any]], *, timeframe: str) -> list[dict[str, Any]]:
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
        if is_market_closed_bar(ts):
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
    symbol: str = "XAUUSD",
    futures_symbol: str = "GC",
    basis: float | None = None,
) -> int:
    ohlcv = (technical_context or {}).get("ohlcv") or {}
    rows: list[dict[str, Any]] = []
    for timeframe in SUPPORTED_TIMEFRAMES:
        cleaned = clean_ohlcv_rows(
            ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or [],
            timeframe=timeframe,
        )
        for row in cleaned:
            rows.append({
                "symbol": symbol,
                "timeframe": timeframe,
                **row,
                "basis": basis,
            })

    futures = (technical_context or {}).get("futures_ohlcv") or {}
    for timeframe in SUPPORTED_TIMEFRAMES:
        cleaned = clean_ohlcv_rows(
            futures.get(timeframe) or futures.get(timeframe.upper()) or [],
            timeframe=timeframe,
        )
        for row in cleaned:
            rows.append({
                "symbol": futures_symbol,
                "timeframe": timeframe,
                **row,
                "basis": basis,
            })

    if not rows:
        return 0
    # Keep batches small to avoid large PostgREST payloads.
    written = 0
    for start in range(0, len(rows), 500):
        payload = rows[start:start + 500]
        result = (
            client.table("market_ohlcv")
            .upsert(payload, on_conflict="symbol,timeframe,ts_utc")
            .execute()
        )
        written += len(result.data or payload)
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
    query = (
        client.table("market_ohlcv")
        .select("symbol,timeframe,ts_utc,open,high,low,close,volume,basis,is_closed")
        .eq("symbol", symbol)
        .eq("timeframe", timeframe.lower())
        .order("ts_utc", desc=True)
        .limit(max(1, min(int(limit), 20000)))
    )
    if start_utc is not None:
        query = query.gte("ts_utc", start_utc.astimezone(timezone.utc).isoformat())
    if end_utc is not None:
        query = query.lte("ts_utc", end_utc.astimezone(timezone.utc).isoformat())
    result = query.execute()
    return list(reversed(result.data or []))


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
