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


def render_volatility_profile(
    parsed: dict[str, Any],
    *,
    timeframe: str = "h1",
    sd_window: int = 24,
    width: int = 1920,
    dpi: int = 180,
) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.gridspec import GridSpec
    from matplotlib.patches import Rectangle

    anchor = build_cfd_price_anchor(parsed)
    candles = _cfd_ohlcv(parsed, timeframe=timeframe)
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
    # GEX walls are calculated on Futures strikes; render them on the same
    # customer-facing CFD coordinate as the options ladder.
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
    confluence = raw.get("confluence_score")
    if confluence is None:
        confluence = state.get("confluence_score")
    confluence = _n(confluence)

    fig = plt.figure(figsize=(width / dpi, 1080 / dpi), dpi=dpi, facecolor=DARK)
    gs = GridSpec(
        8, 12, figure=fig,
        height_ratios=[0.55, 0.55, 3.6, 0.2, 1.25, 0.95, 0.8, 0.2],
        hspace=0.22, wspace=0.08,
    )

    # The reference-style ladder needs more horizontal room than the old
    # compact profile. Keep candles left and give the ladder ~40% of the chart.
    ax = fig.add_subplot(gs[2:5, :7])
    profile_ax = fig.add_subplot(gs[2:5, 7:], sharey=ax)
    state_ax = fig.add_subplot(gs[5:7, :5])
    desk_ax = fig.add_subplot(gs[5:7, 5:])

    for a in (ax, profile_ax, state_ax, desk_ax):
        a.set_facecolor(PANEL)
        for spine in a.spines.values():
            spine.set_color("#435047")

    # Header.
    fig.text(0.015, 0.975, "GOLD OI — VOLATILITY & VERTICAL PROFILE",
             color=TEXT, fontsize=20, weight="bold", va="top")
    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "").replace("T", " ")[:16]
    fig.text(0.985, 0.975, f"{timeframe.upper()}  |  {observed} ICT",
             color=TEXT, fontsize=11, ha="right", va="top")

    cards = [
        ("XAUUSD CFD", _fmt(current_cfd)),
        ("FUTURES", _fmt(futures)),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—"),
        ("LIVE 1 SD", _fmt(sd_levels["-1SD"])),
        ("IV", _fmt_iv(iv)),
        ("DTE", f"{dte:.2f}" if dte is not None else "—"),
    ]
    for i, (label, value) in enumerate(cards):
        x = 0.015 + i * 0.162
        fig.text(x, 0.914, label, color=MUTED, fontsize=8.5, weight="bold")
        fig.text(x, 0.884, value, color=GREEN if i in (0,2,3,4,5) else TEXT,
                 fontsize=14, weight="bold")

    # Candles.
    xs = list(range(len(candles)))
    for i, row in enumerate(candles):
        up = row["close"] >= row["open"]
        body_color = GREEN if up else RED
        ax.vlines(i, row["low"], row["high"], color=body_color, linewidth=1.0, alpha=0.9)
        bottom = min(row["open"], row["close"])
        height = max(abs(row["close"] - row["open"]), 0.02)
        ax.add_patch(Rectangle((i-0.32, bottom), 0.64, height, facecolor=body_color, edgecolor=body_color, alpha=0.92))

    ax.grid(True, color=GRID, alpha=0.65, linewidth=0.65)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.set_xlim(-1, len(candles))
    all_prices = [p for row in candles for p in (row["low"], row["high"])]
    profile_prices = [row["strike"] for row in profile]
    combined_prices = all_prices + profile_prices
    pad = (max(combined_prices) - min(combined_prices)) * 0.07 if combined_prices else 10
    ax.set_ylim(min(combined_prices) - pad, max(combined_prices) + pad)
    ax.set_ylabel("CFD", color=MUTED)

    for label, level in sd_levels.items():
        if level is None:
            continue
        number = int(label.replace("SD", "").replace("+", "").replace("-", ""))
        color = PURPLE if number in {2, 3} else BLUE
        ax.axhline(level, color=color, linestyle="--", linewidth=0.8, alpha=0.65)
        xloc = len(candles) * 0.82
        ax.text(xloc, level, label, color=color, fontsize=8, va="bottom", ha="left")

    wall_specs = [
        ("Call Wall", walls["call"], BLUE),
        ("Put Wall", walls["put"], GOLD),
        ("Gamma Wall", walls["gamma"], GOLD),
    ]
    for label, level, color in wall_specs:
        if level is None:
            continue
        ax.axhline(level, color=color, linewidth=1.5, alpha=0.9)
        ax.text(len(candles)*0.80, level, f"{label}\n({_fmt(level)})",
                color=color, fontsize=8.2, weight="bold", va="bottom")

    if current_cfd is not None:
        ax.axhline(current_cfd, color=GREEN, linewidth=1.0, alpha=0.8)

    ax.set_xticks([0, len(candles)//3, 2*len(candles)//3, len(candles)-1])
    labels = []
    for idx in ax.get_xticks():
        idx = int(idx)
        stamp = str(candles[idx].get("datetime") or "")[:16]
        labels.append(stamp.replace("T", "\n"))
    ax.set_xticklabels(labels, color=MUTED, fontsize=7)

    # Reference-style options ladder.
    # Show a bounded neighborhood around the current CFD to keep the image
    # readable while preserving the actual OI source rows.
    ladder = profile
    if current_cfd is not None and profile:
        ladder = sorted(profile, key=lambda row: abs(row["strike"] - current_cfd))[:31]
        ladder = sorted(ladder, key=lambda row: row["strike"])

    profile_ax.set_xlim(0, 1)
    profile_ax.set_ylim(ax.get_ylim())
    profile_ax.set_facecolor(PANEL)
    profile_ax.grid(True, axis="y", color=GRID, alpha=0.45, linewidth=0.55)
    profile_ax.tick_params(axis="x", bottom=False, labelbottom=False)
    profile_ax.tick_params(axis="y", colors=MUTED, labelsize=8)
    profile_ax.yaxis.tick_right()
    profile_ax.yaxis.set_label_position("right")
    profile_ax.set_ylabel("CFD", color=MUTED, fontsize=8, labelpad=8)
    for spine in profile_ax.spines.values():
        spine.set_color("#435047")
    profile_ax.spines["left"].set_visible(False)

    # Zero/guide anchor keeps the ladder aligned with the candle panel.
    x0 = 0.38
    x1 = 0.98
    if ladder:
        max_oi = max(
            max((row["call"] for row in ladder), default=0.0),
            max((row["put"] for row in ladder), default=0.0),
        ) or 1.0

        strikes = [row["strike"] for row in ladder]
        if len(strikes) > 1:
            gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b > a]
            row_gap = min(gaps) if gaps else 1.0
        else:
            row_gap = 1.0
        half = max(row_gap * 0.30, 0.35)

        def oi_width(value: float) -> float:
            return (value / max_oi) * (x1 - x0)

        def fmt_oi(value: float | None) -> str:
            if value is None:
                return "0"
            return f"{int(round(value)):,}"

        def fmt_change(value: float | None) -> str:
            if value is None:
                return ""
            return f"{value:+.0f}"

        for row in ladder:
            y = row["strike"]
            call_w = oi_width(row["call"])
            put_w = oi_width(row["put"])

            # Blue Call / gold Put. Put is thinner so both remain visible at
            # the same strike without turning the ladder into a normal bar chart.
            profile_ax.barh(
                y, call_w, left=x1 - call_w, height=half * 0.62,
                color=BLUE, alpha=0.92, edgecolor="none", zorder=2,
            )
            profile_ax.barh(
                y, put_w, left=x1 - put_w, height=half * 0.28,
                color=GOLD, alpha=0.96, edgecolor="none", zorder=3,
            )

            call_change = fmt_change(row.get("call_change"))
            put_change = fmt_change(row.get("put_change"))
            call_label = f"C {fmt_oi(row['call'])}" + (f" {call_change}" if call_change else "")
            put_label = f"P {fmt_oi(row['put'])}" + (f" {put_change}" if put_change else "")
            profile_ax.text(
                x0 - 0.02, y, f"{call_label}   {put_label}",
                color=TEXT, fontsize=7.6, va="center", ha="right",
                fontweight="bold", zorder=5,
            )

    if current_cfd is not None:
        profile_ax.axhline(current_cfd, color=GREEN, linewidth=1.2, alpha=0.95, zorder=4)

    # Re-use the same structural nodes / SDs on the right ladder so the
    # customer can visually see where the OI clusters sit relative to price.
    for level, color, lw, alpha in (
        (sd_levels.get("+1SD"), BLUE, 0.8, 0.45),
        (sd_levels.get("-1SD"), BLUE, 0.8, 0.45),
        (sd_levels.get("-2SD"), PURPLE, 0.9, 0.55),
        (sd_levels.get("-3SD"), "#ff4f91", 0.9, 0.55),
    ):
        if level is not None:
            profile_ax.axhline(level, color=color, linestyle="--", linewidth=lw, alpha=alpha, zorder=1)

    profile_ax.set_title("OPTIONS LADDER — CFD", color=TEXT, loc="left", fontsize=10, weight="bold", pad=8)

    # State panel.
    state_ax.axis("off")
    state_ax.text(0.02, 0.85, "MARKET STATE", color=TEXT, fontsize=12, weight="bold")
    score = confluence if confluence is not None else 50.0
    score = max(0, min(100, score))
    state_ax.text(0.80, 0.85, f"{score:.0f} / 100", color=GREEN, fontsize=18, weight="bold", ha="right")
    state_ax.text(0.02, 0.62, "IV vs Vol Settle", color=MUTED, fontsize=9)
    iv_settle = _n((quant.get("volatility") or {}).get("realized_vol_proxy"))
    if iv is not None and iv_settle is not None:
        state_ax.text(0.62, 0.62, f"{iv:.2f}% vs {iv_settle*100:.2f}%", color=TEXT, fontsize=9, ha="right")
    else:
        state_ax.text(0.62, 0.62, "—", color=TEXT, fontsize=9, ha="right")
    state_ax.text(0.02, 0.42, "Gamma / OI concentration", color=MUTED, fontsize=9)
    state_ax.text(0.62, 0.42, f"Call {_fmt(walls['call'])} | Put {_fmt(walls['put'])}",
                  color=TEXT, fontsize=9, ha="right")
    state_ax.text(0.02, 0.22, "Price vs Mean", color=MUTED, fontsize=9)
    delta_mean = current_cfd - mean_cfd if current_cfd is not None and mean_cfd is not None else None
    state_ax.text(0.62, 0.22, f"{delta_mean:+.2f} ({_fmt(mean_cfd)})" if delta_mean is not None else "—",
                  color=GREEN if (delta_mean or 0) >= 0 else RED, fontsize=9, ha="right")

    # Desk read.
    desk_ax.axis("off")
    desk_ax.text(0.02, 0.86, "DESK READ", color=GOLD, fontsize=13, weight="bold")
    location = "กลางกรอบ"
    if current_cfd is not None and sd_levels["-1SD"] is not None and current_cfd < sd_levels["-1SD"]:
        location = "ต่ำกว่า -1SD"
    elif current_cfd is not None and sd_levels["+1SD"] is not None and current_cfd > sd_levels["+1SD"]:
        location = "เหนือ +1SD"

    wall_text = ""
    if current_cfd is not None and walls["call"] is not None and current_cfd >= walls["call"]:
        wall_text = "และกำลังยอมรับเหนือ Call/Gamma zone"
    elif current_cfd is not None and walls["put"] is not None and current_cfd <= walls["put"]:
        wall_text = "และกำลังยอมรับใต้ Put zone"
    elif walls["call"] is not None:
        wall_text = f"แต่ยังติดโซน Call/Gamma ด้านบน {_fmt(walls['call'])}"

    desk = (
        f"ราคาอยู่ {location} {wall_text}. "
        f"Basis ถูกล็อกที่ {basis:+.2f} เฉพาะ snapshot นี้ เพื่อให้ OI strike ทุกเส้น "
        f"แปลงมาเป็น CFD บนแกนเดียวกัน. Mean/SD คำนวณจาก CFD H1 โดยตรง "
        f"จึงไม่ถูกเลื่อนซ้ำด้วย Basis."
    )
    desk_ax.text(0.02, 0.60, desk, color=TEXT, fontsize=10, va="top", wrap=True, linespacing=1.45)

    footer = (
        f"CFD anchor: FUT {futures_to_cfd(futures, anchor):,.2f}  |  "
        f"Basis {basis:+.2f}  |  Mean {_fmt(mean_cfd)}  |  "
        f"1SD {_fmt(std_cfd)}  |  Net GEX {gex/1_000_000:+.2f}M" if gex is not None
        else f"CFD anchor: Basis {basis:+.2f}  |  Mean {_fmt(mean_cfd)}  |  1SD {_fmt(std_cfd)}"
    )
    fig.text(0.015, 0.022, footer, color=MUTED, fontsize=7.8)

    out = BytesIO()
    fig.savefig(out, format="png", dpi=dpi, facecolor=DARK, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_volatility_profile"]
