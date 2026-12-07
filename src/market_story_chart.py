"""Customer-facing XAUUSD OI/SD terminal chart.

Reference-driven renderer:
- candlesticks occupy the left side;
- one shared price axis;
- SD bands and FIX/Gamma level on the same coordinate;
- Call/Put OI ladder on the right;
- each strike shows C OI, Call dOI and P OI;
- current price is a green live line;
- no narrative prose is painted into the image.
"""

from __future__ import annotations

from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.transforms import blended_transform_factory

from src.volatility_profile_chart import (
    _cfd_ohlcv,
    _rolling_sd,
    _walls,
    _profile,
    _price_window_from_hilo,
)
from src.cfd_anchor import build_cfd_price_anchor


DARK = "#0d1014"
PANEL = "#11161b"
GRID = "#202830"
TEXT = "#eef4ef"
MUTED = "#8d9892"
GREEN = "#65e35c"
RED = "#ff5d5d"
BLUE = "#55a5ff"
GOLD = "#f5bf3f"
PURPLE = "#c06cff"
CYAN = "#47d7ff"
ORANGE = "#ffb52e"


def _n(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt(v: float | None, decimals: int = 2) -> str:
    return f"{v:,.{decimals}f}" if v is not None else "—"


def _fmt_change(v: float | None) -> str:
    if v is None:
        return ""
    return f"{v:+,.0f}"


def _font_setup() -> None:
    import os
    candidates = (
        "/usr/share/fonts/truetype/noto/NotoSansThaiUI-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansThaiUI-Bold.ttf",
    )
    for path in candidates:
        if os.path.exists(path):
            from matplotlib.font_manager import FontProperties
            family = FontProperties(fname=path).get_name()
            matplotlib.rcParams["font.family"] = family
            matplotlib.rcParams["font.sans-serif"] = [family, "DejaVu Sans"]
            return
    matplotlib.rcParams["font.family"] = "DejaVu Sans"


def _draw_candles(ax, rows: list[dict[str, Any]], x_scale: float) -> None:
    width = 0.56
    for i, row in enumerate(rows):
        o = _n(row.get("open"))
        h = _n(row.get("high"))
        l = _n(row.get("low"))
        c = _n(row.get("close"))
        if None in (o, h, l, c):
            continue
        x = (i / max(1, len(rows) - 1)) * x_scale
        up = c >= o
        color = GREEN if up else RED
        ax.vlines(x, l, h, color=color, linewidth=0.85, alpha=0.95, zorder=5)
        body_low = min(o, c)
        body_h = max(abs(c - o), 0.035)
        ax.add_patch(
            Rectangle(
                (x - width / 2, body_low),
                width,
                body_h,
                facecolor=color,
                edgecolor=color,
                linewidth=0.4,
                zorder=6,
            )
        )


def _top_levels(profile: list[dict[str, Any]], current: float | None) -> tuple[list[float], list[float]]:
    above = [r for r in profile if current is None or r["strike"] > current]
    below = [r for r in profile if current is None or r["strike"] < current]
    call = sorted(above, key=lambda r: r["call"], reverse=True)[:3]
    put = sorted(below, key=lambda r: r["put"], reverse=True)[:3]
    return [r["strike"] for r in call if r["call"] > 0], [r["strike"] for r in put if r["put"] > 0]


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    _font_setup()

    timeframe = "h1"
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=72)
    if len(candles) < 3:
        timeframe = "m15"
        candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=72)
    if len(candles) < 3:
        raise ValueError("MARKET_STORY_NO_OHLC")

    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    stats = _rolling_sd(candles, window=24)
    mean_cfd = stats.get("mean")
    std_cfd = stats.get("std")
    anchor = build_cfd_price_anchor(parsed)
    walls = _walls(parsed, anchor)
    profile = _profile(parsed, anchor)

    low, high = _price_window_from_hilo(candles, current, target_range=300.0)
    profile = [r for r in profile if low <= r["strike"] <= high]
    if current is not None and len(profile) > 31:
        profile = sorted(
            sorted(profile, key=lambda r: abs(r["strike"] - current))[:31],
            key=lambda r: r["strike"],
        )
    else:
        profile = sorted(profile, key=lambda r: r["strike"])

    fig = plt.figure(figsize=(16, 9), facecolor=DARK)
    ax = fig.add_axes([0.025, 0.075, 0.95, 0.82], facecolor=PANEL)
    trans = blended_transform_factory(ax.transData, ax.transData)

    ax.set_xlim(0, 100)
    ax.set_ylim(low, high)
    ax.set_facecolor(PANEL)
    for s in ax.spines.values():
        s.set_color("#263039")
        s.set_linewidth(0.7)
    ax.spines["top"].set_visible(False)
    ax.spines["left"].set_visible(False)

    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, linewidth=0.55, alpha=0.75)
    ax.grid(axis="x", color=GRID, linewidth=0.35, alpha=0.35)
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    ax.tick_params(axis="y", right=True, labelright=True, left=False, labelleft=False,
                   colors="#aeb8b2", labelsize=8, length=3)

    chart_x = 66.0
    _draw_candles(ax, candles, chart_x)

    # SD structure.
    if mean_cfd is not None and std_cfd is not None:
        sd_specs = (
            ("+1 SD", mean_cfd + std_cfd, BLUE, 0.75, 5),
            ("-1 SD", mean_cfd - std_cfd, BLUE, 0.75, 5),
            ("+2 SD", mean_cfd + 2 * std_cfd, PURPLE, 0.55, 5),
            ("-2 SD", mean_cfd - 2 * std_cfd, PURPLE, 0.55, 5),
            ("+3 SD", mean_cfd + 3 * std_cfd, "#f04fd8", 0.50, 5),
            ("-3 SD", mean_cfd - 3 * std_cfd, "#f04fd8", 0.50, 5),
        )
        for label, level, color, alpha, dash in sd_specs:
            if low <= level <= high:
                ax.axhline(level, color=color, linewidth=0.72, alpha=alpha,
                           linestyle=(0, (4, dash)), zorder=1)
                ax.text(
                    49.0, level, label, color=color, fontsize=7.6,
                    ha="center", va="center", fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.16", facecolor=DARK,
                              edgecolor=color, linewidth=1.0, alpha=0.96),
                    zorder=10,
                )

    # FIX / Gamma Flip.
    gamma_flip = _n(walls.get("gamma"))
    if gamma_flip is not None and low <= gamma_flip <= high:
        ax.axhline(gamma_flip, color=ORANGE, linewidth=1.45, alpha=0.95, zorder=2)
        ax.text(
            20.0, gamma_flip, "FIX", color=ORANGE, fontsize=8.0,
            ha="center", va="center", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.14", facecolor=DARK,
                      edgecolor=ORANGE, linewidth=1.0, alpha=0.95),
            zorder=11,
        )

    # Canonical walls. If call/put collapse to the same level, show one cluster.
    call_wall = _n(walls.get("call"))
    put_wall = _n(walls.get("put"))
    if call_wall is not None and put_wall is not None and abs(call_wall - put_wall) < 0.25:
        cluster = (call_wall + put_wall) / 2
        ax.axhline(cluster, color=GOLD, linewidth=1.55, alpha=0.92, zorder=3)
        ax.text(
            46.0, cluster, f"WALL CLUSTER  {cluster:,.2f}",
            color=GOLD, fontsize=8.2, fontweight="bold", ha="center", va="bottom",
            bbox=dict(boxstyle="round,pad=0.12", facecolor=DARK,
                      edgecolor="none", alpha=0.85),
            zorder=12,
        )
    else:
        if call_wall is not None and low <= call_wall <= high:
            ax.axhline(call_wall, color=BLUE, linewidth=1.0, alpha=0.85, zorder=3)
            ax.text(44.0, call_wall, f"CALL WALL  {call_wall:,.2f}",
                    color=BLUE, fontsize=7.5, fontweight="bold",
                    ha="center", va="bottom", zorder=10)
        if put_wall is not None and low <= put_wall <= high:
            ax.axhline(put_wall, color=GOLD, linewidth=1.0, alpha=0.85, zorder=3)
            ax.text(44.0, put_wall, f"PUT WALL  {put_wall:,.2f}",
                    color=GOLD, fontsize=7.5, fontweight="bold",
                    ha="center", va="top", zorder=10)

    # Secondary concentration levels create the multi-wall feel from the reference.
    call_levels, put_levels = _top_levels(profile, current)
    for level in call_levels:
        if call_wall is None or abs(level - call_wall) > 0.35:
            ax.axhline(level, color=BLUE, linewidth=0.55, alpha=0.36, zorder=1)
    for level in put_levels:
        if put_wall is None or abs(level - put_wall) > 0.35:
            ax.axhline(level, color=GOLD, linewidth=0.55, alpha=0.30, zorder=1)

    # Price-journey event markers. These are tied to actual OHLC event timestamps,
    # not invented annotations. They make the image explain what happened at a node.
    psychology = (parsed.get("raw_series") or {}).get("market_psychology") or {}
    wall_events = psychology.get("wall_events") or []
    structure_events = psychology.get("structure_events") or []
    candle_times = [str(row.get("bar_time") or row.get("datetime") or "") for row in candles]

    def event_x(event_time: Any) -> float | None:
        if not event_time or not candle_times:
            return None
        target = str(event_time)
        idx = min(
            range(len(candle_times)),
            key=lambda i: abs(len(candle_times[i]) - len(target)) + (0 if candle_times[i][:16] == target[:16] else 1),
        )
        return (idx / max(1, len(candle_times) - 1)) * chart_x

    for event in wall_events[-4:]:
        level = _n(event.get("level"))
        x = event_x(event.get("time"))
        if level is None or x is None or not (low <= level <= high):
            continue
        reaction = str(event.get("reaction") or "")
        label = {
            "ACCEPT_UP": "ACCEPT",
            "REJECT_UP": "REJECT",
            "ACCEPT_DOWN": "ACCEPT",
            "REJECT_DOWN": "REJECT",
        }.get(reaction, "TOUCH")
        marker_color = GREEN if "ACCEPT" in reaction else RED if "REJECT" in reaction else GOLD
        ax.scatter([x], [level], s=24, marker="o", facecolor=marker_color,
                   edgecolor=DARK, linewidth=0.8, zorder=18)
        ax.text(x, level + (high-low)*0.012, label, color=marker_color, fontsize=6.2,
                ha="center", va="bottom", fontweight="bold", zorder=19)

    for event in structure_events[-4:]:
        x = event_x(event.get("time"))
        level = _n(event.get("level"))
        if x is None or level is None or not (low <= level <= high):
            continue
        label = str(event.get("event") or "")
        if label not in {"BOS", "CHoCH", "LIQUIDITY_SWEEP"}:
            continue
        ax.scatter([x], [level], s=20, marker="D", facecolor=CYAN,
                   edgecolor=DARK, linewidth=0.7, zorder=17)
        ax.text(x, level - (high-low)*0.012, label, color=CYAN, fontsize=5.8,
                ha="center", va="top", fontweight="bold", zorder=18)

    # Live price.
    if current is not None and low <= current <= high:
        ax.axhline(current, color=GREEN, linewidth=1.05, alpha=0.95, zorder=8)
        ax.text(
            99.2, current, f"{current:,.2f}", color=DARK, fontsize=8.5,
            fontweight="bold", ha="right", va="center",
            bbox=dict(boxstyle="round,pad=0.16", facecolor=GREEN, edgecolor=GREEN),
            zorder=20,
        )

    # Right-side OI ladder on the same price axis.
    profile_left = 71.0
    profile_right = 96.2
    strike_x = 79.7
    call_right = 77.8
    put_left = 82.0
    max_oi = max(
        max((r["call"] for r in profile), default=0.0),
        max((r["put"] for r in profile), default=0.0),
        1.0,
    )
    step = min(
        [b["strike"] - a["strike"] for a, b in zip(profile, profile[1:]) if b["strike"] > a["strike"]] or [1.0]
    )
    bar_h = max(0.26, min(step * 0.34, (high - low) / max(1, len(profile)) * 0.8))

    ax.add_patch(Rectangle((68.2, low), 30.8, high - low,
                           facecolor="#0a0e12", edgecolor="none", alpha=0.60, zorder=0))
    ax.axvline(79.7, color="#32404a", linewidth=0.6, alpha=0.85, zorder=1)

    ax.text(69.2, high - (high-low)*0.025, "CALL OI", color=BLUE,
            fontsize=7.2, weight="bold", ha="left", va="top")
    ax.text(79.7, high - (high-low)*0.025, "STRIKE", color="#c4cdc7",
            fontsize=7.2, weight="bold", ha="center", va="top")
    ax.text(83.0, high - (high-low)*0.025, "PUT OI", color=GOLD,
            fontsize=7.2, weight="bold", ha="left", va="top")

    for row in profile:
        y = row["strike"]
        call_w = (row["call"] / max_oi) * 9.7
        put_w = (row["put"] / max_oi) * 10.4

        if call_w > 0:
            ax.add_patch(Rectangle((call_right - call_w, y - bar_h/2),
                                   call_w, bar_h, facecolor=BLUE,
                                   edgecolor="none", alpha=0.88, zorder=4))
        if put_w > 0:
            ax.add_patch(Rectangle((put_left, y - bar_h/2),
                                   put_w, bar_h, facecolor=GOLD,
                                   edgecolor="none", alpha=0.90, zorder=4))

        call_text = f"C {row['call']:.0f}"
        call_change = _fmt_change(row.get("call_change"))
        if call_change:
            call_text += f" {call_change}"
        put_change = _fmt_change(row.get("put_change"))
        put_text = f"P {row['put']:.0f}"

        ax.text(68.4, y, call_text, color=TEXT, fontsize=5.9,
                ha="right", va="center", zorder=8)
        if call_change:
            ax.text(68.7, y, call_change, color=GREEN if row["call_change"] >= 0 else RED,
                    fontsize=5.4, ha="left", va="center", zorder=9)
        ax.text(79.7, y, f"{row['strike']:,.2f}", color=TEXT, fontsize=6.2,
                weight="bold", ha="center", va="center",
                bbox=dict(boxstyle="square,pad=0.08", facecolor=DARK, edgecolor="none", alpha=0.9),
                zorder=9)
        ax.text(91.0, y, put_text, color=GOLD, fontsize=5.9,
                ha="left", va="center", zorder=8)
        if put_change:
            ax.text(95.3, y, put_change, color=GREEN if row["put_change"] >= 0 else RED,
                    fontsize=5.4, ha="right", va="center", zorder=9)

    # Time labels only under the candle section.
    idxs = [0, len(candles)//4, len(candles)//2, 3*len(candles)//4, len(candles)-1]
    for idx in idxs:
        x = (idx / max(1, len(candles)-1)) * chart_x
        stamp = str(candles[idx].get("datetime") or "")
        ax.text(x, low, stamp[:10], color="#7e8984", fontsize=6.2,
                ha="center", va="top", transform=ax.transData)

    raw_state = (parsed.get("raw_series") or {}).get("market_state") or {}
    iv = _n(parsed.get("vol"))
    if iv is None:
        iv = _n((raw_state.get("volatility") or {}).get("iv"))
    basis = _n(parsed.get("basis_diff"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))
    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "").replace("T", " ")
    observed = observed.split("+")[0].replace("Z", "")

    story_state = str(psychology.get("state") or "OBSERVE").replace("_", " ")
    squeeze_state = str((psychology.get("squeeze") or {}).get("status") or "NOT_CONFIRMED").replace("_", " ")
    fig.text(0.03, 0.958, "XAUUSD SPOT", color=TEXT, fontsize=17, weight="bold", va="top")
    fig.text(0.03, 0.932, "PRICE JOURNEY / POSITIONING", color=MUTED, fontsize=7.2, weight="bold", va="top")

    fig.text(0.168, 0.958, _fmt(current), color=GREEN, fontsize=15, weight="bold", va="top")
    fig.text(0.285, 0.960, f"FUT {_fmt(futures)}", color=TEXT, fontsize=8.5, weight="bold", va="top")
    fig.text(0.39, 0.960, f"BASIS {basis:+.2f}" if basis is not None else "BASIS —",
             color=GOLD, fontsize=8.5, weight="bold", va="top")
    fig.text(0.50, 0.960, f"IV {iv:.2f}%" if iv is not None else "IV —",
             color=GREEN, fontsize=8.5, weight="bold", va="top")
    fig.text(0.61, 0.960, f"DTE {dte:.2f}" if dte is not None else "DTE —",
             color=TEXT, fontsize=8.5, weight="bold", va="top")
    fig.text(0.97, 0.960, (observed[:16] + " ICT") if observed else "XAUUSD",
             color=MUTED, fontsize=7.0, ha="right", va="top")

    if current is not None:
        fig.text(0.03, 0.035, f"CFD {_fmt(current)}  •  Mean {_fmt(mean_cfd)}  •  1SD ±{_fmt(std_cfd)}",
                 color=MUTED, fontsize=6.5, va="bottom")
    fig.text(0.97, 0.035, f"STATE {story_state} • SQUEEZE {squeeze_state} • OI POSITIONING • {timeframe.upper()}",
             color=MUTED, fontsize=6.5, ha="right", va="bottom")

    out = __import__("io").BytesIO()
    fig.savefig(out, format="png", dpi=170, facecolor=DARK, bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_market_story_chart"]
