"""SMC technique map: one price panel + a technique board.

Layout (same visual language as the market-story chart):
  * top board: ten chips (SMC, ICT, CRT, ELLIOTT, WYCKOFF, MSNR, TDT, AMDX,
    TURTLE, LIQUIDITY), each with its direction and a one-line read;
  * one panel: candles, faint OI profile, price axis and live tag together;
  * only a few overlays per technique, plus gold "confluence" zones where
    two or more techniques agree on the same price.

Set OI_SMC_LAYERS="smc,ict,..." to draw a subset of overlays (the board always
shows every technique). OI_SMC_V2=1 restores the previous minimal renderer.
"""
from __future__ import annotations

import os
import statistics
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
from matplotlib.ticker import FuncFormatter, MultipleLocator

from src import technique_engine as te
from src.auction import build_auction_profile
from src.plan_overlay import load_plan_view
from src.tv_chart import (
    OUTPUT_DPI,
    BG, DOWN, GRID, LEFT_MARGIN, FUTURE_SLOTS, MONO, MUTED, TEXT, UP,
    _draw_candles, _draw_header, _draw_oi_overlay, _extract_candles, _has_live_chart_quote,
    _extract_oi_profile, _fmt, _gutter_pill, _ict_date, _ict_label, _n,
    _spot_reference_price, _tick_step,
)

BARS = 150
HISTORY = 800
MIN_BARS = 30
GOLD = "#facc15"
BULL_C, BEAR_C, NEUT_C = "#4ade80", "#f87171", "#94a3b8"
KZ_COLORS = {"ASIA": "#8b5cf6", "LONDON": "#38bdf8", "NY AM": "#f59e0b", "NY PM": "#fb7185"}
STATUS_COLOR = {te.BULL: BULL_C, te.BEAR: BEAR_C, te.NEUTRAL: NEUT_C, te.NONE: "#475569"}
STATUS_MARK = {te.BULL: "▲", te.BEAR: "▼", te.NEUTRAL: "●", te.NONE: "–"}
BOARD_SUB = {
    "SMC": "structure", "ICT": "sessions · OTE", "CRT": "candle range", "ELLIOTT": "wave count",
    "WYCKOFF": "range · events", "MSNR": "A / V levels", "TDT": "time dilation count",
    "AMDX": "Asia → London", "TURTLE": "false break", "LIQUIDITY": "BSL / SSL",
}


def _gamma_block_rows(parsed: dict[str, Any], low: float, high: float) -> list[tuple[float, float]]:
    """Return only CFD-aligned strike/GEX rows; use validated concentration summaries as fallback."""
    state = ((parsed.get("raw_series") or {}).get("market_state") or {})
    gamma = state.get("gamma") or {}
    rows: list[tuple[float, float]] = []
    for row in gamma.get("rows") or []:
        if not isinstance(row, dict):
            continue
        strike = _n(row.get("strike_cfd"))
        gex = _n(row.get("net_gex"))
        if strike is not None and gex is not None and low <= strike <= high and gex != 0:
            rows.append((strike, gex))
    # Some snapshots retain the validated concentration aggregates but omit
    # per-strike rows. These are already converted to CFD by market_state.
    if not rows:
        for key, sign in (("positive_concentrations", 1), ("negative_concentrations", -1)):
            for row in gamma.get(key) or []:
                if not isinstance(row, dict):
                    continue
                strike = _n(row.get("strike_cfd"))
                value = _n(row.get("aggregate_gex"))
                if strike is not None and value is not None and low <= strike <= high and value != 0:
                    rows.append((strike, abs(value) * sign))
    # Merge near-identical strike rows without losing their net sign.
    merged: dict[float, float] = {}
    for strike, value in rows:
        key = round(strike, 2)
        merged[key] = merged.get(key, 0.0) + value
    return [(strike, value) for strike, value in sorted(merged.items()) if value != 0]


def _draw_gamma_blocks(ax: Any, parsed: dict[str, Any], low: float, high: float) -> None:
    """Draw validated positive/negative GEX bands on the CFD price axis."""
    rows = _gamma_block_rows(parsed, low, high)
    if not rows:
        return
    for positive, label, fill, edge in (
        (True, "+GAMMA", "#22c55e", "#86efac"),
        (False, "-GAMMA", "#ef4444", "#fca5a5"),
    ):
        selected = sorted(
            ((strike, value) for strike, value in rows if (value > 0) is positive),
            key=lambda item: abs(item[1]), reverse=True,
        )[:4]
        for strike, value in selected:
            band_half = 3.0
            band_low, band_high = max(low, strike - band_half), min(high, strike + band_half)
            if band_high <= band_low:
                continue
            ax.axhspan(band_low, band_high, color=fill, alpha=0.13, zorder=1)
            ax.axhline(band_low, color=edge, linewidth=0.55, alpha=0.42, zorder=2)
            ax.axhline(band_high, color=edge, linewidth=0.55, alpha=0.42, zorder=2)
            ax.text(
                -LEFT_MARGIN + 0.35, strike, f"{label} {_fmt(strike)}",
                color=edge, fontsize=7.8, fontweight="bold", va="center", ha="left",
                bbox=dict(boxstyle="round,pad=0.13", facecolor=BG, edgecolor=edge, alpha=0.94),
                zorder=8,
            )


def _ema_series(values: list[float], period: int) -> list[float | None]:
    if len(values) < period:
        return [None] * len(values)
    alpha = 2.0 / (period + 1.0)
    out: list[float | None] = [None] * (period - 1)
    value = sum(values[:period]) / period
    out.append(value)
    for price in values[period:]:
        value = price * alpha + value * (1.0 - alpha)
        out.append(value)
    return out


def _draw_technical_overlays(ax: Any, history: list[dict[str, Any]], offset: int) -> None:
    """Add restrained trend/volatility context, calculated from closed OHLCV bars."""
    closes = [_n(row.get("close")) for row in history]
    if not closes or any(value is None for value in closes):
        return
    prices = [float(value) for value in closes]
    x = list(range(0, len(history) - offset))
    drawn = []
    for period, label, color, width in (
        (50, "EMA 50", "#60a5fa", 1.05),
        (200, "EMA 200", "#c084fc", 1.15),
    ):
        series = _ema_series(prices, period)[offset:]
        if any(value is not None for value in series):
            ax.plot(x, series, color=color, linewidth=width, alpha=0.78, zorder=4, label=label)
            drawn.append(label)

    # Bollinger 20/2 is a volatility envelope, not a directional signal.
    if len(prices) >= 20:
        mid, upper, lower = [], [], []
        for i in range(len(prices)):
            if i < 19:
                mid.append(float("nan")); upper.append(float("nan")); lower.append(float("nan"))
                continue
            window = prices[i - 19:i + 1]
            mean = sum(window) / 20.0
            sd = statistics.pstdev(window)
            mid.append(mean); upper.append(mean + 2.0 * sd); lower.append(mean - 2.0 * sd)
        bx = list(range(0, len(history) - offset))
        ax.plot(bx, mid[offset:], color="#94a3b8", linewidth=0.65, alpha=0.36, zorder=3)
        ax.plot(bx, upper[offset:], color="#94a3b8", linewidth=0.55, alpha=0.26,
                linestyle=(0, (2, 3)), zorder=2)
        ax.plot(bx, lower[offset:], color="#94a3b8", linewidth=0.55, alpha=0.26,
                linestyle=(0, (2, 3)), zorder=2)
        drawn.append("BB 20/2")

    # Session VWAP is shown only when the source supplies positive volume for
    # every bar in the current ICT session. No tick-volume proxy is fabricated.
    try:
        ict = timezone(timedelta(hours=7))
        last_stamp = datetime.fromisoformat(str(history[-1].get("datetime") or history[-1].get("time")).replace("Z", "+00:00"))
        session_date = last_stamp.astimezone(ict).date()
        selected = []
        for i, row in enumerate(history):
            stamp = datetime.fromisoformat(str(row.get("datetime") or row.get("time")).replace("Z", "+00:00"))
            if stamp.astimezone(ict).date() == session_date:
                volume = _n(row.get("volume"))
                high = _n(row.get("high")); low = _n(row.get("low")); close = _n(row.get("close"))
                if volume is None or volume <= 0 or None in (high, low, close):
                    selected = []
                    break
                selected.append((i, (high + low + close) / 3.0, volume))
        if selected:
            total = sum(item[2] for item in selected)
            vwap = sum(price * volume for _, price, volume in selected) / total
            if offset <= selected[-1][0]:
                ax.plot([selected[0][0] - offset, selected[-1][0] - offset], [vwap, vwap],
                        color="#fbbf24", linewidth=0.95, alpha=0.78,
                        linestyle=(0, (5, 2)), zorder=4)
                drawn.append("SESSION VWAP")
    except (TypeError, ValueError, OverflowError):
        pass

    if drawn:
        ax.text(0.985, 0.985, "  ·  ".join(drawn), transform=ax.transAxes,
                color="#cbd5e1", fontsize=7.2, ha="right", va="top",
                bbox=dict(boxstyle="round,pad=0.28", facecolor=BG,
                          edgecolor="#475569", alpha=0.88), zorder=15)



def _draw_auction_profile(ax: Any, history: list[dict[str, Any]], low: float, high: float) -> None:
    """Draw a latest-ICT-session TPO profile; never mislabel bar proxies as traded volume."""
    if not history:
        return
    session_key = _ict_date(history[-1].get("datetime") or history[-1].get("time"))
    session = [
        row for row in history
        if _ict_date(row.get("datetime") or row.get("time")) == session_key
    ]
    if len(session) < 2:
        return
    result = build_auction_profile(session, bin_size=0.5, value_area_pct=0.70)
    if result.get("status") != "OK":
        return
    tpo = [
        row for row in result.get("tpo", [])
        if isinstance(row, dict) and low <= float(row.get("price", 0)) <= high
    ]
    if not tpo:
        return
    peak = max(float(row.get("count", 0)) for row in tpo) or 1.0
    x0 = -LEFT_MARGIN + 0.35
    max_width = min(4.8, LEFT_MARGIN * 0.48)
    for row in tpo:
        price, count = float(row["price"]), float(row["count"])
        width = max_width * count / peak
        ax.add_patch(Rectangle(
            (x0, price - 0.20), width, 0.40,
            facecolor="#64748b", edgecolor="none", alpha=0.25, zorder=1.1,
        ))
    levels = (
        ("TPO POC", result.get("tpo_poc"), "#f8fafc", 1.25, "-"),
        ("TPO VAH", result.get("tpo_vah"), "#38bdf8", 0.85, "--"),
        ("TPO VAL", result.get("tpo_val"), "#38bdf8", 0.85, "--"),
    )
    for label, value, color, width, style in levels:
        level = _n(value)
        if level is None or not low <= level <= high:
            continue
        ax.axhline(level, color=color, linewidth=width, linestyle=style, alpha=0.78, zorder=2.2)
        ax.text(
            -LEFT_MARGIN + 0.45, level, f"{label} {_fmt(level)}",
            color=color, fontsize=7.0, fontweight="bold", va="center", ha="left",
            bbox=dict(boxstyle="round,pad=0.12", facecolor=BG, edgecolor=color, alpha=0.88),
            zorder=9,
        )
    # TPO counts are time-at-price proxies, not exchange volume.
    ax.text(
        0.012, 0.985, f"AUCTION · TPO · {len(session)} BARS",
        transform=ax.transAxes, color="#94a3b8", fontsize=7.0, va="top", ha="left",
        bbox=dict(boxstyle="round,pad=0.20", facecolor=BG, edgecolor="#475569", alpha=0.88),
        zorder=16,
    )


def _layers() -> set[str]:
    raw = os.getenv("OI_SMC_LAYERS", "").strip().lower()
    if not raw:
        return {t.lower() for t in te.TECHNIQUES}
    return {part.strip() for part in raw.split(",") if part.strip()}


def _draw_board(fig: Any, techniques: dict[str, dict[str, Any]]) -> None:
    x0, w, gap = 0.012, 0.1855, 0.0075
    rows_y = (0.828, 0.770)
    h = 0.050
    for n, name in enumerate(te.TECHNIQUES):
        item = techniques.get(name) or te._empty()
        col, row = n % 5, n // 5
        x = x0 + col * (w + gap)
        y = rows_y[row]
        color = STATUS_COLOR.get(item["status"], NEUT_C)
        fig.add_artist(FancyBboxPatch(
            (x, y), w, h, boxstyle="round,pad=0.0,rounding_size=0.006",
            transform=fig.transFigure, facecolor="#131a24", edgecolor=color,
            linewidth=1.15 if item["status"] in (te.BULL, te.BEAR) else 0.8, alpha=0.97,
        ))
        fig.text(x + 0.008, y + h - 0.009, name, color=MUTED, fontsize=8.4, fontweight="bold",
                 fontfamily=MONO, va="top")
        fig.text(x + w - 0.008, y + h - 0.009, BOARD_SUB[name], color="#64748b", fontsize=7.4,
                 ha="right", va="top")
        fig.text(x + 0.008, y + 0.008, f"{STATUS_MARK[item['status']]} {item['headline']}",
                 color=color if item["status"] != te.NEUTRAL else TEXT, fontsize=11.2,
                 fontweight="bold", va="bottom")


# ------------------------------------------------------------- overlays


def _x(index: int, off: int) -> int:
    return index - off


def _inside(ax, y: float) -> bool:
    lo, hi = ax.get_ylim()
    return lo <= y <= hi


def _rlabel(ax, y, text, color, size=8.4, right=None):
    """Queue a right-edge level label; _flush_rlabels places them all at once."""
    lo, hi = ax.get_ylim()
    if lo <= y <= hi:
        # Queue lives on the Axes so concurrent or failed renders cannot leak labels.
        if not hasattr(ax, "_rlabels"):
            ax._rlabels = []
        ax._rlabels.append((float(y), str(text), color, size))


def layout_labels(prices, low, high, gap, merge_tol=0.35):
    """Place labels top-down without ever reordering them.

    `prices` is a list of (price, text). Returns (price, label_y, text, indexes)
    sorted from high to low. Prices within merge_tol share one label. When the
    axis is too crowded the gap shrinks instead of dropping or swapping labels.
    """
    groups: list[list] = []
    for i in sorted(range(len(prices)), key=lambda i: -prices[i][0]):
        price, text = prices[i]
        if groups and groups[-1][0] - price <= merge_tol:
            groups[-1][1].append(text)
            groups[-1][2].append(i)
        else:
            groups.append([price, [text], [i]])
    if not groups:
        return []
    if len(groups) > 1:
        gap = min(gap, (high - low) / (len(groups) - 1))
    ys = [g[0] for g in groups]
    for i in range(len(ys)):
        ys[i] = min(ys[i], high if i == 0 else ys[i - 1] - gap)
    for i in range(len(ys) - 1, -1, -1):
        ys[i] = max(ys[i], low if i == len(ys) - 1 else ys[i + 1] + gap)
    return [(g[0], y, " · ".join(dict.fromkeys(g[1])), g[2]) for g, y in zip(groups, ys)]


def _flush_rlabels(ax):
    lo, hi = ax.get_ylim()
    gap = (hi - lo) * 0.021
    x1 = ax.get_xlim()[1] - 0.5
    queue = getattr(ax, "_rlabels", [])
    placed = layout_labels([(y, t) for y, t, _, _ in queue], lo + gap / 2, hi - gap / 2, gap)
    for price, pos, text, indexes in placed:
        _, _, color, size = queue[indexes[0]]
        if abs(pos - price) > (hi - lo) * 0.004:
            ax.plot([x1 - 9.0, x1 - 6.0], [price, pos], color=color, linewidth=0.7,
                    linestyle=":", zorder=14, clip_on=False)
        ax.annotate(text, (x1, pos), xytext=(0, 0), textcoords="offset points", color=color, fontsize=size,
                    fontfamily=MONO, fontweight="bold", ha="right", va="center", zorder=15, annotation_clip=False,
                    bbox=dict(boxstyle="round,pad=0.16", facecolor="#0b1118", edgecolor=color, linewidth=0.6, alpha=0.92))
    ax._rlabels = []


def _label(ax, x, y, text, color, *, va="bottom", ha="left", size=8.8, dy=0, bg=True):
    ax.annotate(
        text, (x, y), xytext=(0, dy), textcoords="offset points", color=color, fontsize=size,
        fontfamily=MONO, fontweight="bold", ha=ha, va=va, zorder=15, annotation_clip=False,
        bbox=dict(boxstyle="round,pad=0.16", facecolor="#0b1118", edgecolor="none", alpha=0.85) if bg else None,
    )


def _draw_smc(ax, res, off, right):
    for ob in res.get("order_blocks", [])[:2]:
        x0 = max(_x(ob["index"], off), 0)
        c = BULL_C if ob["side"] == te.BULL else BEAR_C
        ax.add_patch(Rectangle((x0, ob["low"]), right - x0, ob["high"] - ob["low"], facecolor=c,
                               edgecolor=c, alpha=0.13, linewidth=0.9, zorder=1.6))
        _rlabel(ax, (ob["high"] + ob["low"]) / 2, f"OB {ob['low']:.0f}-{ob['high']:.0f}", c)
    for z in res.get("fvg", [])[:2]:
        x0 = max(_x(z["index"], off) - 2, 0)
        c = "#38bdf8"
        ax.add_patch(Rectangle((x0, z["low"]), right - x0, z["high"] - z["low"], facecolor=c,
                               edgecolor=c, alpha=0.12, linewidth=0.6, zorder=1.5))
        _rlabel(ax, (z["high"] + z["low"]) / 2, f"FVG {z['low']:.0f}-{z['high']:.0f}", c)
    for e in res.get("events", [])[-3:]:
        x0, x1 = max(_x(e["pivot_index"], off), 0), _x(e["break_index"], off)
        if x1 < 0:
            continue
        c = "#fb923c" if e["type"] == "CHoCH" else (BULL_C if e["direction"] == te.BULL else BEAR_C)
        ax.plot([x0, x1], [e["level"], e["level"]], color=c, linewidth=1.5, linestyle=(0, (4, 3)), zorder=6)
        _label(ax, (x0 + x1) / 2, e["level"], e["type"], c, va="bottom" if e["direction"] == te.BULL else "top",
               ha="center", dy=2 if e["direction"] == te.BULL else -2)
    dr = res.get("dealing_range")
    if dr:
        ax.axhline(dr["eq"], color="#64748b", linewidth=0.9, linestyle=":", zorder=1.2)
        _gutter_pill(ax, dr["eq"], f"EQ {dr['eq']:.1f} {dr['location'][:4]}", "#94a3b8", size=8.6)


def _draw_ict(ax, res, off, right, count, top):
    span = ax.get_ylim()
    for band in res.get("killzones", []):
        x0, x1 = _x(band["i0"], off), _x(band["i1"], off)
        if x1 < 0:
            continue
        x0 = max(x0, 0)
        c = KZ_COLORS.get(band["name"], "#94a3b8")
        ax.axvspan(x0 - 0.5, x1 + 0.5, ymin=0, ymax=1, color=c, alpha=0.035, linewidth=0, zorder=0.6)
        ax.axvspan(x0 - 0.5, x1 + 0.5, ymin=0.968, ymax=1, color=c, alpha=0.75, linewidth=0, zorder=2)
        if x1 - x0 >= 3:
            ax.text((x0 + x1) / 2, span[1] - (span[1] - span[0]) * 0.0165, band["name"], color="#0b1118",
                    fontsize=7.6, fontweight="bold", fontfamily=MONO, ha="center", va="center", zorder=3)
    ote = res.get("ote")
    if ote:
        x0 = max(_x(ote["to"], off), 0)
        c = "#c084fc"
        ax.add_patch(Rectangle((x0, ote["low"]), right - x0, ote["high"] - ote["low"], facecolor=c,
                               edgecolor=c, alpha=0.12, linewidth=0.8, zorder=1.4))
        _rlabel(ax, (ote["low"] + ote["high"]) / 2, f"OTE {'buy' if ote['side'] == te.BULL else 'sell'}", c)


def _draw_crt(ax, res, off, right):
    if not res.get("c1"):
        return
    c1, c2 = res["c1"], res["c2"]
    x0, x1 = max(_x(c1["i0"], off), 0), _x(c2["i1"], off)
    if x1 < 0:
        return
    c = BEAR_C if res["side"] == te.BEAR else BULL_C
    ax.add_patch(Rectangle((x0, c1["low"]), max(x1 - x0, 1), c1["high"] - c1["low"], facecolor="#94a3b8",
                           edgecolor="#cbd5e1", alpha=0.07, linewidth=0.9, linestyle="--", zorder=1.3))
    ax.plot([x0, x1], [res["eq"], res["eq"]], color="#cbd5e1", linewidth=0.8, linestyle=":", zorder=2)
    ext = c2["high"] if res["side"] == te.BEAR else c2["low"]
    ax.plot([_x(c2["i0"], off), x1], [ext, ext], color=c, linewidth=1.1, zorder=6)
    _label(ax, x0 + 0.4, c1["high"], f"CRT {res['tf']} · {res['state'].lower()}", "#cbd5e1", va="bottom", size=8.4)
    if res["state"] in {"PENDING", "FORMING"}:
        ax.plot([x1, right], [res["target"], res["target"]], color=c, linewidth=1.0, linestyle=(0, (3, 2)), zorder=5)
        _rlabel(ax, res["target"], f"CRT TP2 {res['target']:.1f}", c)
        _rlabel(ax, res["eq"], f"CRT TP1 {res['eq']:.1f}", "#cbd5e1")


def _draw_elliott(ax, res, off):
    piv = [p for p in res.get("pivots", [])]
    if not piv:
        return
    names = res.get("labels") or [str(i) for i in range(len(piv))]
    pts = [(_x(p["index"], off), p["price"], names[i] if i < len(names) else str(i), p["type"]) for i, p in enumerate(piv)]
    vis = [pt for pt in pts if pt[0] >= 0]
    if len(vis) < 2:
        return
    ax.plot([v[0] for v in vis], [v[1] for v in vis], color="#fbbf24", linewidth=1.4, alpha=0.9, zorder=5.5)
    for (i0, y0), (i1, y1) in res.get("lines", []):
        ax.plot([_x(i0, off), _x(i1, off)], [y0, y1], color="#fbbf24", linewidth=1.0, linestyle=(0, (4, 3)),
                alpha=0.7, zorder=5)
    for x, y, name, t in vis:
        ax.annotate(name, (x, y), xytext=(0, 10 if t == "H" else -10), textcoords="offset points",
                    color="#0b1118", fontsize=8.0 if len(name) > 2 else 8.6, fontweight="bold", fontfamily=MONO,
                    ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.2", facecolor="#fbbf24", edgecolor="none"), zorder=14)
    x0 = vis[0][0]
    ax.annotate(f"EW {res.get('pattern', '')} · {res.get('confidence', '')}", (x0, vis[0][1]), xytext=(0, 24 if vis[0][3] == "L" else -24),
                textcoords="offset points", color="#fbbf24", fontsize=8.2, fontweight="bold", fontfamily=MONO,
                ha="left", zorder=14)
    tgt = res.get("target")
    if tgt is not None:
        ax.plot([vis[-1][0], vis[-1][0] + 8], [tgt, tgt], color="#fbbf24", linewidth=1.0, linestyle=":", zorder=5)
        _rlabel(ax, tgt, f"EW tgt {tgt:.1f}", "#fbbf24")
    inv = res.get("invalidation")
    if inv is not None and _inside(ax, inv):
        _rlabel(ax, inv, f"EW inval {inv:.1f}", "#f87171")


def _draw_tdt(ax, res, off):
    for m in res.get("marks", []):
        x = _x(m["index"], off)
        if x < 0:
            continue
        key = m["count"] in (7, 13, 21)
        ax.annotate(str(m["count"]), (x, 0.012), xycoords=("data", "axes fraction"), color="#0b1118" if key else "#e2e8f0",
                    fontsize=8.2, fontweight="bold", fontfamily=MONO, ha="center", va="bottom", zorder=13,
                    bbox=dict(boxstyle="round,pad=0.16", facecolor="#a78bfa" if key else "#334155", edgecolor="none"))


def _draw_plan(ax, plan, current, right, count):
    long_ = plan["side"] == "LONG"
    filled = plan["mode"] == "FILLED"
    x0 = max(count - 22, 0) if filled else count - 1
    solid = (0, ()) if filled else (0, (5, 3))
    tag = f"{plan['side']} {plan['status']}" + (f" {plan['r']:+.2f}R" if filled and plan.get("r") is not None else "")
    ent_c, sl_c, tp_c = "#60a5fa", "#f87171", "#4ade80"
    tp_top = plan["targets"][0]["price"]
    ax.add_patch(Rectangle((x0, min(plan["entry"], tp_top)), right - x0, abs(tp_top - plan["entry"]), facecolor=tp_c,
                           edgecolor="none", alpha=0.07 if filled else 0.05, zorder=1.4))
    ax.add_patch(Rectangle((x0, min(plan["entry"], plan["stop"])), right - x0, abs(plan["entry"] - plan["stop"]),
                           facecolor=sl_c, edgecolor="none", alpha=0.07 if filled else 0.05, zorder=1.4))
    for lv, c, name in [(plan["entry"], ent_c, "ENTRY"), (plan["stop"], sl_c, "SL")]:
        ax.plot([x0, right], [lv, lv], color=c, linewidth=1.5 if filled else 1.1, linestyle=solid, zorder=9)
        _rlabel(ax, lv, f"{name} {lv:.1f}", c)
    if plan.get("active_stop") is not None:
        a = plan["active_stop"]
        ax.plot([x0, right], [a, a], color="#fbbf24", linewidth=1.1, linestyle=(0, (2, 2)), zorder=9)
        _rlabel(ax, a, f"SL now {a:.1f}", "#fbbf24")
    for t in plan["targets"]:
        c = tp_c
        ax.plot([x0, right], [t["price"], t["price"]], color=c, linewidth=1.1 if not t["hit"] else 1.6,
                linestyle=solid if t["hit"] or filled else (0, (3, 3)), alpha=1.0 if t["hit"] else 0.8, zorder=9)
        _rlabel(ax, t["price"], f"{t['label']} {t['price']:.1f}" + (" ✓" if t["hit"] else ""), c)
    ax.annotate(f"PLAN · {tag}", (x0 + 0.3, plan["entry"]), xytext=(0, 12 if long_ else -12), textcoords="offset points",
                color="#e2e8f0", fontsize=8.8, fontweight="bold", fontfamily=MONO, ha="left", va="center", zorder=16,
                bbox=dict(boxstyle="round,pad=0.2", facecolor="#0b1118", edgecolor=ent_c, linewidth=0.8))


def _draw_wyckoff(ax, res, off, right):
    rg = res.get("range")
    if not rg:
        return
    x0 = max(_x(rg["i0"], off), 0)
    ax.add_patch(Rectangle((x0, rg["low"]), right - x0, rg["high"] - rg["low"], facecolor="#60a5fa",
                           edgecolor="#60a5fa", alpha=0.07, linewidth=0.9, linestyle=(0, (6, 3)), zorder=1.2))
    _label(ax, x0 + 0.5, rg["high"], f"WYCKOFF {rg['bias']}", "#93c5fd", va="bottom", size=8.4)
    for ev in res.get("events", []):
        x = _x(ev["index"], off)
        if x < 0:
            continue
        c = BULL_C if ev["side"] == te.BULL else BEAR_C
        up = ev["side"] == te.BULL
        ax.annotate(ev["type"], (x, ev["price"]), xytext=(0, -26 if up else 26), textcoords="offset points",
                    color=c, fontsize=8.8, fontweight="bold", fontfamily=MONO, ha="center",
                    arrowprops=dict(arrowstyle="-|>", color=c, lw=1.1), zorder=14,
                    bbox=dict(boxstyle="round,pad=0.18", facecolor="#0b1118", edgecolor=c, linewidth=0.8))


def _draw_msnr(ax, res, off, right):
    for lv in res.get("levels", []):
        if not _inside(ax, lv["price"]):
            continue
        x0 = max(_x(lv["index"], off), 0)
        c = "#f472b6" if lv["kind"] == "A" else "#2dd4bf"
        ax.plot([x0, right], [lv["price"], lv["price"]], color=c, linewidth=1.0, zorder=3, alpha=0.9)
        _rlabel(ax, lv["price"], f"{lv['kind']} {lv['price']:.1f}", c)


def _draw_amdx(ax, res, off, right):
    a = res.get("asia")
    if not a:
        return
    x0, x1 = max(_x(a["i0"], off), 0), _x(a["i1"], off)
    if x1 < 0:
        return
    ax.add_patch(Rectangle((x0, a["low"]), max(x1 - x0, 1), a["high"] - a["low"], facecolor="#8b5cf6",
                           edgecolor="#a78bfa", alpha=0.10, linewidth=0.9, zorder=1.3))
    ax.plot([x1, right], [a["high"], a["high"]], color="#a78bfa", linewidth=0.8, linestyle=":", zorder=2)
    ax.plot([x1, right], [a["low"], a["low"]], color="#a78bfa", linewidth=0.8, linestyle=":", zorder=2)
    _label(ax, x0 + 0.4, a["high"], "AMDX · A (Asia)", "#c4b5fd", va="bottom", size=8.4)
    colors = {"A": "#f87171", "M": "#4ade80", "D": "#60a5fa", "X": "#facc15"}
    for q in res.get("quarters") or []:
        q0, q1 = max(_x(q["i0"], off), 0), _x(q["i1"], off)
        if q1 < 0:
            continue
        color = colors[q["label"]]
        ax.add_patch(Rectangle((q0 - 0.5, q["low"]), q1 - q0 + 1, q["high"] - q["low"], facecolor=color,
                               edgecolor=color, alpha=0.09, linewidth=1.0, zorder=1.25))
        _label(ax, (q0 + q1) / 2, q["high"], q["label"], color, va="top", ha="center", size=10)
    m = res.get("manip")
    if m:
        mx = _x(m["index"], off)
        if mx >= 0:
            up = m["side"] == "HIGH"
            ax.annotate("M", (mx, m["price"]), xytext=(0, 14 if up else -14), textcoords="offset points",
                        color="#c4b5fd", fontsize=9.2, fontweight="bold", fontfamily=MONO, ha="center",
                        arrowprops=dict(arrowstyle="-|>", color="#c4b5fd", lw=1.0), zorder=14,
                        bbox=dict(boxstyle="round,pad=0.18", facecolor="#0b1118", edgecolor="#a78bfa", linewidth=0.8))
        tg = res.get("targets") or {}
        for key, name, dash in (("d", "D", (0, (5, 3))), ("x", "X", (0, (1.5, 3)))):
            y = tg.get(key)
            if y is not None:
                if not _inside(ax, y):
                    continue
                ax.plot([max(mx, 0), right], [y, y], color="#a78bfa", linewidth=0.9, linestyle=dash, zorder=2)
                _rlabel(ax, y, f"{name} {y:.1f}", "#c4b5fd")


def _draw_turtle(ax, res, off):
    if res.get("level") is None or not _inside(ax, res["level"]):
        return
    x = _x(res["index"], off)
    if x < 0:
        return
    c = BULL_C if res["side"] == te.BULL else BEAR_C
    ax.plot([max(x - 17, 0), x], [res["level"], res["level"]], color=c, linewidth=1.1, linestyle=(0, (2, 2)), zorder=6)
    up = res["side"] == te.BULL
    ax.annotate("TS", (x, res["stop"]), xytext=(0, -16 if up else 16), textcoords="offset points", color=c,
                fontsize=8.8, fontweight="bold", fontfamily=MONO, ha="center",
                arrowprops=dict(arrowstyle="-|>", color=c, lw=1.0), zorder=14,
                bbox=dict(boxstyle="round,pad=0.18", facecolor="#0b1118", edgecolor=c, linewidth=0.8))


def _draw_liquidity(ax, res, off, right, count):
    shown = 0
    items = [x for x in res.get("items", []) if _inside(ax, x["level"])]
    for it in sorted(items, key=lambda x: (x.get("swept", False), abs(x["level"] - ax.get_ylim()[0]))):
        swept = bool(it.get("swept"))
        if swept and shown >= 3:
            continue
        c = "#64748b" if swept else ("#fda4af" if it["side"] == "BSL" else "#93c5fd")
        x0 = max(_x(it.get("last_pivot_index", 0), off), 0) if it.get("source") == "POOL" else 0
        ax.plot([x0, right], [it["level"], it["level"]], color=c, linewidth=0.95,
                linestyle=(0, (7, 4)) if not swept else (0, (1, 3)), zorder=3, alpha=0.9)
        name = it["source"] if it.get("source") in {"PDH", "PDL"} else it["side"]
        _rlabel(ax, it["level"], f"{'✕ ' if swept else '$ '}{name} {it['level']:.1f}", c)
        shown += 1


def _draw_confluence(ax, zones, right):
    for z in zones[:3]:
        pad = max((ax.get_ylim()[1] - ax.get_ylim()[0]) * 0.004, 0.3)
        lo, hi = z["low"] - pad, z["high"] + pad
        ax.add_patch(Rectangle((0, lo), right, hi - lo, facecolor=GOLD, edgecolor=GOLD, alpha=0.075,
                               linewidth=0.7, zorder=1.1))
        chips = "+".join(t[:4] for t in z["techniques"])
        ax.annotate(f"★{z['score']} {chips}", (-LEFT_MARGIN + 0.35, z["mid"]), xytext=(0, 0),
                    textcoords="offset points", transform=ax.get_yaxis_transform(), color="#0b1118", fontsize=9.0,
                    fontweight="bold", fontfamily=MONO, ha="left", va="center", annotation_clip=False, zorder=16,
                    bbox=dict(boxstyle="round,pad=0.26,rounding_size=0.5", facecolor=GOLD, edgecolor=GOLD))


# ---------------------------------------------------------------- render
def render_smc_technique_chart(parsed: dict[str, Any], timeframe: str = "m15") -> bytes:
    tf = str(timeframe or "m15").lower()
    if tf not in {"m15", "h1"}:
        raise ValueError(f"SMC_UNSUPPORTED_TIMEFRAME:{tf}")
    history = _extract_candles(parsed, tf, HISTORY)
    if len(history) < MIN_BARS:
        raise ValueError(f"SMC_{tf.upper()}_NOT_ENOUGH_CANDLES:{len(history)}")

    spot = _spot_reference_price(parsed)
    candles = history[-BARS:]
    # Same price rule as GOLD MARKET, so both charts show one number.
    live = _has_live_chart_quote(parsed, tf, candles)
    current = spot if live and spot is not None else _n(candles[-1]["close"])
    off = len(history) - len(candles)
    count = len(candles)

    analysis = te.analyze(history, tf, float(current), parsed) if len(history) >= 40 else {"techniques": {}, "confluence": []}
    techniques = analysis.get("techniques", {})
    zones = analysis.get("confluence", [])
    layers = _layers()

    lows = [c["low"] for c in candles] + [float(current)]
    highs_ = [c["high"] for c in candles] + [float(current)]
    plan = load_plan_view(parsed)
    lo, hi = min(lows), max(highs_)
    if plan:
        # This is the active/pending plan chart: include the complete target ladder.
        for lv in [plan["entry"], plan["stop"], *[t["price"] for t in plan["targets"]]]:
            lo, hi = min(lo, lv), max(hi, lv)
    # Keep nearby, CFD-aligned Gamma blocks in frame without allowing distant
    # strikes to distort the technical price scale.
    for gamma_level, _gex in _gamma_block_rows(parsed, float(current) - 30.0, float(current) + 30.0):
        lo, hi = min(lo, gamma_level), max(hi, gamma_level)
    pad = max((hi - lo) * 0.10, 4.0)
    low, high = lo - pad, hi + pad

    futures = _n(parsed.get("future_price"))
    basis = futures - current if live and spot is not None and futures is not None else _n(parsed.get("basis_diff"))
    if basis is None and futures is not None:
        basis = futures - current

    fig = plt.figure(figsize=(18.0, 12.2), facecolor=BG)
    ax = fig.add_axes([0.012, 0.075, 0.947, 0.672], facecolor=BG)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.spines["right"].set_visible(True)
    ax.spines["right"].set_color("#394352")
    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, linewidth=0.48, alpha=0.52)
    ax.grid(axis="x", color=GRID, linewidth=0.45, alpha=0.40)

    right = count + FUTURE_SLOTS
    ax.set_xlim(-LEFT_MARGIN, right)
    ax.set_ylim(low, high)
    ax.tick_params(axis="x", colors=TEXT, labelsize=9.4, length=0, pad=4)
    ax.tick_params(axis="y", left=True, labelleft=True, right=True, labelright=True, colors="#e2e8f0",
                   labelsize=9.4, length=3, pad=4)
    ax.yaxis.set_major_locator(MultipleLocator(_tick_step(high - low, 24, (5.0, 10.0, 20.0, 25.0, 50.0, 100.0))))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))

    _draw_header(fig, parsed, tf, title="GOLD TECHNIQUE MAP", current_price=float(current), last_bar_time=candles[-1].get("datetime") or candles[-1].get("time"), live_bar=live)
    _draw_board(fig, techniques)

    profile = _extract_oi_profile(parsed, basis if basis is not None else 0.0)
    if profile:
        _draw_oi_overlay(ax, profile, low, high, current=current, frac=0.20, labels=False, alpha_scale=0.55)

    _draw_auction_profile(ax, history, low, high)
    _draw_gamma_blocks(ax, parsed, low, high)
    _draw_candles(ax, candles)
    _draw_technical_overlays(ax, history, off)

    if techniques:
        if "smc" in layers:
            _draw_smc(ax, techniques["SMC"], off, right)
        if "ict" in layers:
            _draw_ict(ax, techniques["ICT"], off, right, count, high)
        if "crt" in layers:
            _draw_crt(ax, techniques["CRT"], off, right)
        if "wyckoff" in layers:
            _draw_wyckoff(ax, techniques["WYCKOFF"], off, right)
        if "amdx" in layers:
            _draw_amdx(ax, techniques["AMDX"], off, right)
        if "msnr" in layers:
            _draw_msnr(ax, techniques["MSNR"], off, right)
        if "liquidity" in layers:
            _draw_liquidity(ax, techniques["LIQUIDITY"], off, right, count)
        if "turtle" in layers:
            _draw_turtle(ax, techniques["TURTLE"], off)
        if "elliott" in layers:
            _draw_elliott(ax, techniques["ELLIOTT"], off)
        if "tdt" in layers:
            _draw_tdt(ax, techniques["TDT"], off)
        _draw_confluence(ax, zones, right)

    if plan:
        _draw_plan(ax, plan, current, right, count)
    _flush_rlabels(ax)
    ax.axhline(current, color="#22c55e", linewidth=1.1, linestyle=(0, (1.5, 2.5)), zorder=20)
    ax.annotate(
        f" {_fmt(current)} ", xy=(1.0, current), xycoords=("axes fraction", "data"), xytext=(3, 0),
        textcoords="offset points", color="#ffffff", fontsize=11.5, fontweight="bold", ha="left", va="center",
        annotation_clip=False, zorder=24,
        bbox=dict(boxstyle="square,pad=0.22", facecolor="#16a34a", edgecolor="#16a34a", linewidth=0.5),
    )

    # Time axis (Bangkok / ICT).
    final_tick = count - 1
    interval = max(1, count // 8)
    gap = max(6, count // 14)
    ticks = [i for i in range(0, count, interval) if abs(i - final_tick) >= gap] + [final_tick]
    labels, prev = [], None
    for i in ticks:
        d = _ict_date(candles[i]["datetime"])
        labels.append(_ict_label(candles[i]["datetime"], with_date=(prev is not None and d != prev)))
        prev = d
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels)

    fig.text(0.015, 0.030,
             f"{tf.upper()} · {count} bars · time = ICT (UTC+7) · sessions use New York clock · "
             "★ = independent evidence types in the zone",
             color=MUTED, fontsize=8.4, va="bottom")
    fig.text(0.985, 0.030,
             "Elliott and Wyckoff are heuristic candidates, not forecasts · OI column shows call / put by strike",
             color=MUTED, fontsize=7.8, ha="right", va="bottom")

    out = BytesIO()
    fig.savefig(out, format="png", dpi=OUTPUT_DPI, facecolor=BG, bbox_inches="tight", pad_inches=0.035,
                pil_kwargs={"compress_level": 6})
    plt.close(fig)
    return out.getvalue()
