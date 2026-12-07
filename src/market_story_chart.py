"""M15 customer-facing Gold desk chart.

Design goals:
- M15 is the primary price journey, not H1.
- The right side is a dedicated, readable options ladder.
- Price, SD, gamma flip, walls and current price share one CFD axis.
- Call/Put OI and ΔOI are shown by strike without pretending OI identifies the trader.
- The chart is visual evidence only; narrative belongs in Telegram text.
"""
from __future__ import annotations

from io import BytesIO
from typing import Any

from src.cfd_anchor import build_cfd_price_anchor, futures_to_cfd
from src.volatility_profile_chart import (
    _font_setup,
    _n,
    _rolling_sd,
    _price_window_from_hilo,
)

DARK = "#070d0a"
PANEL = "#0b1410"
PANEL_2 = "#0e1914"
GRID = "#1d2923"
TEXT = "#eef4ef"
MUTED = "#8e9d95"
GREEN = "#63df5c"
RED = "#ff5e61"
BLUE = "#5da4ff"
GOLD = "#f2c34e"
PURPLE = "#b77cff"
CYAN = "#5ed9e8"
WHITE = "#ffffff"


def _bars(parsed: dict[str, Any], timeframe: str = "m15", limit: int = 96) -> list[dict[str, float | str | None]]:
    rows = list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe)) or [])
    out: list[dict[str, float | str | None]] = []
    for row in rows[-limit:]:
        op, hi, lo, close = (_n(row.get(k)) for k in ("open", "high", "low", "close"))
        if None in (op, hi, lo, close):
            continue
        out.append({
            "datetime": row.get("datetime") or row.get("bar_time"),
            "open": op, "high": hi, "low": lo, "close": close,
        })
    return out


def _walls(parsed: dict[str, Any], anchor: dict[str, Any]) -> dict[str, float | None]:
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    gex = raw.get("gex") or {}

    def level(name: str) -> float | None:
        value = _n(gamma.get(name))
        if value is not None:
            return value
        return futures_to_cfd(gex.get(name), anchor)

    return {
        "call": level("call_wall"),
        "put": level("put_wall"),
        "flip": level("gamma_flip") if level("gamma_flip") is not None else level("gamma_wall"),
    }


def _profile(parsed: dict[str, Any], anchor: dict[str, Any]) -> list[dict[str, Any]]:
    rows = list(((parsed.get("raw_series") or {}).get("strike_rows") or []))
    out = []
    for row in rows:
        strike = _n(row.get("strike_cfd"))
        if strike is None:
            strike = futures_to_cfd(row.get("strike"), anchor)
        if strike is None:
            continue
        out.append({
            "strike": strike,
            "call": _n(row.get("oiCall")) or 0.0,
            "put": _n(row.get("oiPut")) or 0.0,
            "call_change": _n(row.get("oiCallChange")),
            "put_change": _n(row.get("oiPutChange")),
        })
    out.sort(key=lambda x: x["strike"])
    return out


def _psychology(parsed: dict[str, Any]) -> dict[str, Any]:
    return ((parsed.get("raw_series") or {}).get("market_psychology") or {})


def _fmt(v: Any, digits: int = 2) -> str:
    n = _n(v)
    return f"{n:,.{digits}f}" if n is not None else "—"


def _status_text(parsed: dict[str, Any]) -> tuple[str, str, str]:
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    psych = _psychology(parsed)
    gex = _n(gamma.get("net_gex"))
    gamma_label = "GAMMA +" if gex is not None and gex > 0 else "GAMMA −" if gex is not None and gex < 0 else "GAMMA ?"
    squeeze = str((psych.get("squeeze") or {}).get("status") or "NOT_CONFIRMED").replace("_", " ")
    state = str(psych.get("state") or "OBSERVE").replace("_", " ")
    return gamma_label, squeeze, state


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    """Render the M15 Price Journey + Options Positioning chart."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib.transforms import blended_transform_factory

    _font_setup()
    anchor = build_cfd_price_anchor(parsed)
    candles = _bars(parsed, "m15", limit=96)
    if not candles:
        # A degraded run should not silently become H1; fail clearly so the
        # caller can use the existing volatility chart as a genuine fallback.
        raise ValueError("MARKET_STORY_NO_M15_OHLC")

    current = _n(parsed.get("cfd_price"))
    futures = _n(parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol"))
    dte = _n(parsed.get("dte"))
    stats = _rolling_sd(candles, window=min(32, len(candles)))
    mean_cfd, std_cfd = stats["mean"], stats["std"]
    walls = _walls(parsed, anchor)
    profile = _profile(parsed, anchor)

    low, high = _price_window_from_hilo(
        candles, current, target_range=180.0, min_range=60.0
    )

    if profile:
        visible = [r for r in profile if low <= r["strike"] <= high]
        if visible:
            ladder = sorted(visible, key=lambda r: abs(r["strike"] - (current or 0.0)))[:37]
            ladder = sorted(ladder, key=lambda r: r["strike"])
        else:
            ladder = sorted(profile, key=lambda r: abs(r["strike"] - (current or 0.0)))[:31]
            ladder = sorted(ladder, key=lambda r: r["strike"])
    else:
        ladder = []

    gamma_label, squeeze_label, state_label = _status_text(parsed)
    psych = _psychology(parsed)

    fig = plt.figure(figsize=(20, 10), dpi=160, facecolor=DARK)
    gs = fig.add_gridspec(
        nrows=1, ncols=2,
        left=0.025, right=0.985, bottom=0.075, top=0.805,
        width_ratios=[0.69, 0.31], wspace=0.008,
    )
    ax = fig.add_subplot(gs[0, 0], facecolor=PANEL)
    px = fig.add_subplot(gs[0, 1], sharey=ax, facecolor=PANEL_2)

    # Header: compact desk terminal, with only decision-relevant numbers.
    fig.text(0.025, 0.965, "XAUUSD", color=TEXT, fontsize=20, weight="bold", va="top")
    fig.text(0.105, 0.966, "SPOT", color=MUTED, fontsize=8.5, weight="bold", va="top")
    fig.text(0.145, 0.966, "•", color=GREEN, fontsize=12, va="top")
    fig.text(0.160, 0.966, "M15", color=CYAN, fontsize=8.5, weight="bold", va="top")
    fig.text(0.025, 0.934, "GOLD / CFD  •  PRICE JOURNEY + POSITIONING",
             color="#66756e", fontsize=7.2, weight="bold", va="top")

    metrics = [
        ("PRICE", _fmt(current), GREEN),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("IV", f"{iv:.2f}%" if iv is not None else "—", CYAN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    ]
    x = 0.265
    for label, value, color in metrics:
        fig.text(x, 0.949, label, color="#66756e", fontsize=6.5, weight="bold", va="top")
        fig.text(x, 0.925, value, color=color, fontsize=12, weight="bold", va="top")
        x += 0.105

    for i, (label, color) in enumerate(((gamma_label, PURPLE), (squeeze_label, CYAN), (state_label, GOLD))):
        fig.text(
            0.775 + i * 0.072, 0.946, label, color=DARK, fontsize=5.7,
            weight="bold", ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.30", facecolor=color, edgecolor=color, linewidth=0.5),
        )

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "")
    observed = observed.replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    fig.text(0.985, 0.974, f"{observed[:16]} ICT" if observed else "—",
             color="#697770", fontsize=7.0, ha="right", va="top")

    # Price pane.
    for spine in ax.spines.values():
        spine.set_color("#23322b")
    ax.spines["left"].set_visible(False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_color("#34453c")
    ax.spines["bottom"].set_color("#34453c")
    ax.set_xlim(-1, len(candles))
    ax.set_ylim(low, high)
    ax.grid(True, color=GRID, linewidth=0.45, alpha=0.55)
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", colors="#7e8d84", labelsize=7, length=0, pad=7)
    ax.tick_params(axis="y", right=True, labelright=True, left=False, labelleft=False,
                   colors="#a8b2ac", labelsize=7.2, length=3, pad=6)

    for i, row in enumerate(candles):
        up = row["close"] >= row["open"]
        color = GREEN if up else RED
        ax.vlines(i, row["low"], row["high"], color=color, linewidth=0.85, alpha=0.9, zorder=4)
        bottom = min(row["open"], row["close"])
        body = max(abs(row["close"] - row["open"]), 0.03)
        ax.add_patch(Rectangle((i - 0.30, bottom), 0.60, body,
                               facecolor=color, edgecolor=color, linewidth=0.25, zorder=5))

    # SD bands: useful context, deliberately quieter than walls.
    if mean_cfd is not None and std_cfd is not None:
        for k, color, alpha in ((-3, PURPLE, 0.28), (-2, PURPLE, 0.36), (-1, BLUE, 0.48),
                                (1, BLUE, 0.48), (2, PURPLE, 0.36), (3, PURPLE, 0.28)):
            level = mean_cfd + k * std_cfd
            if low <= level <= high:
                ax.axhline(level, color=color, linestyle=(0, (4, 5)), linewidth=0.7, alpha=alpha, zorder=1)
                ax.text(len(candles) * 0.60, level, f"{k:+d} SD",
                        color=color, fontsize=6.5, weight="bold", va="bottom",
                        bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor="none", alpha=0.75),
                        zorder=7)

    if mean_cfd is not None:
        ax.axhline(mean_cfd, color="#7c8b83", linewidth=0.55, alpha=0.25, zorder=1)

    # Gamma concentration map: show the strongest additional GEX nodes so the
    # chart does not collapse Gamma into a single wall. These are context levels,
    # not automatic support/resistance or trade targets.
    gamma_state = ((parsed.get("raw_series") or {}).get("market_state") or {}).get("gamma") or {}
    concentration_levels: list[tuple[float, str, float]] = []
    for key, label in (("positive_concentrations", "GEX+", 1.0), ("negative_concentrations", "GEX-", -1.0)):
        for item in gamma_state.get(key) or []:
            level = _n(item.get("strike_cfd")) if isinstance(item, dict) else None
            magnitude = abs(_n(item.get("aggregate_gex")) or 0.0) if isinstance(item, dict) else 0.0
            if level is not None and low <= level <= high:
                concentration_levels.append((level, label, magnitude))
    concentration_levels.sort(key=lambda x: x[2], reverse=True)
    seen_levels: set[float] = set()
    for level, label, _magnitude in concentration_levels[:6]:
        if level in seen_levels or level in {walls.get("call"), walls.get("put"), walls.get("flip")}:
            continue
        seen_levels.add(level)
        color = CYAN if label == "GEX+" else RED
        ax.axhline(level, color=color, linewidth=0.55, alpha=0.28, zorder=1)
        ax.text(0.61, level, label, transform=blended_transform_factory(ax.transAxes, ax.transData),
                color=color, fontsize=5.5, weight="bold", ha="right", va="bottom", alpha=0.8, zorder=6)

    # Structural levels. Multiple gamma concentrations are kept subtle.
    level_specs = [
        ("CALL WALL", walls.get("call"), BLUE, 1.35),
        ("PUT WALL", walls.get("put"), GOLD, 1.35),
        ("GAMMA FLIP", walls.get("flip"), PURPLE, 1.05),
    ]
    for label, level, color, width in level_specs:
        if level is None or not (low <= level <= high):
            continue
        ax.axhline(level, color=color, linewidth=width, alpha=0.9, zorder=2)
        ax.text(
            0.015, level, f" {label}  {_fmt(level)} ",
            transform=blended_transform_factory(ax.transAxes, ax.transData),
            color=color, fontsize=6.7, weight="bold", ha="left", va="bottom",
            bbox=dict(boxstyle="round,pad=0.13", facecolor=DARK, edgecolor=color, linewidth=0.45, alpha=0.92),
            zorder=9,
        )

    if current is not None:
        ax.axhline(current, color=GREEN, linewidth=1.0, alpha=0.9, zorder=8)
        ax.text(
            0.995, current, f" {_fmt(current)} ",
            transform=blended_transform_factory(ax.transAxes, ax.transData),
            color=DARK, fontsize=8, weight="bold", ha="right", va="center",
            bbox=dict(boxstyle="round,pad=0.18", facecolor=GREEN, edgecolor=GREEN),
            zorder=12,
        )

    # Price-journey markers: only the last observable wall interactions.
    wall_events = list(psych.get("wall_events") or [])[-6:]
    if wall_events:
        for event in wall_events:
            y = _n(event.get("level"))
            if y is None or not (low <= y <= high):
                continue
            time_str = str(event.get("time") or "")
            idx = None
            for j, row in enumerate(candles):
                if str(row.get("datetime") or "") == time_str:
                    idx = j
            if idx is None:
                continue
            reaction = str(event.get("reaction") or "")
            marker = "^" if "ACCEPT_UP" in reaction else "v" if "ACCEPT_DOWN" in reaction else "x"
            color = GREEN if "ACCEPT" in reaction else RED
            ax.scatter([idx], [y], marker=marker, s=34, color=color, zorder=13)
            ax.text(idx, y, "  " + reaction.replace("_", " "), color=color, fontsize=5.4,
                    va="bottom", ha="left", zorder=13)

    # X labels.
    if candles:
        ticks = sorted(set([0, len(candles)//4, len(candles)//2, 3*len(candles)//4, len(candles)-1]))
        ax.set_xticks(ticks)
        ax.set_xticklabels(
            [str(candles[i].get("datetime") or "")[:16].replace("T", "\n") for i in ticks],
            color="#7d8a84", fontsize=6.8,
        )

    ax.set_ylabel("")
    ax.set_title("M15 PRICE JOURNEY", loc="left", color=TEXT, fontsize=8.5, weight="bold", pad=9)

    # Right options ladder: intentionally isolated from the candle area.
    for spine in px.spines.values():
        spine.set_color("#23322b")
    px.spines["left"].set_color("#304039")
    px.spines["right"].set_visible(False)
    px.spines["top"].set_visible(False)
    px.spines["bottom"].set_color("#34453c")
    px.set_xlim(-1, 1)
    px.set_ylim(low, high)
    px.tick_params(axis="y", left=False, labelleft=False, right=False, labelright=False)
    px.tick_params(axis="x", bottom=False, labelbottom=False)
    px.grid(False)
    px.set_title("OPTIONS POSITIONING", loc="left", color=TEXT, fontsize=8.5, weight="bold", pad=9)

    # Headers.
    px.text(0.245, 1.018, "CALL OI", transform=px.transAxes, color=BLUE, fontsize=6.8, weight="bold", ha="right")
    px.text(0.435, 1.018, "ΔOI", transform=px.transAxes, color=GREEN, fontsize=6.0, weight="bold", ha="right")
    px.text(0.500, 1.018, "STRIKE", transform=px.transAxes, color=TEXT, fontsize=6.8, weight="bold", ha="center")
    px.text(0.565, 1.018, "PUT OI", transform=px.transAxes, color=GOLD, fontsize=6.8, weight="bold", ha="left")
    px.text(0.755, 1.018, "ΔOI", transform=px.transAxes, color=GREEN, fontsize=6.0, weight="bold", ha="left")

    # Faint center column and wall bands.
    px.axvline(0.50, color="#304039", linewidth=0.7, alpha=0.8)
    for label, level, color in level_specs:
        if level is not None and low <= level <= high:
            px.axhline(level, color=color, linewidth=0.85, alpha=0.55, zorder=1)

    if current is not None:
        px.axhline(current, color=GREEN, linewidth=1.0, alpha=0.85, zorder=2)
        px.text(0.985, current, _fmt(current), transform=blended_transform_factory(px.transAxes, px.transData),
                color=DARK, fontsize=6.8, weight="bold", ha="right", va="center",
                bbox=dict(boxstyle="round,pad=0.15", facecolor=GREEN, edgecolor=GREEN), zorder=12)

    if ladder:
        max_oi = max(max((r["call"] for r in ladder), default=0), max((r["put"] for r in ladder), default=0)) or 1
        strikes = [r["strike"] for r in ladder]
        gaps = [b-a for a,b in zip(strikes, strikes[1:]) if b > a]
        gap = min(gaps) if gaps else 5.0
        bar_h = max(min(gap * 0.28, (high-low) / max(len(ladder),1) * 0.72), 0.18)
        left_bar_start, left_bar_end = 0.06, 0.38
        right_bar_start, right_bar_end = 0.62, 0.94
        trans = blended_transform_factory(px.transAxes, px.transData)

        for row in ladder:
            y = row["strike"]
            cw = (row["call"] / max_oi) * (left_bar_end-left_bar_start)
            pw = (row["put"] / max_oi) * (right_bar_end-right_bar_start)
            px.add_patch(Rectangle((left_bar_end-cw, y-bar_h/2), cw, bar_h,
                                   transform=trans, facecolor=BLUE, edgecolor="none", alpha=0.9, zorder=3))
            px.add_patch(Rectangle((right_bar_start, y-bar_h/2), pw, bar_h,
                                   transform=trans, facecolor=GOLD, edgecolor="none", alpha=0.9, zorder=3))

            cchg = row.get("call_change")
            pchg = row.get("put_change")
            c_text = f"{int(round(row['call']))}" + (f" {cchg:+.0f}" if cchg is not None else "")
            p_text = f"{int(round(row['put']))}" + (f" {pchg:+.0f}" if pchg is not None else "")
            px.text(left_bar_start-0.012, y, c_text, transform=trans, color="#dce6df",
                    fontsize=5.6, ha="right", va="center")
            px.text(0.50, y, f"{row['strike']:,.2f}", transform=trans, color=TEXT,
                    fontsize=6.1, weight="bold", ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.07", facecolor=DARK, edgecolor="none", alpha=0.80))
            px.text(right_bar_end+0.012, y, p_text, transform=trans, color="#f1d27e",
                    fontsize=5.6, ha="left", va="center")

    # Footer: data provenance + range, no prose.
    footer = (
        f"M15 • {len(candles)} bars • CFD {_fmt(current)} • "
        f"Mean {_fmt(mean_cfd)} • 1SD ±{_fmt(std_cfd)}"
    )
    fig.text(0.025, 0.027, footer, color="#697770", fontsize=6.6, va="bottom")
    fig.text(0.985, 0.027, "CALL = blue  •  PUT = gold  •  ΔOI = latest chain change",
             color="#697770", fontsize=6.2, ha="right", va="bottom")

    out = BytesIO()
    fig.savefig(out, format="png", dpi=160, facecolor=DARK, bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_market_story_chart"]
