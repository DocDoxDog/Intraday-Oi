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


def _desk_summary(parsed: dict[str, Any], state: dict[str, Any], current: float | None,
                  mean_cfd: float | None, sd_levels: dict[str, float | None],
                  walls: dict[str, float | None], basis: float | None,
                  iv: float | None, dte: float | None) -> dict[str, str]:
    decision = state.get("decision") or {}
    structural = str(decision.get("structural_bias") or "").upper()
    tactical = str(decision.get("tactical_direction") or "").upper()
    regime = str((state.get("regime") or {}).get("regime") or "").upper()

    bias = "BULLISH" if structural == "BULLISH" else "BEARISH" if structural == "BEARISH" else "NEUTRAL"
    bias_score = 50
    if bias == "BULLISH":
        bias_score = 78
    elif bias == "BEARISH":
        bias_score = 22
    confluence = _n(parsed.get("raw_series", {}).get("confluence_score"))
    if confluence is None:
        confluence = _n(state.get("confluence_score"))
    if confluence is not None:
        bias_score = max(0, min(100, confluence))

    location = "IN RANGE"
    if current is not None:
        if sd_levels.get("+2SD") is not None and current >= sd_levels["+2SD"]:
            location = "ABOVE +2SD"
        elif sd_levels.get("+1SD") is not None and current >= sd_levels["+1SD"]:
            location = "ABOVE +1SD"
        elif sd_levels.get("-2SD") is not None and current <= sd_levels["-2SD"]:
            location = "BELOW -2SD"
        elif sd_levels.get("-1SD") is not None and current <= sd_levels["-1SD"]:
            location = "BELOW -1SD"
        elif walls.get("call") is not None and current >= walls["call"]:
            location = "ABOVE CALL WALL"
        elif walls.get("put") is not None and current <= walls["put"]:
            location = "BELOW PUT WALL"

    if bias == "BULLISH":
        signal = "LONG BIAS"
    elif bias == "BEARISH":
        signal = "SHORT BIAS"
    else:
        signal = "WAIT FOR LEVEL"

    if iv is not None:
        iv_text = f"IV {iv:.2f}%"
    else:
        iv_text = "IV —"

    if basis is not None:
        basis_text = f"Basis {basis:+.2f}"
    else:
        basis_text = "Basis —"

    if dte is not None:
        dte_text = f"DTE {dte:.2f}"
    else:
        dte_text = "DTE —"

    route = ""
    if current is not None and walls.get("call") is not None and current < walls["call"]:
        route = f"Upper liquidity {walls['call']:,.2f}"
    elif current is not None and walls.get("put") is not None and current > walls["put"]:
        route = f"Lower liquidity {walls['put']:,.2f}"

    text = (
        f"{location}. {basis_text}; {iv_text}; {dte_text}. "
        f"Structural bias: {bias.lower()}. "
        f"Price is {'above' if mean_cfd is not None and current is not None and current >= mean_cfd else 'below'} "
        f"the H1 mean ({mean_cfd:,.2f})" if mean_cfd is not None and current is not None
        else f"{location}. {basis_text}; {iv_text}; {dte_text}. "
             f"Structural bias: {bias.lower()}."
    )
    if route:
        text += f" {route}."
    if tactical:
        text += f" Tactical: {tactical.replace('_', ' ').lower()}."
    if regime:
        text += f" Regime: {regime.replace('_', ' ').lower()}."

    return {
        "bias": bias,
        "signal": signal,
        "location": location,
        "text": text,
        "score": f"{bias_score:.0f}",
    }


def render_volatility_profile(
    parsed: dict[str, Any],
    *,
    timeframe: str = "h1",
    sd_window: int = 24,
    width: int = 1920,
    height: int = 1320,
    dpi: int = 180,
) -> bytes:
    """Render the reference-style Gold OI dashboard.

    The quantitative inputs are unchanged. This function only reorganizes the
    presentation into:
      top ticker/control bars -> metric cards -> chart + options ladder
      -> actionable desk panel.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.gridspec import GridSpec
    from matplotlib.patches import FancyBboxPatch, Rectangle

    _font_setup()

    anchor = build_cfd_price_anchor(parsed)
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=84)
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
    gamma = state.get("gamma") or {}
    quant = state.get("quant_metrics") or raw.get("quant_metrics") or {}

    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n(anchor.get("anchor_basis"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))
    gex = _n(gamma.get("net_gex"))

    confluence = _n(raw.get("confluence_score"))
    if confluence is None:
        confluence = _n(state.get("confluence_score"))

    # 19-row neighborhood gives the reference-style clean ladder.
    ladder = profile
    if current_cfd is not None and profile:
        ladder = sorted(profile, key=lambda row: abs(row["strike"] - current_cfd))[:19]
        ladder = sorted(ladder, key=lambda row: row["strike"])

    desk = _desk_summary(
        parsed, state, current_cfd, mean_cfd, sd_levels, walls,
        basis, iv, dte,
    )

    fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor=DARK)
    gs = GridSpec(
        15, 24, figure=fig,
        height_ratios=[0.42, 0.52, 0.12, 0.62, 0.72, 0.17, 4.8, 0.12, 0.26, 0.18, 1.42, 0.42, 0.15, 0.15, 0.12],
        hspace=0.0, wspace=0.08,
    )

    def panel(ax, edge="#22322b"):
        ax.set_facecolor(PANEL)
        for spine in ax.spines.values():
            spine.set_color(edge)
            spine.set_linewidth(0.8)

    # --- Top app/ticker bar ---
    top_ax = fig.add_subplot(gs[0, :])
    top_ax.axis("off")
    top_ax.set_facecolor(DARK)

    fig.text(0.015, 0.985, "●", color=GREEN, fontsize=16, va="top")
    fig.text(0.028, 0.985, "GOLD INTRADAY VOLATILITY & VERTICAL PROFILE",
             color=TEXT, fontsize=13, weight="bold", va="top")

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "")
    observed = observed.replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    observed_label = observed[:16] if observed else "—"
    fig.text(0.985, 0.985, f"{timeframe.upper()}  |  {observed_label} ICT",
             color=MUTED, fontsize=9, ha="right", va="top")

    ticker_y = 0.947
    ticker_items = [
        ("XAUUSD SPOT", _fmt(current_cfd), GREEN),
        ("FUTURES", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("LIVE 1 SD", f"{std_cfd:+.2f}" if std_cfd is not None else "—", BLUE),
        ("IV", _fmt_iv(iv), GREEN),
    ]
    x_positions = [0.015, 0.215, 0.395, 0.54, 0.68]
    for (label, value, color), x in zip(ticker_items, x_positions):
        fig.text(x, ticker_y, label, color=MUTED, fontsize=7.5, weight="bold")
        fig.text(x, ticker_y - 0.024, value, color=color, fontsize=12, weight="bold")

    # Small mode controls.
    controls = [("M5", False), ("M15", False), ("H1", timeframe.lower() == "h1"), ("H4", False)]
    cx = 0.80
    for label, active in controls:
        fig.text(
            cx, ticker_y - 0.003, label,
            color=DARK if active else MUTED,
            fontsize=7.5, weight="bold",
            ha="center", va="center",
            bbox=dict(
                boxstyle="round,pad=0.32",
                facecolor=GREEN if active else PANEL,
                edgecolor=GREEN if active else "#405047",
                linewidth=0.7,
            ),
        )
        cx += 0.036

    # --- Metric cards ---
    cards_ax = fig.add_subplot(gs[3:5, :])
    cards_ax.axis("off")
    card_values = [
        ("ราคาปัจจุบัน", f"{_fmt(current_cfd)}", GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
        ("1 SD MOVE", f"±{_fmt(std_cfd)}" if std_cfd is not None else "—", BLUE),
        ("ช่วง ±1SD", f"{_fmt(sd_levels['-1SD'])} → {_fmt(sd_levels['+1SD'])}", TEXT),
        ("ATM IV", _fmt_iv(iv), GREEN),
    ]
    left = 0.015
    card_w = 0.184
    for label, value, color in card_values:
        box = FancyBboxPatch(
            (left, 0.08), card_w, 0.80,
            boxstyle="round,pad=0.012,rounding_size=0.008",
            transform=cards_ax.transAxes,
            facecolor="#0c1712", edgecolor="#22352d", linewidth=0.8,
        )
        cards_ax.add_patch(box)
        cards_ax.text(left + 0.018, 0.69, label, transform=cards_ax.transAxes,
                      color=MUTED, fontsize=7.5, weight="bold")
        cards_ax.text(left + 0.018, 0.38, value, transform=cards_ax.transAxes,
                      color=color, fontsize=11, weight="bold")
        left += 0.198

    # --- Chart panels ---
    ax = fig.add_subplot(gs[6:11, :16])
    profile_ax = fig.add_subplot(gs[6:11, 16:], sharey=ax)
    panel(ax)
    panel(profile_ax)

    xs = list(range(len(candles)))
    for i, row in enumerate(candles):
        up = row["close"] >= row["open"]
        body_color = GREEN if up else RED
        ax.vlines(i, row["low"], row["high"], color=body_color, linewidth=0.9, alpha=0.85)
        bottom = min(row["open"], row["close"])
        body_h = max(abs(row["close"] - row["open"]), 0.02)
        ax.add_patch(Rectangle(
            (i - 0.30, bottom), 0.60, body_h,
            facecolor=body_color, edgecolor=body_color, alpha=0.88,
        ))

    all_prices = [p for row in candles for p in (row["low"], row["high"])]
    profile_prices = [row["strike"] for row in ladder]
    combined = all_prices + profile_prices
    low_bound = min(combined) if combined else (current_cfd or 0) - 10
    hi_bound = max(combined) if combined else (current_cfd or 0) + 10
    span = max(hi_bound - low_bound, 10)
    pad = span * 0.05
    ax.set_xlim(-1, len(candles))
    ax.set_ylim(low_bound - pad, hi_bound + pad)
    ax.grid(True, color=GRID, alpha=0.56, linewidth=0.55)
    ax.tick_params(colors=MUTED, labelsize=7)
    ax.set_ylabel("CFD", color=MUTED, fontsize=8)
    ax.spines["right"].set_visible(False)

    for label, level in sd_levels.items():
        if level is None:
            continue
        number = int(label.replace("SD", "").replace("+", "").replace("-", ""))
        color = PURPLE if number in {2, 3} else BLUE
        alpha = 0.42 if number in {1, 2} else 0.55
        ax.axhline(level, color=color, linestyle="--", linewidth=0.75, alpha=alpha)
        ax.text(len(candles) - 12, level, label, color=color, fontsize=7.2, va="bottom")

    wall_specs = [
        ("CALL WALL", walls["call"], BLUE),
        ("PUT WALL", walls["put"], GOLD),
        ("GAMMA WALL", walls["gamma"], GOLD),
    ]
    for label, level, color in wall_specs:
        if level is None:
            continue
        ax.axhline(level, color=color, linewidth=1.35, alpha=0.85)
        ax.text(
            len(candles) * 0.70, level,
            f"{label}  {_fmt(level)}",
            color=color, fontsize=7.7, weight="bold", va="bottom",
            bbox=dict(boxstyle="round,pad=0.18", facecolor=DARK, edgecolor="none", alpha=0.72),
        )

    if current_cfd is not None:
        ax.axhline(current_cfd, color=GREEN, linewidth=1.1, alpha=0.92)
        ax.text(
            len(candles) - 2, current_cfd, f"LIVE  {_fmt(current_cfd)}",
            color=DARK, fontsize=7.2, weight="bold",
            ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.2", facecolor=GREEN, edgecolor=GREEN),
        )

    xticks = [0, len(candles)//4, len(candles)//2, 3*len(candles)//4, len(candles)-1]
    xlabels = []
    for idx in xticks:
        stamp = str(candles[int(idx)].get("datetime") or "")[:16]
        xlabels.append(stamp.replace("T", "\n"))
    ax.set_xticks(xticks)
    ax.set_xticklabels(xlabels, color=MUTED, fontsize=6.8)

    # --- Options ladder ---
    profile_ax.set_xlim(0, 1)
    profile_ax.set_ylim(ax.get_ylim())
    profile_ax.tick_params(axis="x", bottom=False, labelbottom=False)
    profile_ax.tick_params(axis="y", colors=MUTED, labelsize=7.2)
    profile_ax.yaxis.tick_right()
    profile_ax.yaxis.set_label_position("right")
    profile_ax.set_ylabel("CFD", color=MUTED, fontsize=8, labelpad=7)
    profile_ax.grid(True, axis="y", color=GRID, alpha=0.38, linewidth=0.48)
    profile_ax.spines["left"].set_visible(False)
    profile_ax.spines["top"].set_color("#22352d")

    profile_ax.set_title(
        "OPTIONS LADDER — OI",
        color=TEXT, loc="left", fontsize=9.2, weight="bold", pad=6,
    )

    x_bar_end = 0.94
    x_label = 0.10
    x_bar_start = 0.30

    if ladder:
        max_oi = max(
            max((row["call"] for row in ladder), default=0.0),
            max((row["put"] for row in ladder), default=0.0),
        ) or 1.0

        strikes = [row["strike"] for row in ladder]
        gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b > a]
        row_gap = min(gaps) if gaps else 1.0
        half = max(row_gap * 0.32, 0.30)

        for row in ladder:
            y = row["strike"]
            call_w = (row["call"] / max_oi) * (x_bar_end - x_bar_start)
            put_w = (row["put"] / max_oi) * (x_bar_end - x_bar_start)

            profile_ax.barh(
                y, call_w, left=x_bar_end - call_w,
                height=half * 0.56, color=BLUE, alpha=0.94, edgecolor="none", zorder=2,
            )
            profile_ax.barh(
                y, put_w, left=x_bar_end - put_w,
                height=half * 0.24, color=GOLD, alpha=0.95, edgecolor="none", zorder=3,
            )

            call_change = "" if row.get("call_change") is None else f" {row['call_change']:+.0f}"
            put_change = "" if row.get("put_change") is None else f" {row['put_change']:+.0f}"
            label = f"C {int(round(row['call']))}{call_change}   P {int(round(row['put']))}{put_change}"
            profile_ax.text(
                x_label, y, label, color=TEXT, fontsize=6.7,
                va="center", ha="left", weight="bold", zorder=5,
            )

    for level, color, lw, alpha in (
        (sd_levels.get("+2SD"), PURPLE, 0.75, 0.48),
        (sd_levels.get("+1SD"), BLUE, 0.72, 0.42),
        (sd_levels.get("-1SD"), BLUE, 0.72, 0.42),
        (sd_levels.get("-2SD"), PURPLE, 0.75, 0.48),
        (sd_levels.get("-3SD"), RED, 0.75, 0.48),
    ):
        if level is not None:
            profile_ax.axhline(level, color=color, linestyle="--", linewidth=lw, alpha=alpha, zorder=1)

    if current_cfd is not None:
        profile_ax.axhline(current_cfd, color=GREEN, linewidth=1.0, alpha=0.95, zorder=4)

    # --- Actionable panel ---
    action_ax = fig.add_subplot(gs[11:13, :])
    action_ax.axis("off")
    action_ax.set_facecolor(DARK)

    title_box = FancyBboxPatch(
        (0.015, 0.70), 0.31, 0.23,
        boxstyle="round,pad=0.012,rounding_size=0.008",
        transform=action_ax.transAxes,
        facecolor="#0c1712", edgecolor="#26382f", linewidth=0.8,
    )
    action_ax.add_patch(title_box)
    action_ax.text(0.027, 0.82, "ACTIONABLE GOLD SIGNAL & VERTICAL PROFILE",
                   transform=action_ax.transAxes, color=TEXT, fontsize=9.5, weight="bold")
    action_ax.text(0.027, 0.73, desk["signal"],
                   transform=action_ax.transAxes, color=GREEN if desk["bias"] == "BULLISH" else RED if desk["bias"] == "BEARISH" else GOLD,
                   fontsize=9.0, weight="bold")

    # Bias spectrum.
    action_ax.text(0.36, 0.90, "BEARISH (-100)", transform=action_ax.transAxes,
                   color=MUTED, fontsize=6.8, ha="left")
    action_ax.text(0.77, 0.90, "NEUTRAL (0)", transform=action_ax.transAxes,
                   color=MUTED, fontsize=6.8, ha="center")
    action_ax.text(0.985, 0.90, "BULLISH (+100)", transform=action_ax.transAxes,
                   color=MUTED, fontsize=6.8, ha="right")

    # Use a subtle split bar with no hard-coded claim beyond the confluence score.
    left = 0.36
    right = 0.985
    action_ax.plot([left, right], [0.78, 0.78], transform=action_ax.transAxes,
                   color="#a9b2ad", linewidth=4.2, solid_capstyle="round")
    score = float(desk["score"])
    marker_x = left + (right - left) * (score / 100.0)
    action_ax.plot(marker_x, 0.78, marker="o", markersize=7.5,
                   transform=action_ax.transAxes, color=TEXT, markeredgecolor=TEXT)
    action_ax.text(0.82, 0.71, f"CONFLUENCE {desk['score']}",
                   transform=action_ax.transAxes, color=GREEN if score >= 60 else RED if score <= 40 else GOLD,
                   fontsize=8.5, weight="bold", ha="right")

    action_ax.text(
        0.015, 0.34, desk["text"],
        transform=action_ax.transAxes, color=TEXT, fontsize=8.0,
        va="top", wrap=True, linespacing=1.35,
        bbox=dict(boxstyle="round,pad=0.45", facecolor="#0c1712", edgecolor="#1c2b24", linewidth=0.7),
    )

    footer = (
        f"CFD anchor  FUT {futures_to_cfd(futures, anchor):,.2f}  |  "
        f"Basis {basis:+.2f}  |  Mean {_fmt(mean_cfd)}  |  1SD {_fmt(std_cfd)}  |  "
        f"Net GEX {gex/1_000_000:+.2f}M"
        if gex is not None and basis is not None
        else f"CFD anchor  Basis {_fmt(basis)}  |  Mean {_fmt(mean_cfd)}  |  1SD {_fmt(std_cfd)}"
    )
    fig.text(0.015, 0.015, footer, color=MUTED, fontsize=6.8)

    out = BytesIO()
    fig.savefig(out, format="png", dpi=dpi, facecolor=DARK, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_volatility_profile"]
