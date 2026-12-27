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


_TIMEFRAME_MINUTES = {"m5": 5, "m15": 15, "h1": 60, "h4": 240}


def _is_closed_bar(
    value: Any,
    *,
    ts_utc: datetime,
    timeframe: str,
    now: datetime,
) -> bool:
    """Honor an explicit provider flag, otherwise infer closure from bar start + duration."""
    if isinstance(value, bool):
        return value
    if value is not None:
        normalized = str(value).strip().lower()
        if normalized in {"1", "true", "yes", "closed", "final"}:
            return True
        if normalized in {"0", "false", "no", "open", "in_progress", "in-progress"}:
            return False

    minutes = _TIMEFRAME_MINUTES.get(str(timeframe).lower())
    if minutes is None:
        return False
    return ts_utc + timedelta(minutes=minutes) <= now


def clean_ohlcv_rows(
    rows: list[dict[str, Any]],
    *,
    timeframe: str,
    market_profile: str = "GOLD_COMPOSITE",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    tf = str(timeframe).lower()
    if tf not in SUPPORTED_TIMEFRAMES:
        return []
    current = _ts(now) or datetime.now(timezone.utc)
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
            "is_closed": _is_closed_bar(
                row.get("is_closed"),
                ts_utc=ts,
                timeframe=tf,
                now=current,
            ),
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
    now: datetime | None = None,
) -> int:
    ohlcv = (technical_context or {}).get("ohlcv") or {}
    rows: list[dict[str, Any]] = []
    for timeframe in sorted(SUPPORTED_TIMEFRAMES):
        cleaned = clean_ohlcv_rows(
            ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or [],
            timeframe=timeframe,
            market_profile="GOLD_COMPOSITE",
            now=now,
        )
        for row in cleaned:
            rows.append({
                "symbol": symbol,
                "timeframe": timeframe,
                **row,
                "basis": basis,
            })

    futures = (technical_context or {}).get("futures_ohlcv") or {}
    for timeframe in sorted(SUPPORTED_TIMEFRAMES):
        cleaned = clean_ohlcv_rows(
            futures.get(timeframe) or futures.get(timeframe.upper()) or [],
            timeframe=timeframe,
            market_profile="CME_GC",
            now=now,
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

    # Overlapping Twelve Data windows can repeat a bar inside one upsert call.
    # Postgres rejects duplicate conflict keys in one statement (SQLSTATE 21000).
    unique_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        unique_rows[(row["symbol"], row["timeframe"], row["ts_utc"])] = row
    rows = list(unique_rows.values())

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
