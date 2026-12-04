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


def _walls(parsed: dict[str, Any]) -> dict[str, float | None]:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or raw.get("gex") or {}
    return {
        "call": _n(gamma.get("call_wall")),
        "put": _n(gamma.get("put_wall")),
        "gamma": _n(gamma.get("gamma_wall") or gamma.get("gamma_flip")),
    }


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


def render_volatility_profile(
    parsed: dict[str, Any],
    *,
    timeframe: str = "h1",
    sd_window: int = 24,
    width: int = 1920,
    height: int = 980,
    dpi: int = 180,
) -> bytes:
    """Render a clean TradingView-style market chart.

    Customer-facing image contains charting information only:
    candles, current price, SD bands, source-derived walls and the OI ladder.
    Narrative/decision text stays in Telegram, not inside the chart.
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

    walls_raw = _walls(parsed)
    walls = {
        key: futures_to_cfd(value, anchor) if value is not None else None
        for key, value in walls_raw.items()
    }

    profile = _profile(parsed, anchor)
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    volatility = state.get("volatility") or {}

    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n(anchor.get("anchor_basis"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))

    ladder = profile
    if current_cfd is not None and profile:
        ladder = sorted(profile, key=lambda row: abs(row["strike"] - current_cfd))[:23]
        ladder = sorted(ladder, key=lambda row: row["strike"])

    fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor=DARK)
    gs = GridSpec(
        18, 24, figure=fig,
        height_ratios=[0.46, 0.58, 0.10, 0.35, 0.20, 5.9, 0.16, 0.2, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1],
        hspace=0.0,
        wspace=0.04,
    )

    # TradingView-like top bar.
    top = fig.add_subplot(gs[0:5, :])
    top.axis("off")
    top.set_facecolor(DARK)

    fig.text(0.014, 0.976, "●", color=GREEN, fontsize=15, va="top")
    fig.text(0.028, 0.976, "XAUUSD", color=TEXT, fontsize=13, weight="bold", va="top")
    fig.text(0.082, 0.976, "OI • VOLATILITY", color=MUTED, fontsize=9, va="top")

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "")
    observed = observed.replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    observed_label = observed[:16] if observed else "—"
    fig.text(0.985, 0.976, f"{timeframe.upper()}  |  {observed_label} ICT",
             color=MUTED, fontsize=8.7, ha="right", va="top")

    ticker = [
        ("SPOT", _fmt(current_cfd), GREEN),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("1SD", f"±{std_cfd:.2f}" if std_cfd is not None else "—", BLUE),
        ("IV", _fmt_iv(iv), GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    ]
    x = 0.014
    for label, value, color in ticker:
        fig.text(x, 0.939, label, color=MUTED, fontsize=6.8, weight="bold")
        fig.text(x, 0.912, value, color=color, fontsize=11.2, weight="bold")
        x += 0.145

    chips = [("M5", False), ("M15", False), ("H1", timeframe.lower() == "h1"), ("H4", False)]
    cx = 0.80
    for label, active in chips:
        fig.text(
            cx, 0.932, label,
            color=DARK if active else MUTED,
            fontsize=7.0, weight="bold",
            ha="center", va="center",
            bbox=dict(
                boxstyle="round,pad=0.30",
                facecolor=GREEN if active else PANEL,
                edgecolor=GREEN if active else "#314239",
                linewidth=0.7,
            ),
        )
        cx += 0.035

    # Main chart and OI ladder.
    ax = fig.add_subplot(gs[5:17, :17])
    profile_ax = fig.add_subplot(gs[5:17, 17:], sharey=ax)
    for panel_ax in (ax, profile_ax):
        panel_ax.set_facecolor(PANEL)
        for spine in panel_ax.spines.values():
            spine.set_color("#263a31")
            spine.set_linewidth(0.8)

    for i, row in enumerate(candles):
        up = row["close"] >= row["open"]
        c = GREEN if up else RED
        ax.vlines(i, row["low"], row["high"], color=c, linewidth=0.9, alpha=0.9)
        bottom = min(row["open"], row["close"])
        body = max(abs(row["close"] - row["open"]), 0.02)
        ax.add_patch(Rectangle((i - 0.30, bottom), 0.60, body,
                               facecolor=c, edgecolor=c, linewidth=0.4, alpha=0.92))

    all_prices = [p for row in candles for p in (row["low"], row["high"])]
    ladder_prices = [row["strike"] for row in ladder]
    combined = all_prices + ladder_prices
    if not combined:
        raise ValueError("VOL_PROFILE_NO_PRICE_RANGE")
    low = min(combined)
    high = max(combined)
    span = max(high - low, 10.0)
    pad = span * 0.045

    ax.set_xlim(-1, len(candles))
    ax.set_ylim(low - pad, high + pad)
    ax.grid(True, color=GRID, alpha=0.42, linewidth=0.52)
    ax.tick_params(colors=MUTED, labelsize=7)
    ax.set_ylabel("CFD", color=MUTED, fontsize=8)
    ax.spines["right"].set_visible(False)

    sd_style = {
        "-1SD": (BLUE, 0.70, 0.48),
        "+1SD": (BLUE, 0.70, 0.48),
        "-2SD": (PURPLE, 0.78, 0.55),
        "+2SD": (PURPLE, 0.78, 0.55),
        "-3SD": (RED, 0.82, 0.55),
        "+3SD": (PURPLE, 0.82, 0.55),
    }
    for label, level in sd_levels.items():
        if level is None:
            continue
        color, lw, alpha = sd_style[label]
        ax.axhline(level, color=color, linestyle="--", linewidth=lw, alpha=alpha)
        ax.text(
            len(candles) - 11, level, label,
            color=color, fontsize=7.0, va="bottom", ha="left",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor="none", alpha=0.55),
        )

    for label, level, color in (
        ("CALL WALL", walls.get("call"), BLUE),
        ("PUT WALL", walls.get("put"), GOLD),
        ("GAMMA WALL", walls.get("gamma"), GOLD),
    ):
        if level is None:
            continue
        ax.axhline(level, color=color, linewidth=1.25, alpha=0.90)
        ax.text(
            len(candles) * 0.68, level,
            f"{label}  {_fmt(level)}",
            color=color, fontsize=7.2, weight="bold", va="bottom",
            bbox=dict(boxstyle="round,pad=0.16", facecolor=DARK, edgecolor="none", alpha=0.62),
        )

    if current_cfd is not None:
        ax.axhline(current_cfd, color=GREEN, linewidth=1.05, alpha=0.95)
        ax.text(
            len(candles) - 1.5, current_cfd, _fmt(current_cfd),
            color=DARK, fontsize=7.0, weight="bold",
            ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.18", facecolor=GREEN, edgecolor=GREEN),
        )

    xticks = [0, len(candles)//4, len(candles)//2, 3*len(candles)//4, len(candles)-1]
    xlabels = []
    for idx in xticks:
        stamp = str(candles[int(idx)].get("datetime") or "")[:16]
        xlabels.append(stamp.replace("T", "\n"))
    ax.set_xticks(xticks)
    ax.set_xticklabels(xlabels, color=MUTED, fontsize=6.5)

    # OI ladder on the right.
    profile_ax.set_xlim(0, 1)
    profile_ax.set_ylim(ax.get_ylim())
    profile_ax.tick_params(axis="x", bottom=False, labelbottom=False)
    profile_ax.tick_params(axis="y", colors=MUTED, labelsize=7)
    profile_ax.yaxis.tick_right()
    profile_ax.set_ylabel("CFD", color=MUTED, fontsize=7.5, labelpad=5)
    profile_ax.grid(True, axis="y", color=GRID, alpha=0.28, linewidth=0.45)
    profile_ax.spines["left"].set_visible(False)
    profile_ax.set_title("OI", color=MUTED, loc="left", fontsize=8.5, weight="bold", pad=5)

    x_bar_start = 0.36
    x_bar_end = 0.98
    x_text = 0.02
    if ladder:
        max_oi = max(
            max((row["call"] for row in ladder), default=0.0),
            max((row["put"] for row in ladder), default=0.0),
        ) or 1.0
        strikes = [row["strike"] for row in ladder]
        gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b > a]
        gap = min(gaps) if gaps else 1.0
        half = max(gap * 0.30, 0.28)

        for row in ladder:
            y = row["strike"]
            call_w = (row["call"] / max_oi) * (x_bar_end - x_bar_start)
            put_w = (row["put"] / max_oi) * (x_bar_end - x_bar_start)

            profile_ax.barh(y, call_w, left=x_bar_end - call_w,
                            height=half * 0.58, color=BLUE, alpha=0.90, edgecolor="none")
            profile_ax.barh(y, put_w, left=x_bar_end - put_w,
                            height=half * 0.24, color=GOLD, alpha=0.92, edgecolor="none")

            label = f"C {int(round(row['call']))}   P {int(round(row['put']))}"
            profile_ax.text(x_text, y, label, color=TEXT, fontsize=6.5,
                            va="center", ha="left", weight="bold")

    for level, color in (
        (sd_levels.get("+1SD"), BLUE),
        (sd_levels.get("+2SD"), PURPLE),
        (sd_levels.get("-1SD"), BLUE),
        (sd_levels.get("-2SD"), PURPLE),
        (sd_levels.get("-3SD"), RED),
    ):
        if level is not None:
            profile_ax.axhline(level, color=color, linestyle="--", linewidth=0.65, alpha=0.42)

    if current_cfd is not None:
        profile_ax.axhline(current_cfd, color=GREEN, linewidth=1.0, alpha=0.95)

    footer = (
        f"CFD  {futures_to_cfd(futures, anchor):,.2f}  |  "
        f"Basis {basis:+.2f}  |  Mean {_fmt(mean_cfd)}  |  1SD {_fmt(std_cfd)}"
        if basis is not None
        else f"CFD  {_fmt(current_cfd)}  |  Mean {_fmt(mean_cfd)}  |  1SD {_fmt(std_cfd)}"
    )
    fig.text(0.014, 0.018, footer, color=MUTED, fontsize=6.7)

    out = BytesIO()
    fig.savefig(out, format="png", dpi=dpi, facecolor=DARK, bbox_inches="tight", pad_inches=0.04)
    plt.close(fig)
    return out.getvalue()




__all__ = ["render_volatility_profile"]
