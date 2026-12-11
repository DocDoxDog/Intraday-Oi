"""Deterministic SMC / Price Action structure chart.

Presentation-only renderer. All levels come from the supplied OHLCV series:
ORB, swing structure, FVG, liquidity pools, CISD heuristic, H1 MSNR pivots,
and a conservative Wyckoff/wave context label.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.ticker import FuncFormatter, MultipleLocator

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
        if dt is not None:
            minutes = dt.hour * 60 + dt.minute
            weekend = (
                (dt.weekday() == 5 and minutes >= 240)
                or dt.weekday() == 6
                or (dt.weekday() == 0 and minutes < 300)
            )
            daily_break = 240 <= minutes < 300
            if weekend or daily_break:
                continue
        if timeframe.lower() == "h1" and (h - l) < 0.25:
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


def _fvg_zones(rows: list[dict[str, Any]]) -> list[tuple[int, float, float, str]]:
    zones: list[tuple[int, float, float, str]] = []
    for i in range(2, len(rows)):
        a, c = rows[i - 2], rows[i]
        if c["low"] > a["high"]:
            low, high = a["high"], c["low"]
            mitigated = any(r["low"] <= low for r in rows[i + 1:])
            if not mitigated:
                zones.append((i, low, high, "BULL"))
        elif c["high"] < a["low"]:
            low, high = c["high"], a["low"]
            mitigated = any(r["high"] >= high for r in rows[i + 1:])
            if not mitigated:
                zones.append((i, low, high, "BEAR"))
    return zones[-5:]


def _orb(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    latest = _time(rows[-1]["datetime"])
    if latest is None:
        return None

    sessions = [
        ("NY", 19 * 60 + 30, 20 * 60 + 30),
        ("LONDON", 14 * 60, 15 * 60),
    ]
    for name, start_min, end_min in sessions:
        session_rows = [
            r for r in rows
            if (dt := _time(r["datetime"])) is not None
            and dt.date() == latest.date()
            and start_min <= dt.hour * 60 + dt.minute < end_min
        ]
        if session_rows:
            start_index = next(
                i for i, r in enumerate(rows)
                if (dt := _time(r["datetime"])) is not None
                and dt.date() == latest.date()
                and start_min <= dt.hour * 60 + dt.minute < end_min
            )
            return {
                "name": name,
                "low": min(r["low"] for r in session_rows),
                "high": max(r["high"] for r in session_rows),
                "start_index": start_index,
            }
    return None


def _msnr_levels(rows: list[dict[str, Any]], current: float | None) -> list[float]:
    highs, lows = _pivots(rows, radius=2)
    candidates = [price for _, price in highs[-8:] + lows[-8:]]
    ranked: list[float] = []
    for level in sorted(candidates, key=lambda x: abs(x - (current or x))):
        if current is not None and abs(level - current) < 2.0:
            continue
        if all(abs(level - existing) >= 4.0 for existing in ranked):
            ranked.append(level)
        if len(ranked) >= 4:
            break
    return ranked


def _cisd_level(rows: list[dict[str, Any]], events: list[tuple[int, float, str, str]]) -> tuple[float | None, str]:
    if not events:
        return None, "—"
    idx, level, label, direction = events[-1]
    start = max(0, idx - 1)
    prior = rows[start]
    if direction == "UP":
        return prior["open"], "BULL"
    return prior["open"], "BEAR"


def _wyckoff_state(rows: list[dict[str, Any]], current: float | None) -> str:
    if len(rows) < 30:
        return "INSUFFICIENT DATA"
    recent = rows[-20:]
    earlier = rows[-60:-20] if len(rows) >= 60 else rows[:-20]
    recent_span = max(r["high"] for r in recent) - min(r["low"] for r in recent)
    earlier_span = max(r["high"] for r in earlier) - min(r["low"] for r in earlier) if earlier else recent_span
    if current is None:
        current = recent[-1]["close"]
    recent_high = max(r["high"] for r in recent)
    recent_low = min(r["low"] for r in recent)

    if recent_span < earlier_span * 0.65:
        if current <= recent_low + recent_span * 0.35:
            return "ACCUMULATION"
        if current >= recent_high - recent_span * 0.35:
            return "DISTRIBUTION"
        return "RE-ACCUMULATION"
    if current > recent_high * 0.9995:
        return "MARKUP / BREAKOUT"
    if current < recent_low * 1.0005:
        return "MARKDOWN / BREAKDOWN"
    return "RANGE / TEST"


def _wave_points(rows: list[dict[str, Any]]) -> list[tuple[int, float]]:
    highs, lows = _pivots(rows, radius=3)
    merged = sorted(highs[-5:] + lows[-5:], key=lambda x: x[0])
    if len(merged) < 5:
        return merged[-3:]
    return merged[-5:]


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


def _price_window(rows: list[dict[str, Any]], current: float | None) -> tuple[float, float]:
    low = min(r["low"] for r in rows)
    high = max(r["high"] for r in rows)
    if current is not None:
        low = min(low, current)
        high = max(high, current)
    span = max(high - low, 1.0)
    return low - span * 0.08, high + span * 0.10


def _render_smc_chart_legacy(parsed: dict[str, Any], timeframe: str = "m15") -> bytes;
    timeframe = str(timeframe or "m15").lower()
    rows = _rows(parsed, timeframe, 115)
    if len(rows) < 30:
        raise ValueError(f"SMC_{timeframe.upper()}_NOT_ENOUGH_CANDLES:{len(rows)}")

    current = _n(parsed.get("cfd_price")) or rows[-1]["close"]
    # Single source of truth: the latest candle closes at the same live CFD
    # used by the LIVE marker; retain the observed high/low envelope.
    rows[-1]["close"] = current
    rows[-1]["high"] = max(float(rows[-1]["high"]), current)
    rows[-1]["low"] = min(float(rows[-1]["low"]), current)
    highs, lows = _pivots(rows, radius=2)
    events = _structure_events(rows, highs, lows)
    fvg = _fvg_zones(rows)
    orb = _orb(rows)
    cisd, cisd_bias = _cisd_level(rows, events)
    wyckoff = _wyckoff_state(rows, current)
    wave = _wave_points(rows)
    crt = _crt_range(parsed)

    h1_rows = _rows(parsed, "h1", 115)
    msnr = _msnr_levels(h1_rows, current) if len(h1_rows) >= 20 else []
    bsl = sorted([p for _, p in highs if p > current], key=lambda x: abs(x-current))[:2]
    ssl = sorted([p for _, p in lows if p < current], key=lambda x: abs(x-current))[:2]
    low, high = _price_window(rows, current)

    fig = plt.figure(figsize=(18, 10), dpi=260, facecolor=BG)
    ax = fig.add_axes([0.045, 0.10, 0.84, 0.78], facecolor=PANEL)
    price = fig.add_axes([0.885, 0.10, 0.08, 0.78], sharey=ax, facecolor=BG)

    ax.set_xlim(-2, len(rows) + 8)
    ax.set_ylim(low, high)
    ax.yaxis.tick_left()
    ax.tick_params(axis="y", left=True, labelleft=True, colors="#94a3b8", labelsize=8.0, length=3, pad=4)
    from matplotlib.ticker import MultipleLocator, FuncFormatter
    ax.yaxis.set_major_locator(MultipleLocator(10.0))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    ax.grid(axis="y", color=GRID, linewidth=0.45, alpha=0.42)
    ax.grid(axis="x", color=GRID, linewidth=0.3, alpha=0.10)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_visible(False)

    for i, row in enumerate(rows):
        color = GREEN if row["close"] >= row["open"] else RED
        ax.vlines(i, row["low"], row["high"], color=color, linewidth=1.0, alpha=0.96, zorder=4)
        body_low = min(row["open"], row["close"])
        body_h = max(abs(row["close"] - row["open"]), 0.06)
        ax.add_patch(Rectangle(
            (i - 0.32, body_low), 0.64, body_h,
            facecolor=color, edgecolor=color, linewidth=0.45, zorder=5,
        ))

    if orb:
        y0, y1 = orb["low"], orb["high"]
        orb_start = int(orb.get("start_index") or max(0, len(rows) - 4))
        ax.add_patch(Rectangle(
            (orb_start, y0),
            max(len(rows) - orb_start, 1), max(y1 - y0, 0.25),
            facecolor=BLUE if orb["name"] == "LONDON" else PURPLE,
            edgecolor=BLUE if orb["name"] == "LONDON" else PURPLE,
            linewidth=1.0,
            linestyle=(0, (5, 4)),
            alpha=0.08,
            zorder=1,
        ))
        ax.axhline(y0, color=BLUE if orb["name"] == "LONDON" else PURPLE, linewidth=0.9, linestyle=(0, (5, 4)), alpha=0.85)
        ax.axhline(y1, color=BLUE if orb["name"] == "LONDON" else PURPLE, linewidth=0.9, linestyle=(0, (5, 4)), alpha=0.85)
        orb_color = BLUE if orb["name"] == "LONDON" else PURPLE
        ax.text(
            3, y1, f"ORB {orb['name']} HIGH {_fmt(y1)}",
            color=orb_color, fontsize=6.5, fontweight="bold",
            ha="left", va="bottom", clip_on=False,
        )
        ax.text(
            3, y0, f"ORB {orb['name']} LOW {_fmt(y0)}",
            color=orb_color, fontsize=6.5, fontweight="bold",
            ha="left", va="top", clip_on=False,
        )

    for idx, low_fvg, high_fvg, side in fvg:
        color = GREEN if side == "BULL" else RED
        ax.add_patch(Rectangle(
            (max(0, idx - 3), low_fvg),
            len(rows) - max(0, idx - 3),
            max(high_fvg - low_fvg, 0.08),
            facecolor=color,
            edgecolor=color,
            linewidth=0.8,
            alpha=0.10,
            zorder=1,
        ))
        ax.text(idx, high_fvg if side == "BULL" else low_fvg, f"FVG {side}", color=color, fontsize=6.0, fontweight="bold", va="bottom" if side == "BULL" else "top")

    for idx, level, label, direction in events:
        color = GREEN if direction == "UP" else RED
        ax.axhline(level, color=color, linewidth=1.0, linestyle=(0, (4, 4)), alpha=0.85, zorder=3)
        ax.annotate(
            label,
            (idx, level),
            xytext=(0, 7 if direction == "UP" else -7),
            textcoords="offset points",
            color=color,
            fontsize=7.0,
            fontweight="bold",
            ha="center",
            va="bottom" if direction == "UP" else "top",
        )
    if crt:
        ax.axhline(crt["high"], color=PURPLE, linewidth=1.0, linestyle=(0, (5, 4)), alpha=0.86, zorder=2)
        ax.axhline(crt["low"], color=PURPLE, linewidth=1.0, linestyle=(0, (5, 4)), alpha=0.86, zorder=2)
        ax.axhline(crt["eq"], color=PURPLE, linewidth=0.8, linestyle=(0, (2, 5)), alpha=0.65, zorder=2)
        ax.text(0.03, crt["high"], f"CRT HIGH {_fmt(crt['high'])}", transform=ax.get_yaxis_transform(),
                color=PURPLE, fontsize=6.4, fontweight="bold", ha="left", va="bottom",
                bbox=dict(boxstyle="round,pad=0.08", facecolor=PANEL, edgecolor=PURPLE, linewidth=0.35, alpha=0.88))
        ax.text(0.03, crt["low"], f"CRT LOW {_fmt(crt['low'])}", transform=ax.get_yaxis_transform(),
                color=PURPLE, fontsize=6.4, fontweight="bold", ha="left", va="top",
                bbox=dict(boxstyle="round,pad=0.08", facecolor=PANEL, edgecolor=PURPLE, linewidth=0.35, alpha=0.88))
        ax.text(0.50, crt["eq"], f"50% EQ {_fmt(crt['eq'])}", transform=ax.get_yaxis_transform(),
                color=PURPLE, fontsize=6.0, fontweight="bold", ha="center", va="center")

    # Right-side structure labels are stacked in data space so CISD/BSL/SSL/MSNR
    # remain readable even when several nodes cluster within a few points.
    right_label_specs: list[tuple[str, float, float, str, float, str]] = []
    if crt:
        right_label_specs.extend([
            ("CRT HIGH", crt["high"], crt["high"], PURPLE, 6.1, "bottom"),
            ("CRT LOW", crt["low"], crt["low"], PURPLE, 6.1, "top"),
        ])
    if cisd is not None:
        right_label_specs.append(("CISD", cisd, cisd, ORANGE, 6.7, "bottom"))
    for level in bsl:
        right_label_specs.append(("BSL", level, level, GOLD, 6.2, "bottom"))
    for level in ssl:
        right_label_specs.append(("SSL", level, level, CYAN, 6.2, "top"))
    for level in msnr:
        right_label_specs.append(("MSNR", level, level, PURPLE, 6.2, "bottom"))

    # The LIVE price line is a hard visual obstacle. Reserve a 2.5% vertical
    # band around it before placing SSL/BSL/CISD labels so pills never touch
    # the yellow execution marker.
    min_gap = max((high - low) * 0.025, 1.0)
    ordered = sorted(right_label_specs, key=lambda item: item[1])
    placed: list[tuple[str, float, float, str, float, str]] = []
    occupied = [current] if current is not None and low <= current <= high else []

    for item in ordered:
        name, level, source_level, color, size, va = item
        y = min(max(level, low + min_gap), high - min_gap)
        for _ in range(12):
            conflicts = [other for other in occupied if other is not None and abs(y - other) < min_gap]
            if not conflicts:
                break
            conflict = min(conflicts, key=lambda other: abs(y - other))
            direction = 1.0 if y >= conflict else -1.0
            candidate = min(max(y + direction * min_gap, low + min_gap), high - min_gap)
            if abs(candidate - y) < 1e-9:
                candidate = min(max(y - direction * min_gap, low + min_gap), high - min_gap)
            if abs(candidate - y) < 1e-9:
                break
            y = candidate
        placed.append((name, y, source_level, color, size, va))
        occupied.append(y)

    if placed and placed[-1][1] > high - min_gap:
        shift = placed[-1][1] - (high - min_gap)
        placed = [(name, y - shift, source_level, color, size, va) for name, y, source_level, color, size, va in placed]
    if placed and placed[0][1] < low + min_gap:
        shift = (low + min_gap) - placed[0][1]
        placed = [(name, y + shift, source_level, color, size, va) for name, y, source_level, color, size, va in placed]

    # Final LIVE guard. The first resolver already reserves LIVE, but the
    # boundary normalization above can move labels back toward the live line.
    # Re-check after normalization and enforce a >=2.5% viewport gap.
    # 2.5% is the minimum mathematical gap; add a small absolute floor
    # because the pill's glyph/bbox height can still visually touch LIVE on
    # tight gold-price windows.
    live_gap = max((high - low) * 0.025, 1.5)
    if current is not None and low <= current <= high and placed:
        adjusted = []
        for name, y, source_level, color, size, va in placed:
            if abs(y - current) < live_gap:
                direction = 1.0 if y >= current else -1.0
                candidates = (
                    min(max(current + direction * live_gap, low + live_gap), high - live_gap),
                    min(max(current - direction * live_gap, low + live_gap), high - live_gap),
                )
                candidate = max(candidates, key=lambda value: abs(value - current))
                y = candidate
            adjusted.append((name, y, source_level, color, size, va))
        placed = adjusted

    # Draw the lines at their real levels, but place labels at the collision-free
    # y positions. This keeps the evidence accurate while improving readability.
    if cisd is not None:
        ax.axhline(cisd, color=ORANGE, linewidth=1.25, linestyle=(0, (3, 4)), alpha=0.92)
    for level in bsl:
        ax.axhline(level, color=GOLD, linewidth=0.9, linestyle=(0, (2, 4)), alpha=0.85)
    for level in ssl:
        ax.axhline(level, color=CYAN, linewidth=0.9, linestyle=(0, (2, 4)), alpha=0.85)
    for level in msnr:
        ax.axhline(level, color=PURPLE, linewidth=1.0, linestyle="-", alpha=0.72)

    for name, y, source_level, color, size, va in placed:
        ax.text(
            0.985, y, f"{name} {_fmt(source_level)}",
            transform=ax.get_yaxis_transform(),
            color=color, fontsize=size, fontweight="bold",
            ha="right", va=va, clip_on=True,
            bbox=dict(boxstyle="round,pad=0.08", facecolor=PANEL, edgecolor=color,
                      linewidth=0.35, alpha=0.88),
        )

    if len(wave) >= 2:
        ax.plot(
            [point[0] for point in wave],
            [point[1] for point in wave],
            color="#94a3b8",
            linewidth=0.85,
            linestyle=(0, (4, 4)),
            alpha=0.70,
            zorder=3,
        )
    for number, (idx, level) in enumerate(wave, start=1):
        row = rows[min(max(idx, 0), len(rows) - 1)]
        is_high = abs(level - row["high"]) < abs(level - row["low"])
        ax.annotate(
            f"({number})",
            (idx, level),
            xytext=(0, -10 if is_high else 10),
            textcoords="offset points",
            color=TEXT,
            fontsize=7.2,
            fontweight="bold",
            ha="center",
            va="top" if is_high else "bottom",
            bbox=dict(boxstyle="round,pad=0.12", facecolor=BG, edgecolor="#94a3b8", linewidth=0.6, alpha=0.92),
        )

    if current is not None and low <= current <= high:
        ax.axhline(current, color="#d7ff3f", linewidth=1.8, alpha=1.0, zorder=20)

    ax.text(
        0.5, 0.52, f"XAUUSD · {timeframe.upper()} · CFD",
        transform=ax.transAxes, color="#ffffff", alpha=0.075,
        fontsize=24, fontweight="bold", ha="center", va="center", zorder=0,
    )

    price.set_ylim(low, high)
    for spine in price.spines.values():
        spine.set_visible(False)
    price.spines["right"].set_visible(True)
    price.spines["right"].set_color("#394352")
    price.spines["right"].set_linewidth(1.0)
    price.tick_params(axis="y", right=True, labelright=True, left=False, labelleft=False, colors="#e5e7eb", labelsize=8.5, length=3, pad=4)
    price.yaxis.set_major_locator(MultipleLocator(5.0))
    price.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    price.tick_params(axis="x", bottom=False, top=False, labelbottom=False)

    if current is not None:
        price.axhline(current, color="#d7ff3f", linewidth=1.4, alpha=1.0)
        price.text(0.02, current, f" {_fmt(current)} ", transform=price.get_yaxis_transform(), color="#0b0e11", fontsize=9.2, fontweight="bold", ha="left", va="center", bbox=dict(boxstyle="square,pad=0.28", facecolor="#d7ff3f", edgecolor="#d7ff3f", linewidth=0.75), clip_on=False)

    state_text = (
        f"SMC · ORB {orb['name'] if orb else 'WAIT'} · CRT {crt['timeframe'] if crt else 'WAIT'} · "
        f"CISD {cisd_bias} · ELLIOTT WAVE {len(wave)} PIVOTS"
    )
    fig.text(0.045, 0.965, "GOLD PRICE ACTION STRUCTURE", color=TEXT, fontsize=16, fontweight="bold", va="top")
    fig.text(0.045, 0.938, state_text, color=CYAN, fontsize=7.2, fontweight="bold", va="top")
    fig.text(0.985, 0.965, f"{timeframe.upper()} · {len(rows)} BARS", color=MUTED, fontsize=7.5, fontweight="bold", ha="right", va="top")
    fig.text(0.045, 0.035, "BOS / CHoCH · FVG · CRT · BSL / SSL · CISD · MSNR · ELLIOTT WAVE", color=MUTED, fontsize=6.6, va="bottom")
    fig.text(0.985, 0.035, f"CFD {_fmt(current)} · ORB {orb['name'] if orb else '—'}", color=MUTED, fontsize=6.6, ha="right", va="bottom")

    ticks = [round(i * (len(rows)-1) / 6) for i in range(7)] if len(rows) > 1 else [0]
    labels = []
    for idx in ticks:
        dt = _time(rows[idx]["datetime"])
        labels.append(dt.strftime("%H:%M") if dt else "—")
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels, color=MUTED, fontsize=7.2)
    ax.tick_params(axis="x", length=0, pad=4)
    ax.tick_params(
        axis="y", left=True, labelleft=True, right=False, labelright=False,
        colors="#94a3b8", labelsize=8.0, length=3, pad=4,
    )
    ax.yaxis.set_major_locator(MultipleLocator(10.0))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))

    out = BytesIO()
    fig.savefig(out, format="png", dpi=220, facecolor=BG, bbox_inches="tight", pad_inches=0.03, pil_kwargs={"compress_level": 9})
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_smc_chart"]



def render_smc_chart(parsed: dict[str, Any], timeframe: str = "m15") -> bytes:
    """Render the uncluttered, close-confirmed SMC structure chart."""
    from src.smc_chart_v2 import render_smc_chart_v2
    return render_smc_chart_v2(parsed, timeframe)
