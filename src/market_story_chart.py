"""Customer-facing M15 XAUUSD price-journey + options-positioning chart.

Design goals:
- M15 is the primary execution timeframe.
- Price action and options profile use one shared CFD price coordinate.
- The right side is a dedicated, readable Call/Strike/Put ladder.
- OI change is shown as a small flow signal, not mixed into the OI bars.
- Wall/SD/structure events are source-derived; no LLM values are drawn.
"""
from __future__ import annotations

from io import BytesIO
from datetime import datetime
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

from src.volatility_profile_chart import (
    _cfd_ohlcv,
    _rolling_sd,
    _walls,
    _profile,
    _price_window_from_hilo,
)
from src.cfd_anchor import build_cfd_price_anchor

DARK = "#08100d"
PANEL = "#0c1511"
PROFILE = "#09110e"
GRID = "#1d2a24"
BORDER = "#29382f"
TEXT = "#edf4ef"
MUTED = "#7f8d85"
GREEN = "#63e35b"
RED = "#ff5d5d"
BLUE = "#4c9cff"
GOLD = "#f2bd3d"
PURPLE = "#b86cff"
CYAN = "#46d7ff"
ORANGE = "#ffb52e"


def _n(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt(v: float | None, d: int = 2) -> str:
    return f"{v:,.{d}f}" if v is not None else "—"


def _fmt_delta(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:+.0f}"


def _font_setup() -> None:
    import os
    from matplotlib.font_manager import FontProperties
    candidates = (
        "/usr/share/fonts/truetype/noto/NotoSansThaiUI-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansThaiUI-Bold.ttf",
    )
    for path in candidates:
        if os.path.exists(path):
            family = FontProperties(fname=path).get_name()
            matplotlib.rcParams["font.family"] = family
            matplotlib.rcParams["font.sans-serif"] = [family, "DejaVu Sans"]
            return
    matplotlib.rcParams["font.family"] = "DejaVu Sans"


def _dedupe_levels(rows: list[dict[str, float | None]], current: float | None, side: str, limit: int = 4) -> list[float]:
    if current is None:
        return []
    key = "call" if side == "call" else "put"
    candidates = [r for r in rows if r["strike"] > current] if side == "call" else [r for r in rows if r["strike"] < current]
    candidates.sort(key=lambda r: (-(r.get(key) or 0.0), abs(r["strike"] - current)))
    out: list[float] = []
    for r in candidates:
        level = float(r["strike"])
        if any(abs(level - x) < 0.5 for x in out):
            continue
        if (r.get(key) or 0.0) <= 0:
            continue
        out.append(level)
        if len(out) >= limit:
            break
    return out


def _select_profile(profile: list[dict[str, float | None]], current: float | None, max_rows: int = 29) -> list[dict[str, float | None]]:
    if not profile:
        return []
    if current is None:
        return sorted(profile, key=lambda r: r["strike"])[-max_rows:]

    ordered = sorted(profile, key=lambda r: abs(r["strike"] - current))
    near = ordered[:max_rows]
    strongest = sorted(profile, key=lambda r: max(r["call"] or 0.0, r["put"] or 0.0), reverse=True)[:8]
    merged = {round(float(r["strike"]), 4): r for r in near}
    for r in strongest:
        merged.setdefault(round(float(r["strike"]), 4), r)
    rows = list(merged.values())
    rows.sort(key=lambda r: abs(r["strike"] - current))
    return sorted(rows[:max_rows], key=lambda r: r["strike"])


def _event_index(candles: list[dict[str, Any]], event_time: Any) -> int | None:
    if not event_time or not candles:
        return None
    target = str(event_time).replace("Z", "")
    try:
        t = datetime.fromisoformat(target.replace("+00:00", ""))
    except ValueError:
        t = None
    best = None
    best_dist = None
    for i, row in enumerate(candles):
        raw = str(row.get("datetime") or "").replace("Z", "")
        try:
            r = datetime.fromisoformat(raw.replace("+00:00", ""))
        except ValueError:
            continue
        dist = abs((r - t).total_seconds()) if t else (0 if raw[:16] == target[:16] else 999999999)
        if best_dist is None or dist < best_dist:
            best, best_dist = i, dist
    return best


def _draw_candles(ax: Any, candles: list[dict[str, Any]]) -> None:
    width = 0.58
    for i, row in enumerate(candles):
        o, h, l, c = map(_n, (row.get("open"), row.get("high"), row.get("low"), row.get("close")))
        if None in (o, h, l, c):
            continue
        color = GREEN if c >= o else RED
        ax.vlines(i, l, h, color=color, linewidth=0.85, alpha=0.95, zorder=5)
        body_low = min(o, c)
        body_h = max(abs(c - o), 0.025)
        ax.add_patch(Rectangle((i - width / 2, body_low), width, body_h,
                               facecolor=color, edgecolor=color, linewidth=0.25, zorder=6))


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    _font_setup()
    anchor = build_cfd_price_anchor(parsed)

    # M15 is intentional: this image is the intraday execution map.
    timeframe = "m15"
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=96)
    if len(candles) < 12:
        timeframe = "h1"
        candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=72)
    if len(candles) < 3:
        raise ValueError("MARKET_STORY_NO_OHLC")

    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    stats = _rolling_sd(candles, window=min(96, len(candles)))
    mean_cfd, std_cfd = stats.get("mean"), stats.get("std")
    walls = _walls(parsed, anchor)
    profile_all = _profile(parsed, anchor)
    low, high = _price_window_from_hilo(candles, current, target_range=220.0, min_range=70.0)
    profile = _select_profile([r for r in profile_all if low <= r["strike"] <= high], current, max_rows=29)

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    psychology = raw.get("market_psychology") or {}
    squeeze = psychology.get("squeeze") or {}
    volatility = state.get("volatility") or {}

    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    call_wall, put_wall = _n(walls.get("call")), _n(walls.get("put"))
    gamma_flip = _n(walls.get("gamma"))
    wall_cluster = call_wall is not None and put_wall is not None and abs(call_wall - put_wall) < 0.25
    cluster = (call_wall + put_wall) / 2 if wall_cluster else None
    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n(parsed.get("basis_diff"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))

    fig = plt.figure(figsize=(18, 10), facecolor=DARK)
    ax = fig.add_axes([0.035, 0.095, 0.625, 0.805], facecolor=PANEL)
    px = fig.add_axes([0.675, 0.095, 0.295, 0.805], facecolor=PROFILE, sharey=ax)

    # Price journey.
    _draw_candles(ax, candles)
    ax.set_xlim(-1, len(candles) - 0.1)
    ax.set_ylim(low, high)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, linewidth=0.5, alpha=0.62)
    ax.grid(axis="x", color=GRID, linewidth=0.35, alpha=0.22)
    for s in ax.spines.values():
        s.set_color(BORDER)
        s.set_linewidth(0.7)
    ax.spines["top"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", right=True, labelright=True, left=False, labelleft=False,
                   colors="#aeb9b2", labelsize=8, length=3, pad=5)
    ax.tick_params(axis="x", colors="#77857d", labelsize=7, length=0, pad=6)

    if mean_cfd is not None and std_cfd is not None:
        for label, level, color, alpha in (
            ("+1 SD", mean_cfd + std_cfd, CYAN, 0.48),
            ("-1 SD", mean_cfd - std_cfd, CYAN, 0.48),
            ("+2 SD", mean_cfd + 2 * std_cfd, PURPLE, 0.36),
            ("-2 SD", mean_cfd - 2 * std_cfd, PURPLE, 0.36),
            ("+3 SD", mean_cfd + 3 * std_cfd, PURPLE, 0.27),
            ("-3 SD", mean_cfd - 3 * std_cfd, PURPLE, 0.27),
        ):
            if low <= level <= high:
                ax.axhline(level, color=color, linewidth=0.65, alpha=alpha, linestyle=(0, (4, 5)), zorder=1)
                ax.text(len(candles) * 0.60, level, label, color=color, fontsize=6.3,
                        ha="center", va="center", weight="bold",
                        bbox=dict(boxstyle="round,pad=0.12", facecolor=DARK, edgecolor=color, linewidth=0.7, alpha=0.92), zorder=9)

    if gamma_flip is not None and low <= gamma_flip <= high:
        ax.axhline(gamma_flip, color=ORANGE, linewidth=1.15, alpha=0.9, zorder=2)
        ax.text(len(candles) * 0.20, gamma_flip, f"FIX {gamma_flip:,.2f}", color=ORANGE, fontsize=6.7,
                ha="center", va="bottom", weight="bold",
                bbox=dict(boxstyle="round,pad=0.12", facecolor=DARK, edgecolor=ORANGE, linewidth=0.7, alpha=0.9), zorder=10)

    if wall_cluster and low <= cluster <= high:
        ax.axhline(cluster, color=GOLD, linewidth=1.55, alpha=0.96, zorder=3)
        ax.text(len(candles) * 0.47, cluster, f"WALL CLUSTER  {cluster:,.2f}", color=GOLD, fontsize=7.4,
                ha="center", va="bottom", weight="bold",
                bbox=dict(boxstyle="round,pad=0.13", facecolor=DARK, edgecolor="none", alpha=0.88), zorder=11)
    else:
        for label, level, color, va in (("CALL WALL", call_wall, BLUE, "bottom"), ("PUT WALL", put_wall, GOLD, "top")):
            if level is not None and low <= level <= high:
                ax.axhline(level, color=color, linewidth=1.1, alpha=0.86, zorder=3)
                ax.text(len(candles) * 0.47, level, f"{label}  {level:,.2f}", color=color, fontsize=6.8,
                        ha="center", va=va, weight="bold",
                        bbox=dict(boxstyle="round,pad=0.11", facecolor=DARK, edgecolor="none", alpha=0.82), zorder=10)

    for label, level, color in (("SUP", support, GOLD), ("RES", resistance, BLUE)):
        if level is not None and low <= level <= high:
            ax.axhline(level, color=color, linewidth=0.55, alpha=0.55, linestyle=(0, (2, 4)), zorder=1)

    for level in _dedupe_levels(profile_all, current, "call"):
        if call_wall is None or abs(level - call_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=BLUE, linewidth=0.42, alpha=0.22, zorder=1)
    for level in _dedupe_levels(profile_all, current, "put"):
        if put_wall is None or abs(level - put_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=GOLD, linewidth=0.42, alpha=0.20, zorder=1)

    # Observable psychology events only.
    for event in (psychology.get("wall_events") or [])[-5:]:
        idx = _event_index(candles, event.get("time"))
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue
        reaction = str(event.get("reaction") or "").upper()
        if "ACCEPT" in reaction:
            marker, color = ("▲" if "UP" in reaction else "▼"), GREEN
        elif "REJECT" in reaction:
            marker, color = "×", RED
        else:
            marker, color = "•", GOLD
        ax.scatter(idx, level, s=42, marker=marker, color=color, edgecolors=DARK, linewidths=0.5, zorder=15)
        ax.annotate(reaction.replace("_", " "), (idx, level), xytext=(0, 10 if "REJECT" not in reaction else -12),
                    textcoords="offset points", color=color, fontsize=5.7, weight="bold", ha="center",
                    va="bottom" if "REJECT" not in reaction else "top",
                    bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor="none", alpha=0.78), zorder=15)

    for event in (psychology.get("structure_events") or [])[-5:]:
        label = str(event.get("event") or "").upper()
        if label not in {"BOS", "CHOCH", "LIQUIDITY_SWEEP", "SWEEP"}:
            continue
        idx = _event_index(candles, event.get("time"))
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue
        ax.scatter(idx, level, s=24, marker="D", color=CYAN, edgecolors=DARK, linewidths=0.4, zorder=14)
        ax.annotate(label.replace("_", " "), (idx, level), xytext=(0, -11), textcoords="offset points",
                    color=CYAN, fontsize=5.3, weight="bold", ha="center", va="top", zorder=14)

    if current is not None and low <= current <= high:
        ax.axhline(current, color=GREEN, linewidth=1.0, alpha=0.95, zorder=8)

    for i in range(0, len(candles), max(1, len(candles) // 8)):
        stamp = str(candles[i].get("datetime") or "")
        label = stamp[5:16].replace("T", " ") if len(stamp) >= 16 else stamp
        ax.text(i, low, label, color="#78867e", fontsize=6.4, ha="center", va="top")

    # Dedicated right-side options profile.
    px.set_xlim(-1.0, 1.0)
    px.set_ylim(low, high)
    px.set_axisbelow(True)
    px.grid(axis="y", color=GRID, linewidth=0.42, alpha=0.42)
    for s in px.spines.values():
        s.set_color(BORDER)
        s.set_linewidth(0.65)
    px.spines["top"].set_visible(False)
    px.spines["left"].set_visible(False)
    px.spines["right"].set_visible(False)
    px.tick_params(axis="both", which="both", length=0, labelleft=False, labelright=False, labelbottom=False)

    px.text(-0.94, high, "CALL OI", color=BLUE, fontsize=7.3, weight="bold", ha="left", va="bottom")
    px.text(-0.50, high, "ΔOI", color=MUTED, fontsize=6.6, weight="bold", ha="center", va="bottom")
    px.text(0.00, high, "STRIKE", color=TEXT, fontsize=7.2, weight="bold", ha="center", va="bottom")
    px.text(0.50, high, "ΔOI", color=MUTED, fontsize=6.6, weight="bold", ha="center", va="bottom")
    px.text(0.72, high, "PUT OI", color=GOLD, fontsize=7.3, weight="bold", ha="left", va="bottom")
    px.axvline(0, color=BORDER, linewidth=0.7, alpha=0.9)

    max_oi = max(max((r["call"] or 0.0) for r in profile), max((r["put"] or 0.0) for r in profile), 1.0)
    strikes = sorted(r["strike"] for r in profile)
    step = min([b - a for a, b in zip(strikes, strikes[1:]) if b > a] or [1.0])
    bar_h = min(max(step * 0.34, 0.45), (high - low) / max(len(profile), 1) * 0.78)

    for row in profile:
        y = float(row["strike"])
        call = row["call"] or 0.0
        put = row["put"] or 0.0
        cdelta, pdelta = row.get("call_change"), row.get("put_change")
        cw = 0.40 * (call / max_oi)
        pw = 0.40 * (put / max_oi)
        if cw:
            px.add_patch(Rectangle((-0.08 - cw, y - bar_h / 2), cw, bar_h, facecolor=BLUE, edgecolor="none", alpha=0.90, zorder=3))
        if pw:
            px.add_patch(Rectangle((0.08, y - bar_h / 2), pw, bar_h, facecolor=GOLD, edgecolor="none", alpha=0.90, zorder=3))

        highlight = current is not None and abs(y - current) <= step * 0.52
        is_wall = (call_wall is not None and abs(y - call_wall) <= step * 0.52) or (put_wall is not None and abs(y - put_wall) <= step * 0.52)
        if highlight or is_wall:
            px.axhspan(y - bar_h * 0.75, y + bar_h * 0.75, color=GREEN if highlight else GOLD, alpha=0.07, zorder=0)

        px.text(-0.10, y, f"{call:,.0f}", color=TEXT, fontsize=6.0, ha="right", va="center", zorder=5)
        px.text(-0.50, y, _fmt_delta(cdelta), color=GREEN if (cdelta or 0) >= 0 else RED, fontsize=5.5, ha="center", va="center", zorder=5)
        strike_color = GREEN if highlight else GOLD if is_wall else TEXT
        px.text(0, y, f"{y:,.2f}", color=strike_color, fontsize=6.2, weight="bold", ha="center", va="center", zorder=6)
        px.text(0.50, y, _fmt_delta(pdelta), color=GREEN if (pdelta or 0) >= 0 else RED, fontsize=5.5, ha="center", va="center", zorder=5)
        px.text(0.52, y, f"{put:,.0f}", color=TEXT, fontsize=6.0, ha="left", va="center", zorder=5)

    px.text(-0.94, low, "OI = open interest", color=MUTED, fontsize=5.7, ha="left", va="top")
    px.text(0.94, low, "ΔOI = snapshot change", color=MUTED, fontsize=5.7, ha="right", va="top")

    # Header.
    fig.text(0.035, 0.965, "XAUUSD", color=TEXT, fontsize=20, weight="bold", va="top")
    fig.text(0.112, 0.966, "SPOT", color=MUTED, fontsize=8.2, weight="bold", va="top")
    fig.text(0.151, 0.966, timeframe.upper(), color=GREEN, fontsize=8.2, weight="bold", va="top")
    fig.text(0.035, 0.938, "GOLD / CFD  •  PRICE JOURNEY + POSITIONING", color=MUTED, fontsize=7.0, weight="bold", va="top")

    metrics = [
        ("PRICE", _fmt(current), GREEN),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("1SD", f"±{std_cfd:.2f}" if std_cfd is not None else "—", CYAN),
        ("IV", f"{iv:.2f}%" if iv is not None else "—", GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    ]
    x = 0.285
    for label, value, color in metrics:
        fig.text(x, 0.958, label, color=MUTED, fontsize=5.9, weight="bold", va="top")
        fig.text(x, 0.938, value, color=color, fontsize=10.5, weight="bold", va="top")
        x += 0.073

    state_label = str(psychology.get("state") or "OBSERVE").replace("_", " ")
    squeeze_label = str(squeeze.get("status") or "NOT_CONFIRMED").replace("_", " ")
    fig.text(0.965, 0.966, f"STATE {state_label}  •  SQUEEZE {squeeze_label}", color=MUTED, fontsize=6.8, ha="right", va="top")
    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "").replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    fig.text(0.965, 0.944, f"{observed[:16]} ICT" if observed else "—", color=MUTED, fontsize=6.5, ha="right", va="top")

    fig.text(0.035, 0.035, f"CFD {_fmt(current)}  •  MEAN {_fmt(mean_cfd)}  •  1SD ±{_fmt(std_cfd)}  •  {len(candles)} × {timeframe.upper()} BARS",
             color=MUTED, fontsize=6.3, va="bottom")
    fig.text(0.965, 0.035, "CALL / PUT OI  +  ΔOI  •  CFD-NORMALIZED STRIKES", color=MUTED, fontsize=6.3, ha="right", va="bottom")

    out = BytesIO()
    fig.savefig(out, format="png", dpi=170, facecolor=DARK, bbox_inches="tight", pad_inches=0.025)
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_market_story_chart"]
