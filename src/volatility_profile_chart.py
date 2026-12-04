"""High-resolution customer image: Gold Volatility & Vertical OI Profile.

The chart is deterministic and source-bound:
- candlesticks use CFD/OHLC data;
- OI strikes are converted from Futures with one snapshot-locked basis;
- SD bands are calculated in CFD space, never shifted by basis;
- Call/Put profile comes directly from parsed OI rows;
- Gamma walls come from the canonical market state when available.

No LLM values are used.
"""
from __future__ import annotations

from io import BytesIO
from statistics import mean, pstdev
from typing import Any

from src.cfd_anchor import build_cfd_price_anchor, futures_to_cfd

DARK = "#07100c"
PANEL = "#0b1511"
GRID = "#1d2a24"
TEXT = "#f1f5f2"
MUTED = "#9aa79f"
GREEN = "#65e35c"
RED = "#ff5d5d"
BLUE = "#4c9cff"
GOLD = "#f4bd3b"
PURPLE = "#b56cff"
WHITE = "#ffffff"


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cfd_ohlcv(parsed: dict[str, Any], timeframe: str = "h1", limit: int = 72) -> list[dict[str, Any]]:
    technical = parsed.get("technical_context") or {}
    rows = list(((technical.get("ohlcv") or {}).get(timeframe)) or [])
    out = []
    for row in rows[-limit:]:
        close = _n(row.get("close"))
        op = _n(row.get("open"))
        high = _n(row.get("high"))
        low = _n(row.get("low"))
        if None in (close, op, high, low):
            continue
        out.append({
            "datetime": row.get("datetime"),
            "open": op, "high": high, "low": low, "close": close,
        })
    return out


def _rolling_sd(rows: list[dict[str, Any]], window: int = 24) -> dict[str, float | None]:
    closes = [r["close"] for r in rows if _n(r.get("close")) is not None]
    if not closes:
        return {"mean": None, "std": None}
    sample = closes[-min(window, len(closes)):]
    if len(sample) < 2:
        return {"mean": sample[-1], "std": None}
    return {"mean": mean(sample), "std": pstdev(sample)}


def _walls(parsed: dict[str, Any], anchor: dict[str, Any]) -> dict[str, float | None]:
    """Return structural walls in one canonical CFD coordinate.

    market_state.gamma is already normalized to CFD by market_state._gamma_state.
    raw_series.gex remains in Futures space. Never convert market_state.gamma a
    second time; this is the chart's coordinate-contract boundary.
    """
    raw = parsed.get("raw_series") or {}
    state_gamma = (raw.get("market_state") or {}).get("gamma") or {}
    gex = raw.get("gex") or {}

    def _state_or_raw(name: str) -> float | None:
        state_value = _n(state_gamma.get(name))
        if state_value is not None:
            return state_value
        return futures_to_cfd(gex.get(name), anchor)

    return {
        "call": _state_or_raw("call_wall"),
        "put": _state_or_raw("put_wall"),
        "gamma": _state_or_raw("gamma_wall") or _state_or_raw("gamma_flip"),
    }


def _gamma_concentrations(parsed: dict[str, Any]) -> list[tuple[float, float | None, str]]:
    """Return up to three source-derived GEX concentration levels in CFD space."""
    gamma = ((parsed.get("raw_series") or {}).get("market_state") or {}).get("gamma") or {}
    out: list[tuple[float, float | None, str]] = []
    for key, label in (("positive_concentrations", "GEX+"), ("negative_concentrations", "GEX-")):
        for item in gamma.get(key) or []:
            if not isinstance(item, dict):
                continue
            level = _n(item.get("strike_cfd"))
            gex = _n(item.get("aggregate_gex"))
            if level is not None:
                out.append((level, gex, label))
    # Keep the strongest distinct levels, then let the renderer filter by view.
    out.sort(key=lambda item: abs(item[1] or 0.0), reverse=True)
    unique: list[tuple[float, float | None, str]] = []
    seen: set[float] = set()
    for item in out:
        if item[0] in seen:
            continue
        seen.add(item[0])
        unique.append(item)
        if len(unique) >= 6:
            break
    return unique

def _profile(parsed: dict[str, Any], anchor: dict[str, Any]) -> list[dict[str, float | None]]:
    """Build the right-side options ladder in the customer CFD coordinate.

    Each row keeps the raw OI plus optional OI-change values so the renderer can
    reproduce the reference-style ladder: C <OI> <change> P <OI>.
    """
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or []
    out = []
    for row in rows:
        strike = futures_to_cfd(row.get("strike"), anchor)
        call = _n(row.get("oiCall"))
        put = _n(row.get("oiPut"))
        call_change = _n(row.get("oiCallChange"))
        put_change = _n(row.get("oiPutChange"))
        if strike is None:
            continue
        out.append({
            "strike": strike,
            "call": call or 0.0,
            "put": put or 0.0,
            "call_change": call_change,
            "put_change": put_change,
        })
    out.sort(key=lambda x: x["strike"])
    return out


def _fmt(value: float | None) -> str:
    return f"{value:,.2f}" if value is not None else "—"


def _fmt_iv(value: float | None) -> str:
    return f"{value:.2f}%" if value is not None else "—"


def _font_setup():
    """Prefer Thai-capable fonts when the runner has them; fall back safely."""
    import os
    import matplotlib

    candidates = (
        "/usr/share/fonts/truetype/noto/NotoSansThaiUI-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansThaiUI-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansThaiUI-Regular.ttf",
    )
    for path in candidates:
        if os.path.exists(path):
            from matplotlib.font_manager import FontProperties
            family = FontProperties(fname=path).get_name()
            matplotlib.rcParams["font.family"] = family
            matplotlib.rcParams["font.sans-serif"] = [family, "DejaVu Sans"]
            return family
    matplotlib.rcParams["font.family"] = "DejaVu Sans"
    return "DejaVu Sans"


def _profile_geometry() -> dict[str, float]:
    """Stable symmetric geometry for the right-side options profile."""
    return {
        "call_text_x": 0.02,
        "call_change_x": 0.13,
        "call_bar_left": 0.22,
        "call_bar_right": 0.465,
        "strike_x": 0.50,
        "put_bar_left": 0.535,
        "put_bar_right": 0.78,
        "put_text_x": 0.80,
        "put_change_x": 0.90,
        "price_axis_x": 0.975,
    }


def render_volatility_profile(
    parsed: dict[str, Any],
    *,
    timeframe: str = "h1",
    sd_window: int = 24,
    width: int = 2560,
    height: int = 1440,
    dpi: int = 160,
) -> bytes:
    """Render a polished TradingView-style chart with a compact OI profile.

    The image is deliberately presentation-only: no narrative, bias score,
    trade plan or desk commentary. Those belong in Telegram.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.gridspec import GridSpec
    from matplotlib.patches import Rectangle

    _font_setup()

    anchor = build_cfd_price_anchor(parsed)
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=96)
    if not candles:
        raise ValueError("VOL_PROFILE_NO_CFD_OHLC")

    stats = _rolling_sd(candles, window=sd_window)
    mean_cfd = stats["mean"]
    std_cfd = stats["std"]
    current_cfd = _n(parsed.get("cfd_price"))

    sd_levels = {
        "-3SD": mean_cfd - 3 * std_cfd if mean_cfd is not None and std_cfd is not None else None,
        "-2SD": mean_cfd - 2 * std_cfd if mean_cfd is not None and std_cfd is not None else None,
        "-1SD": mean_cfd - std_cfd if mean_cfd is not None and std_cfd is not None else None,
        "+1SD": mean_cfd + std_cfd if mean_cfd is not None and std_cfd is not None else None,
        "+2SD": mean_cfd + 2 * std_cfd if mean_cfd is not None and std_cfd is not None else None,
        "+3SD": mean_cfd + 3 * std_cfd if mean_cfd is not None and std_cfd is not None else None,
    }

    walls = _walls(parsed, anchor)
    gamma_concentrations = _gamma_concentrations(parsed)

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    volatility = state.get("volatility") or {}
    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n(anchor.get("anchor_basis"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))

    profile = _profile(parsed, anchor)
    if current_cfd is not None and profile:
        ladder = sorted(profile, key=lambda row: abs(row["strike"] - current_cfd))[:25]
        ladder = sorted(ladder, key=lambda row: row["strike"])
    else:
        ladder = profile[:25]

    fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor=DARK)
    gs = GridSpec(
        16, 30, figure=fig,
        height_ratios=[0.48, 0.46, 0.16, 0.22, 0.22, 7.6, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.12],
        width_ratios=[1] * 16 + [0.02] + [1] * 13,
        hspace=0.0,
        wspace=0.0,
    )
    fig.subplots_adjust(left=0.035, right=0.985, top=0.985, bottom=0.045)

    # ── Header ──────────────────────────────────────────────────────────────
    header = fig.add_subplot(gs[0:5, :])
    header.axis("off")

    fig.text(0.035, 0.970, "XAUUSD", color=TEXT, fontsize=18, weight="bold", va="top")
    fig.text(0.095, 0.970, "SPOT", color=MUTED, fontsize=8, weight="bold", va="top")
    fig.text(0.126, 0.970, "•", color=GREEN, fontsize=12, va="top")
    fig.text(0.985, 0.970, f"{timeframe.upper()}  •  OI PROFILE",
             color=MUTED, fontsize=8.5, weight="bold", ha="right", va="top")

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "")
    observed = observed.replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    observed_label = observed[:16] if observed else "—"
    fig.text(0.985, 0.950, f"{observed_label} ICT", color="#6f7e76",
             fontsize=7.2, ha="right", va="top")

    # Main ticker row — deliberately compact.
    metrics = [
        ("PRICE", _fmt(current_cfd), GREEN),
        ("FUTURES", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("1SD", f"±{std_cfd:.2f}" if std_cfd is not None else "—", BLUE),
        ("IV", _fmt_iv(iv), GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    ]
    mx = 0.035
    for label, value, color in metrics:
        fig.text(mx, 0.920, label, color="#718078", fontsize=6.4, weight="bold", va="top")
        fig.text(mx, 0.898, value, color=color, fontsize=12.5, weight="bold", va="top")
        mx += 0.125

    # Timeframe pills are visual context, not controls.
    pill_x = 0.775
    for label in ("M5", "M15", "H1", "H4"):
        active = label.lower() == timeframe.lower()
        fig.text(
            pill_x, 0.914, label,
            color=DARK if active else MUTED,
            fontsize=6.7, weight="bold", ha="center", va="center",
            bbox=dict(
                boxstyle="round,pad=0.28",
                facecolor=GREEN if active else PANEL,
                edgecolor=GREEN if active else "#26372f",
                linewidth=0.65,
            ),
        )
        pill_x += 0.033

    # ── Main chart + OI profile ─────────────────────────────────────────────
    ax = fig.add_subplot(gs[5:15, :16])
    profile_ax = fig.add_subplot(gs[5:15, 17:], sharey=ax)

    for panel_ax in (ax, profile_ax):
        panel_ax.set_facecolor(PANEL)
        for spine in panel_ax.spines.values():
            spine.set_color("#23352c")
            spine.set_linewidth(0.75)

    # Candles.
    for i, row in enumerate(candles):
        up = row["close"] >= row["open"]
        c = GREEN if up else RED
        ax.vlines(i, row["low"], row["high"], color=c, linewidth=0.82, alpha=0.88)
        bottom = min(row["open"], row["close"])
        body = max(abs(row["close"] - row["open"]), 0.025)
        ax.add_patch(Rectangle(
            (i - 0.29, bottom), 0.58, body,
            facecolor=c, edgecolor=c, linewidth=0.35, alpha=0.92,
        ))

    all_prices = [p for row in candles for p in (row["low"], row["high"])]
    ladder_prices = [row["strike"] for row in ladder]
    combined = all_prices + ladder_prices
    if not combined:
        raise ValueError("VOL_PROFILE_NO_PRICE_RANGE")
    low, high = min(combined), max(combined)
    span = max(high - low, 10.0)
    pad = span * 0.055

    ax.set_xlim(-1, len(candles))
    ax.set_ylim(low - pad, high + pad)
    ax.set_axisbelow(True)
    ax.grid(True, color=GRID, alpha=0.38, linewidth=0.48)
    ax.tick_params(axis="x", colors=MUTED, labelsize=6.7, length=0)
    ax.tick_params(axis="y", colors=MUTED, labelsize=6.8, length=0)
    ax.set_ylabel("CFD", color="#718078", fontsize=7.5, labelpad=8)
    ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)

    # SD structure.
    sd_style = {
        "-1SD": (BLUE, 0.72, 0.48),
        "+1SD": (BLUE, 0.72, 0.48),
        "-2SD": (PURPLE, 0.72, 0.45),
        "+2SD": (PURPLE, 0.72, 0.45),
        "-3SD": (RED, 0.78, 0.48),
        "+3SD": (PURPLE, 0.78, 0.45),
    }
    for label, level in sd_levels.items():
        if level is None:
            continue
        color, lw, alpha = sd_style[label]
        ax.axhline(level, color=color, linestyle=(0, (4, 4)), linewidth=lw, alpha=alpha)
        ax.text(
            len(candles) - 2, level, label,
            color=color, fontsize=6.3, ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor="none", alpha=0.70),
        )

    # Wall lines are subtle; their labels sit on the right side of the chart.
    wall_specs = (
        ("CALL WALL", walls.get("call"), BLUE),
        ("PUT WALL", walls.get("put"), GOLD),
        ("GAMMA FLIP", walls.get("gamma"), PURPLE),
    )
    for label, level, color in wall_specs:
        if level is None:
            continue
        ax.axhline(level, color=color, linewidth=1.05, alpha=0.82)
        ax.text(
            len(candles) * 0.78, level, f"{label}  {_fmt(level)}",
            color=color, fontsize=6.4, weight="bold", va="bottom", ha="left",
            bbox=dict(boxstyle="round,pad=0.13", facecolor=DARK, edgecolor="none", alpha=0.72),
        )

    if mean_cfd is not None:
        ax.axhline(mean_cfd, color="#75827c", linewidth=0.65, alpha=0.35)

    if current_cfd is not None:
        ax.axhline(current_cfd, color=GREEN, linewidth=0.95, alpha=0.92)
        ax.text(
            len(candles) - 0.8, current_cfd, f"  {_fmt(current_cfd)}  ",
            color=DARK, fontsize=6.6, weight="bold", ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.17", facecolor=GREEN, edgecolor=GREEN),
        )

    xticks = [0, len(candles) // 4, len(candles) // 2, 3 * len(candles) // 4, len(candles) - 1]
    xlabels = []
    for idx in xticks:
        stamp = str(candles[int(idx)].get("datetime") or "")[:16]
        xlabels.append(stamp.replace("T", "\n"))
    ax.set_xticks(xticks)
    ax.set_xticklabels(xlabels, color=MUTED, fontsize=6.2)

    # Price scale on the right, like TradingView.
    ax.tick_params(axis="y", left=False, labelleft=False, right=False, labelright=False)
    ax.spines["left"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # ── OI ladder ───────────────────────────────────────────────────────────
    # Symmetric options-chain layout: Call bars expand left from the strike,
    # Put bars expand right from the strike, while the price scale stays at the
    # far right. This keeps the profile visually balanced and much closer to a
    # professional trading-terminal options ladder.
    profile_ax.set_xlim(0, 1)
    profile_ax.set_ylim(ax.get_ylim())
    profile_ax.set_axisbelow(True)
    profile_ax.grid(True, axis="y", color=GRID, alpha=0.16, linewidth=0.42)
    profile_ax.tick_params(axis="x", bottom=False, labelbottom=False)
    profile_ax.spines["left"].set_visible(True)
    profile_ax.spines["left"].set_color("#203129")
    profile_ax.spines["left"].set_linewidth(0.7)
    profile_ax.spines["top"].set_visible(False)
    profile_ax.spines["bottom"].set_visible(False)
    profile_ax.spines["right"].set_visible(True)
    profile_ax.spines["right"].set_color("#31443a")

    geom = _profile_geometry()
    profile_ax.axvline(geom["strike_x"], color="#33463b", linewidth=0.72, alpha=0.78, zorder=1)
    profile_ax.text(
        geom["strike_x"], 0.985, "STRIKE",
        transform=profile_ax.transAxes, color="#839189", fontsize=6.6,
        weight="bold", va="top", ha="center",
    )
    profile_ax.text(
        geom["call_text_x"], 0.985, "C OI   ΔOI",
        transform=profile_ax.transAxes, color="#89b7ff", fontsize=6.3,
        weight="bold", va="top", ha="left",
    )
    profile_ax.text(
        geom["put_text_x"], 0.985, "P OI   ΔOI",
        transform=profile_ax.transAxes, color="#f0cb72", fontsize=6.3,
        weight="bold", va="top", ha="left",
    )

    if ladder:
        max_oi = max(
            max((row["call"] for row in ladder), default=0.0),
            max((row["put"] for row in ladder), default=0.0),
        ) or 1.0

        strikes = [row["strike"] for row in ladder]
        gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b > a]
        gap = min(gaps) if gaps else 1.0
        row_height = max(gap * 0.52, 0.32)
        bar_height = row_height * 0.34
        bar_span = geom["call_bar_right"] - geom["call_bar_left"]

        for row in ladder:
            y = row["strike"]
            call_w = (row["call"] / max_oi) * bar_span
            put_w = (row["put"] / max_oi) * bar_span

            # Balanced bars: call expands left, put expands right.
            profile_ax.barh(
                y, call_w,
                left=geom["call_bar_right"] - call_w,
                height=bar_height, color=BLUE, alpha=0.95,
                edgecolor="none", zorder=3,
            )
            profile_ax.barh(
                y, put_w,
                left=geom["put_bar_left"],
                height=bar_height, color=GOLD, alpha=0.95,
                edgecolor="none", zorder=3,
            )

            def _change_text(value: float | None) -> str:
                if value is None:
                    return ""
                return f"{value:+.0f}"

            call_change = _change_text(row.get("call_change"))
            put_change = _change_text(row.get("put_change"))
            call_change_color = GREEN if (row.get("call_change") or 0) >= 0 else RED
            put_change_color = GREEN if (row.get("put_change") or 0) >= 0 else RED

            # Text lives outside the bars so the numbers remain readable.
            profile_ax.text(
                geom["call_text_x"], y, f"{int(round(row['call']))}",
                color="#dfe7e2", fontsize=6.4, va="center", ha="left", zorder=5,
            )
            if call_change:
                profile_ax.text(
                    geom["call_change_x"], y, call_change,
                    color=call_change_color, fontsize=6.1, weight="bold",
                    va="center", ha="left", zorder=5,
                )

            profile_ax.text(
                geom["strike_x"], y, f"{row['strike']:,.2f}",
                color="#e9efeb", fontsize=6.7, weight="bold",
                va="center", ha="center", zorder=6,
                bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor="none", alpha=0.82),
            )

            profile_ax.text(
                geom["put_text_x"], y, f"{int(round(row['put']))}",
                color="#f1d27b", fontsize=6.4, va="center", ha="left", zorder=5,
            )
            if put_change:
                profile_ax.text(
                    geom["put_change_x"], y, put_change,
                    color=put_change_color, fontsize=6.1, weight="bold",
                    va="center", ha="left", zorder=5,
                )

        # Keep the actual price scale on the far right, but make it large enough
        # to be read at phone scale. The strike column remains the symmetric axis.
        shown = []
        for idx, strike in enumerate(strikes):
            if idx % 2 == 0 or (
                current_cfd is not None and abs(strike - current_cfd) < gap * 0.65
            ):
                shown.append(strike)
        profile_ax.set_yticks(shown)
        profile_ax.set_yticklabels(
            [f"{strike:,.2f}" for strike in shown],
            color="#aab5ae", fontsize=7.6, weight="bold",
        )
        profile_ax.yaxis.tick_right()
        profile_ax.tick_params(
            axis="y", right=True, labelright=True, left=False, labelleft=False,
            colors="#aab5ae", labelsize=7.6, length=3.0, pad=6,
        )

    if current_cfd is not None:
        profile_ax.axhline(current_cfd, color=GREEN, linewidth=1.12, alpha=0.98, zorder=4)
        profile_ax.text(
            geom["price_axis_x"], current_cfd, f"{_fmt(current_cfd)}",
            color=DARK, fontsize=8.2, weight="bold", ha="right", va="center",
            bbox=dict(boxstyle="round,pad=0.16", facecolor=GREEN, edgecolor=GREEN),
            zorder=7,
        )

    # Structural levels remain aligned across both panes.
    for level, color in (
        (walls.get("call"), BLUE),
        (walls.get("put"), GOLD),
        (walls.get("gamma"), PURPLE),
    ):
        if level is not None:
            profile_ax.axhline(level, color=color, linewidth=1.0, alpha=0.58, zorder=2)

    visible_low, visible_high = ax.get_ylim()
    for level, _, label in gamma_concentrations:
        if visible_low <= level <= visible_high and level not in {
            walls.get("call"), walls.get("put"), walls.get("gamma")
        }:
            profile_ax.axhline(level, color=PURPLE, linewidth=0.58, alpha=0.30, zorder=1)

    # ── Footer ──────────────────────────────────────────────────────────────
    footer_left = f"CFD {_fmt(current_cfd)}  •  Mean {_fmt(mean_cfd)}  •  1SD {_fmt(std_cfd)}"
    footer_right = (
        f"FUT {_fmt(futures)}  •  Basis {basis:+.2f}  •  {timeframe.upper()}  •  {len(candles)} bars"
        if futures is not None and basis is not None
        else f"{timeframe.upper()}  •  {len(candles)} bars"
    )
    fig.text(0.035, 0.019, footer_left, color="#718078", fontsize=6.2, va="bottom")
    fig.text(0.985, 0.019, footer_right, color="#718078", fontsize=6.2, ha="right", va="bottom")

    out = BytesIO()
    fig.savefig(
        out, format="png", dpi=dpi, facecolor=DARK,
        bbox_inches="tight", pad_inches=0.035,
    )
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_volatility_profile"]
