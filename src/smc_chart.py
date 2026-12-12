# Price-axis contract lives in smc_chart_v2: ax.tick_params(... left=True) + MultipleLocator(10.0).
"""Minimal SMC chart renderer backed by confirmed, layered market structure.

Only close-confirmed external structure, nearest active FVG/OB and clustered
liquidity pools are rendered. Other methodologies remain separate context.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any


BG = "#0f141b"
PANEL = "#131a23"
GRID = "#27313d"
TEXT = "#edf2f7"
MUTED = "#8f9baa"
GREEN = "#4ade80"
RED = "#f87171"
BLUE = "#60a5fa"
GOLD = "#facc15"
ORANGE = "#fb923c"
PURPLE = "#c084fc"
CYAN = "#67e8f9"
ICT = timezone(timedelta(hours=7))


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt(value: Any, digits: int = 2) -> str:
    number = _n(value)
    return "—" if number is None else f"{number:,.{digits}f}"


def _time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ICT)
    except (TypeError, ValueError):
        return None


def _rows(parsed: dict[str, Any], timeframe: str, limit: int = 115) -> list[dict[str, Any]]:
    tech = parsed.get("technical_context") or {}
    raw = parsed.get("raw_series") or {}
    ohlcv = tech.get("ohlcv") or raw.get("ohlcv") or {}
    source = ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or []
    out: list[dict[str, Any]] = []

    for row in source:
        if not isinstance(row, dict):
            continue
        o = _n(row.get("open"))
        h = _n(row.get("high"))
        l = _n(row.get("low"))
        close = _n(row.get("close"))
        if None in (o, h, l, close):
            continue
        dt = _time(row.get("datetime") or row.get("time"))
        candle_range = h - l
        if dt is not None:
            minutes = dt.hour * 60 + dt.minute
            weekend = (
                (dt.weekday() == 5 and minutes >= 240)
                or dt.weekday() == 6
                or (dt.weekday() == 0 and minutes < 300)
            )
            daily_break = 240 <= minutes < 300
            if (weekend or daily_break) and candle_range < 0.25:
                continue
        if timeframe.lower() == "h1" and candle_range < 0.25:
            continue
        out.append({
            "datetime": row.get("datetime") or row.get("time") or "",
            "open": o,
            "high": h,
            "low": l,
            "close": close,
            "volume": _n(row.get("volume")) or 0.0,
        })

    return out[-limit:]


def _pivots(rows: list[dict[str, Any]], radius: int = 2) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    for i in range(radius, len(rows) - radius):
        high = rows[i]["high"]
        low = rows[i]["low"]
        left = rows[i - radius:i]
        right = rows[i + 1:i + radius + 1]
        if high >= max(x["high"] for x in left + right):
            highs.append((i, high))
        if low <= min(x["low"] for x in left + right):
            lows.append((i, low))
    # De-duplicate adjacent equal pivots.
    highs = _compress_pivots(highs, descending=True)
    lows = _compress_pivots(lows, descending=False)
    return highs, lows


def _compress_pivots(pivots: list[tuple[int, float]], descending: bool) -> list[tuple[int, float]]:
    if not pivots:
        return []
    out: list[tuple[int, float]] = [pivots[0]]
    for item in pivots[1:]:
        prev = out[-1]
        if abs(item[0] - prev[0]) <= 2:
            if (descending and item[1] > prev[1]) or ((not descending) and item[1] < prev[1]):
                out[-1] = item
        else:
            out.append(item)
    return out


def _structure_events(rows: list[dict[str, Any]], highs: list[tuple[int, float]], lows: list[tuple[int, float]]) -> list[tuple[int, float, str, str]]:
    events: list[tuple[int, float, str, str]] = []
    last_high = None
    last_low = None
    bias = "NEUTRAL"

    for i, row in enumerate(rows):
        if i >= 1:
            for idx, level in highs:
                if idx == i - 1:
                    last_high = (idx, level)
            for idx, level in lows:
                if idx == i - 1:
                    last_low = (idx, level)

        if last_high and row["close"] > last_high[1] and i > last_high[0]:
            label = "BOS" if bias in {"NEUTRAL", "BULLISH"} else "CHoCH"
            events.append((i, last_high[1], label, "UP"))
            bias = "BULLISH"
            last_high = None
        elif last_low and row["close"] < last_low[1] and i > last_low[0]:
            label = "BOS" if bias in {"NEUTRAL", "BEARISH"} else "CHoCH"
            events.append((i, last_low[1], label, "DOWN"))
            bias = "BEARISH"
            last_low = None

    return events[-8:]


def _crt_range(parsed: dict[str, Any]) -> dict[str, Any] | None:
    """Detect the latest H1/H4 candle that swept a prior range and reclaimed it."""
    candidates: list[dict[str, Any]] = []
    for tf in ("h4", "h1"):
        source = _rows(parsed, tf, 20)
        if len(source) < 3:
            continue
        for idx in range(1, len(source)):
            prev, row = source[idx - 1], source[idx]
            swept_high = row["high"] > prev["high"] and row["close"] < prev["high"]
            swept_low = row["low"] < prev["low"] and row["close"] > prev["low"]
            if swept_high or swept_low:
                candidates.append({
                    "timeframe": tf.upper(),
                    "high": row["high"],
                    "low": row["low"],
                    "eq": (row["high"] + row["low"]) / 2.0,
                    "direction": "HIGH_SWEEP" if swept_high else "LOW_SWEEP",
                    "index": idx,
                    "datetime": row["datetime"],
                })
    return candidates[-1] if candidates else None


def render_smc_chart(parsed: dict[str, Any], timeframe: str = "m15") -> bytes:
    """Render the uncluttered, close-confirmed SMC structure chart."""
    from src.smc_chart_v2 import render_smc_chart_v2
    return render_smc_chart_v2(parsed, timeframe)
