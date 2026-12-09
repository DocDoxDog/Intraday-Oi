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


def _cfd_ohlcv(parsed: dict[str, Any], timeframe: str = "h1", limit: int = 115) -> list[dict[str, Any]]:
    """Return active CFD bars, removing market-closed artifacts before slicing.

    Twelve Data can publish tiny synthetic bars around the CME maintenance
    break/weekend reopen. Those bars are not useful price discovery and can
    visually compress the live journey, so filtering must happen before the
    latest-N slice.
    """
    from datetime import datetime, timedelta, timezone

    ICT = timezone(timedelta(hours=7))
    technical = parsed.get("technical_context") or {}
    rows = list(((technical.get("ohlcv") or {}).get(timeframe)) or [])
    active: list[dict[str, Any]] = []

    def local_time(value: Any) -> datetime | None:
        if not value:
            return None
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(ICT)
        except (TypeError, ValueError):
            return None

    for row in rows:
        close = _n(row.get("close"))
        op = _n(row.get("open"))
        high = _n(row.get("high"))
        low = _n(row.get("low"))
        if None in (close, op, high, low):
            continue

        dt = local_time(row.get("datetime") or row.get("time"))
        if dt is not None:
            weekday = dt.weekday()  # Mon=0 ... Sat=5, Sun=6
            minutes = dt.hour * 60 + dt.minute
            # Daily CME/spot maintenance break: 04:00–05:00 ICT.
            daily_break = 4 * 60 <= minutes < 5 * 60
            # Weekend closure: Saturday 04:00 ICT through Monday 05:00 ICT.
            weekend = (
                (weekday == 5 and minutes >= 4 * 60)
                or weekday == 6
                or (weekday == 0 and minutes < 5 * 60)
            )
            if daily_break or weekend:
                continue

        price_range = high - low
        # H1 feeds sometimes contain 0.01–0.15 point synthetic ticks around
        # reopen/roll transitions even when high != low. Remove them only on
        # H1; legitimate small M15 moves must remain available.
        if timeframe.lower() == "h1" and price_range < 0.25:
            continue
        if high == low and op == close:
            continue

        active.append({
            "datetime": row.get("datetime") or row.get("time"),
            "open": op, "high": high, "low": low, "close": close,
        })

    return active[-limit:]


def _rolling_sd(rows: list[dict[str, Any]], window: int = 24) -> dict[str, float | None]:
    """Price volatility SD for internal diagnostics only.

    Customer-facing OI SD is calculated from the OI-weighted strike
    distribution by _oi_weighted_sd_levels().
    """
    closes = [r["close"] for r in rows if _n(r.get("close")) is not None]
    if not closes:
        return {"mean": None, "std": None}
    sample = closes[-min(window, len(closes)):]
    if len(sample) < 2:
        return {"mean": sample[-1], "std": None}
    return {"mean": mean(sample), "std": pstdev(sample)}


def _oi_weighted_sd_levels(
    rows: list[dict[str, float | None]],
    *,
    strike_key: str = "strike",
) -> dict[str, Any]:
    """Return SD bands from the real combined Call+Put OI distribution.

    Raw OI has contract units, so its ordinary SD is not a price level.
    For a chart, the meaningful projection is the OI-weighted distribution
    across strikes: higher OI strikes carry more weight.
    """
    weighted: list[tuple[float, float]] = []
    for row in rows or []:
        strike = _n(row.get(strike_key))
        if strike is None:
            continue
        call = _n(row.get("call")) or 0.0
        put = _n(row.get("put")) or 0.0
        total = call + put
        if total > 0:
            weighted.append((strike, total))

    if len(weighted) < 3:
        return {
            "status": "UNKNOWN",
            "mean": None,
            "std": None,
            "levels": {},
            "weight_total": sum(w for _, w in weighted),
            "rows_used": len(weighted),
        }

    weight_total = sum(w for _, w in weighted)
    if weight_total <= 0:
        return {
            "status": "UNKNOWN",
            "mean": None,
            "std": None,
            "levels": {},
            "weight_total": 0.0,
            "rows_used": len(weighted),
        }

    mean_strike = sum(strike * weight for strike, weight in weighted) / weight_total
    variance = sum(weight * (strike - mean_strike) ** 2 for strike, weight in weighted) / weight_total
    std_strike = variance ** 0.5
    return {
        "status": "VALID",
        "mean": mean_strike,
        "std": std_strike,
        "levels": {
            "-1SD": mean_strike - std_strike,
            "+1SD": mean_strike + std_strike,
            "-2SD": mean_strike - 2 * std_strike,
            "+2SD": mean_strike + 2 * std_strike,
            "-3SD": mean_strike - 3 * std_strike,
            "+3SD": mean_strike + 3 * std_strike,
        },
        "weight_total": weight_total,
        "rows_used": len(weighted),
    }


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
    """Select a clean, widely available font with Thai fallback support."""
    import matplotlib
    from matplotlib import font_manager

    preferred = (
        "Noto Sans Thai UI",
        "Noto Sans Thai",
        "Noto Sans",
        "Inter",
        "Liberation Sans",
        "DejaVu Sans",
    )
    available = {font.name for font in font_manager.fontManager.ttflist}
    family = next((name for name in preferred if name in available), "DejaVu Sans")

    matplotlib.rcParams["font.family"] = family
    matplotlib.rcParams["font.sans-serif"] = [family, "Noto Sans", "Inter", "DejaVu Sans"]
    matplotlib.rcParams["axes.unicode_minus"] = False
    return family


def _profile_geometry() -> dict[str, float]:
    """Symmetric OI ladder geometry: call ← strike → put."""
    return {
        "call_value_x": 0.16,
        "call_bar_left": 0.20,
        "call_bar_right": 0.445,
        "call_delta_x": 0.472,
        "strike_x": 0.50,
        "put_delta_x": 0.528,
        "put_bar_left": 0.555,
        "put_bar_right": 0.80,
        "put_value_x": 0.84,
    }


def _price_window_from_hilo(
    candles: list[dict[str, Any]],
    current: float | None,
    *,
    target_range: float = 300.0,
    min_range: float = 80.0,
) -> tuple[float, float]:
    """Build a readable price window from chart HI/LOW.

    The number of option strikes must not decide the chart zoom. When the
    observed candle H/L span is below $300 we zoom in to that real range;
    otherwise we show a $300 window centered on the observed H/L midpoint,
    shifted only when needed to keep the live price visible.
    """
    highs = [_n(row.get("high")) for row in candles]
    lows = [_n(row.get("low")) for row in candles]
    highs = [x for x in highs if x is not None]
    lows = [x for x in lows if x is not None]
    if not highs or not lows:
        base = current if current is not None else 0.0
        half = target_range / 2.0
        return base - half, base + half

    raw_low = min(lows)
    raw_high = max(highs)
    raw_span = max(raw_high - raw_low, 0.0)

    if raw_span <= target_range:
        pad = max(raw_span * 0.04, min_range * 0.03)
        return raw_low - pad, raw_high + pad

    center = (raw_low + raw_high) / 2.0
    half = target_range / 2.0
    low = center - half
    high = center + half

    if current is not None:
        if current < low:
            shift = current - low
            low += shift
            high += shift
        elif current > high:
            shift = current - high
            low += shift
            high += shift

    return low, high


def render_volatility_profile(
    parsed: dict[str, Any],
    *,
    timeframe: str = "h1",
    sd_window: int = 24,
    width: int = 3840,
    height: int = 2160,
    dpi: int = 240,
) -> bytes:
    """Render a clean price chart + dedicated OI/ΔOI profile.

    Price and options information share one CFD coordinate, but occupy separate
    visual regions. OI is never removed from this renderer; it is given enough
    width to remain legible on mobile and desktop exports.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib.ticker import FuncFormatter, MultipleLocator

    _font_setup()

    anchor = build_cfd_price_anchor(parsed)
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=96)
    if not candles:
        raise ValueError("VOL_PROFILE_NO_CFD_OHLC")

    current_cfd = _n(parsed.get("cfd_price"))
    profile = _profile(parsed, anchor)
    oi_sd = _oi_weighted_sd_levels(profile)
    oi_mean_cfd = oi_sd.get("mean")
    oi_std_cfd = oi_sd.get("std")
    sd_levels = dict(oi_sd.get("levels") or {})

    walls = _walls(parsed, anchor)

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    volatility = state.get("volatility") or {}

    nearest_support = _n(levels.get("support_current"))
    nearest_resistance = _n(levels.get("resistance_current"))
    wall_cluster = (
        walls.get("call") is not None
        and walls.get("put") is not None
        and abs(walls["call"] - walls["put"]) < 0.25
    )
    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n(anchor.get("anchor_basis"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))

    visible_low, visible_high = _price_window_from_hilo(
        candles, current_cfd, target_range=300.0
    )

    if profile:
        in_window = [
            row for row in profile
            if visible_low <= row["strike"] <= visible_high
        ]
        pool = in_window or sorted(
            profile,
            key=lambda row: abs(row["strike"] - (current_cfd or 0.0)),
        )[:51]

        # Keep the profile centered around live price when the chain is dense.
        # 51 rows is enough for a useful ladder without turning the image into
        # a wall of unreadable 5px labels.
        if len(pool) > 51 and current_cfd is not None:
            pool = sorted(
                sorted(pool, key=lambda row: abs(row["strike"] - current_cfd))[:51],
                key=lambda row: row["strike"],
            )
        ladder = sorted(pool, key=lambda row: row["strike"])
    else:
        ladder = []

    fig = plt.figure(
        figsize=(width / dpi, height / dpi),
        dpi=dpi,
        facecolor=DARK,
    )

    # ── Header ───────────────────────────────────────────────────────────────
    fig.text(
        0.028, 0.965,
        "GOLD MARKET",
        color=TEXT,
        fontsize=20,
        weight="bold",
        va="top",
    )
    fig.text(
        0.028, 0.934,
        f"OI PROFILE  ·  {timeframe.upper()}",
        color=MUTED,
        fontsize=8.0,
        weight="bold",
        va="top",
    )

    metrics = [
        ("CFD", _fmt(current_cfd), GREEN),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("IV", _fmt_iv(iv), BLUE),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
        ("OI 1SD", f"±{oi_std_cfd:.2f}" if oi_std_cfd is not None else "—", BLUE),
    ]
    metric_x = 0.22
    for label, value, color in metrics:
        fig.text(
            metric_x, 0.948,
            label,
            color="#708078",
            fontsize=6.2,
            weight="bold",
            va="top",
        )
        fig.text(
            metric_x, 0.925,
            value,
            color=color,
            fontsize=11.8,
            weight="bold",
            va="top",
        )
        metric_x += 0.075

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "")
    observed = observed.replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    observed_label = observed[:16] if observed else "—"
    fig.text(
        0.965, 0.965,
        f"{observed_label} ICT",
        color="#697770",
        fontsize=7.2,
        ha="right",
        va="top",
    )

    # ── Shared price space ───────────────────────────────────────────────────
    price_ax = fig.add_axes([0.028, 0.090, 0.620, 0.785], facecolor=PANEL)
    profile_ax = fig.add_axes(
        [0.675, 0.090, 0.300, 0.785],
        facecolor="#08120e",
        sharey=price_ax,
    )

    for ax in (price_ax, profile_ax):
        ax.set_ylim(visible_low, visible_high)
        ax.set_axisbelow(True)
        for spine in ax.spines.values():
            spine.set_color("#203128")
            spine.set_linewidth(0.65)

    price_ax.spines["left"].set_visible(False)
    price_ax.spines["top"].set_visible(False)
    price_ax.spines["bottom"].set_color("#26372f")
    price_ax.spines["right"].set_color("#34483d")

    profile_ax.spines["left"].set_color("#31453b")
    profile_ax.spines["top"].set_visible(False)
    profile_ax.spines["bottom"].set_color("#26372f")
    profile_ax.spines["right"].set_visible(False)

    # Price scale lives between the chart and the OI ladder. Strike values
    # inside the ladder remain the exact options reference; the outer axis is
    # intentionally sparse.
    price_ax.yaxis.tick_right()
    price_ax.tick_params(
        axis="y",
        right=True,
        labelright=True,
        left=False,
        labelleft=False,
        colors="#bcc5c0",
        labelsize=7.4,
        length=3,
        pad=5,
    )
    price_ax.yaxis.set_major_locator(MultipleLocator(10.0))
    price_ax.yaxis.set_major_formatter(
        FuncFormatter(lambda value, _: f"{value:,.0f}")
    )

    price_ax.tick_params(
        axis="x",
        colors="#7f8c86",
        labelsize=6.8,
        length=0,
        pad=5,
    )
    price_ax.grid(
        axis="y",
        color="#1c2923",
        alpha=0.58,
        linewidth=0.45,
    )
    price_ax.grid(
        axis="x",
        color="#17231f",
        alpha=0.35,
        linewidth=0.42,
    )

    profile_ax.tick_params(
        axis="y",
        left=False,
        labelleft=False,
        right=False,
        labelright=False,
        length=0,
    )
    profile_ax.tick_params(axis="x", bottom=False, top=False, labelbottom=False)
    profile_ax.set_xlim(0.0, 1.0)
    profile_transform = profile_ax.get_xaxis_transform()

    # ── Price journey ────────────────────────────────────────────────────────
    for i, row in enumerate(candles):
        up = row["close"] >= row["open"]
        candle_color = GREEN if up else RED
        price_ax.vlines(
            i, row["low"], row["high"],
            color=candle_color,
            linewidth=0.85,
            alpha=0.90,
            zorder=3,
        )
        bottom = min(row["open"], row["close"])
        body = max(abs(row["close"] - row["open"]), 0.025)
        price_ax.add_patch(
            Rectangle(
                (i - 0.30, bottom),
                0.60,
                body,
                facecolor=candle_color,
                edgecolor=candle_color,
                linewidth=0.30,
                alpha=0.94,
                zorder=4,
            )
        )

    price_ax.set_xlim(-1, len(candles))
    price_ax.set_ylim(visible_low, visible_high)

    # SD bands are structural context, not decorative filler.
    sd_style = {
        "-1SD": (BLUE, 0.75, 0.42),
        "+1SD": (BLUE, 0.75, 0.42),
        "-2SD": (PURPLE, 0.68, 0.30),
        "+2SD": (PURPLE, 0.68, 0.30),
        "-3SD": (PURPLE, 0.60, 0.20),
        "+3SD": (PURPLE, 0.60, 0.20),
    }
    for label, level in sd_levels.items():
        if level is None or not visible_low <= level <= visible_high:
            continue
        color, linewidth, alpha = sd_style[label]
        price_ax.axhline(
            level,
            color=color,
            linestyle=(0, (4, 5)),
            linewidth=linewidth,
            alpha=alpha,
            zorder=1,
        )
        price_ax.text(
            len(candles) - 1.7,
            level,
            label,
            color=color,
            fontsize=6.3,
            ha="right",
            va="bottom",
            bbox=dict(
                boxstyle="round,pad=0.08",
                facecolor=DARK,
                edgecolor="none",
                alpha=0.70,
            ),
            zorder=5,
        )

    # OI mean is quieter than the actual wall levels.
    if oi_mean_cfd is not None and visible_low <= oi_mean_cfd <= visible_high:
        price_ax.axhline(
            oi_mean_cfd,
            color="#7f9187",
            linewidth=0.55,
            alpha=0.28,
            zorder=1,
        )

    # Structural wall levels stay in the price pane. This avoids duplicating
    # the same information inside every OI row.
    if wall_cluster:
        wall_specs = [("WALL", walls.get("call"), GOLD)]
    else:
        wall_specs = [
            ("CALL WALL", walls.get("call"), BLUE),
            ("PUT WALL", walls.get("put"), GOLD),
        ]
    wall_specs.append(("GAMMA FLIP", walls.get("gamma"), PURPLE))

    for label, level, color in wall_specs:
        if level is None or not visible_low <= level <= visible_high:
            continue
        price_ax.axhline(
            level,
            color=color,
            linewidth=1.05 if label in {"WALL", "GAMMA FLIP"} else 0.82,
            alpha=0.78,
            zorder=2,
        )
        price_ax.text(
            0.8,
            level,
            f"{label}  {_fmt(level)}",
            color=color,
            fontsize=6.4,
            weight="bold",
            ha="left",
            va="bottom",
            bbox=dict(
                boxstyle="round,pad=0.10",
                facecolor=DARK,
                edgecolor="none",
                alpha=0.75,
            ),
            zorder=7,
        )

    for label, level, color in (
        ("RES", nearest_resistance, BLUE),
        ("SUP", nearest_support, GOLD),
    ):
        if level is None or not visible_low <= level <= visible_high:
            continue
        if wall_cluster and abs(level - (walls.get("call") or 0.0)) <= 0.25:
            continue
        price_ax.axhline(
            level,
            color=color,
            linewidth=0.60,
            linestyle=(0, (2, 4)),
            alpha=0.50,
            zorder=1,
        )
        price_ax.text(
            len(candles) * 0.12,
            level,
            f"{label} {_fmt(level)}",
            color=color,
            fontsize=6.0,
            weight="bold",
            ha="left",
            va="bottom",
            bbox=dict(
                boxstyle="round,pad=0.08",
                facecolor=DARK,
                edgecolor="none",
                alpha=0.68,
            ),
            zorder=6,
        )

    if current_cfd is not None and visible_low <= current_cfd <= visible_high:
        price_ax.axhline(
            current_cfd,
            color=GREEN,
            linewidth=1.35,
            alpha=1.0,
            zorder=12,
        )
        price_ax.text(
            1.004,
            current_cfd,
            f" {_fmt(current_cfd)} ",
            transform=price_ax.get_yaxis_transform(),
            color=DARK,
            fontsize=8.7,
            fontweight="bold",
            ha="left",
            va="center",
            clip_on=False,
            bbox=dict(
                boxstyle="square,pad=0.26",
                facecolor=GREEN,
                edgecolor=GREEN,
                linewidth=0.70,
            ),
            zorder=20,
        )

    # Time axis.
    final_tick = len(candles) - 1
    interval = max(1, len(candles) // 6)
    ticks = sorted(
        set([0, interval, interval * 2, interval * 3, interval * 4, interval * 5, final_tick])
    )
    ticks = [i for i in ticks if 0 <= i < len(candles)]
    labels = []
    for index in ticks:
        stamp = str(candles[index].get("datetime") or "")[:16]
        labels.append(stamp.replace("T", "\n"))
    price_ax.set_xticks(ticks)
    price_ax.set_xticklabels(labels)

    # ── Dedicated OI profile ─────────────────────────────────────────────────
    geometry = _profile_geometry()
    call_value_x = geometry["call_value_x"]
    call_bar_left = geometry["call_bar_left"]
    call_bar_right = geometry["call_bar_right"]
    call_delta_x = geometry["call_delta_x"]
    strike_x = geometry["strike_x"]
    put_delta_x = geometry["put_delta_x"]
    put_bar_left = geometry["put_bar_left"]
    put_bar_right = geometry["put_bar_right"]
    put_value_x = geometry["put_value_x"]

    profile_ax.axvline(
        0.50,
        color="#33483e",
        linewidth=0.80,
        alpha=0.95,
        zorder=2,
    )

    profile_ax.text(
        0.03, 1.025,
        "OPEN INTEREST PROFILE",
        transform=profile_ax.transAxes,
        color=TEXT,
        fontsize=9.0,
        weight="bold",
        ha="left",
        va="bottom",
    )
    profile_ax.text(
        0.03, 0.985,
        "CALL  ←  ΔOI  ←  STRIKE  →  ΔOI  →  PUT",
        transform=profile_ax.transAxes,
        color="#718079",
        fontsize=5.8,
        weight="bold",
        ha="left",
        va="top",
    )

    header_y = 0.955
    profile_ax.text(
        call_bar_left, header_y,
        "CALL OI",
        transform=profile_ax.transAxes,
        color="#8fc1ff",
        fontsize=6.1,
        weight="bold",
        ha="left",
        va="center",
    )
    profile_ax.text(
        call_delta_x, header_y,
        "ΔOI",
        transform=profile_ax.transAxes,
        color="#79d977",
        fontsize=5.7,
        weight="bold",
        ha="center",
        va="center",
    )
    profile_ax.text(
        strike_x, header_y,
        "STRIKE",
        transform=profile_ax.transAxes,
        color="#d4ddd8",
        fontsize=6.1,
        weight="bold",
        ha="center",
        va="center",
    )
    profile_ax.text(
        put_delta_x, header_y,
        "ΔOI",
        transform=profile_ax.transAxes,
        color="#79d977",
        fontsize=5.7,
        weight="bold",
        ha="center",
        va="center",
    )
    profile_ax.text(
        put_bar_right, header_y,
        "PUT OI",
        transform=profile_ax.transAxes,
        color="#f2cf78",
        fontsize=6.1,
        weight="bold",
        ha="right",
        va="center",
    )

    if ladder:
        max_oi = max(
            max((row["call"] for row in ladder), default=0.0),
            max((row["put"] for row in ladder), default=0.0),
        ) or 1.0

        strikes = [row["strike"] for row in ladder]
        gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b > a]
        min_gap = min(gaps) if gaps else 1.0
        row_budget = max(len(ladder), 1)
        data_height = max(visible_high - visible_low, 1.0)

        bar_height = max(
            min(min_gap * 0.34, data_height / row_budget * 0.72),
            0.16,
        )

        # The live row is nearest actual CFD when the exact strike is absent.
        live_row = None
        if current_cfd is not None:
            live_row = min(
                ladder,
                key=lambda row: abs(row["strike"] - current_cfd),
            )

        for row in ladder:
            y = row["strike"]
            is_live_row = live_row is row
            row_face = "#10351f" if is_live_row else "#0a1410"

            # Fine row guides help the eye track CALL → STRIKE → PUT without
            # adding a full chart grid.
            profile_ax.axhspan(
                y - bar_height * 0.70,
                y + bar_height * 0.70,
                facecolor=row_face,
                alpha=0.82 if is_live_row else 0.34,
                zorder=0,
            )

            call_ratio = row["call"] / max_oi
            put_ratio = row["put"] / max_oi
            call_width = (call_bar_right - call_bar_left) * call_ratio
            put_width = (put_bar_right - put_bar_left) * put_ratio

            if call_width > 0:
                profile_ax.add_patch(
                    Rectangle(
                        (
                            call_bar_right - call_width,
                            y - bar_height / 2.0,
                        ),
                        call_width,
                        bar_height,
                        facecolor=BLUE,
                        edgecolor="none",
                        alpha=0.90 if is_live_row else 0.82,
                        transform=profile_transform,
                        zorder=4,
                    )
                )

            if put_width > 0:
                profile_ax.add_patch(
                    Rectangle(
                        (
                            put_bar_left,
                            y - bar_height / 2.0,
                        ),
                        put_width,
                        bar_height,
                        facecolor=GOLD,
                        edgecolor="none",
                        alpha=0.92 if is_live_row else 0.82,
                        transform=profile_transform,
                        zorder=4,
                    )
                )

            cchg = row.get("call_change")
            pchg = row.get("put_change")
            cchg_text = "" if cchg is None else f"{cchg:+.0f}"
            pchg_text = "" if pchg is None else f"{pchg:+.0f}"
            cchg_color = GREEN if (cchg or 0) >= 0 else RED
            pchg_color = GREEN if (pchg or 0) >= 0 else RED

            row_font = 6.0 if len(ladder) <= 41 else 5.2
            strike_font = 6.4 if len(ladder) <= 41 else 5.7

            # OI size is printed at the outside of the mirrored bars.
            profile_ax.text(
                call_value_x,
                y,
                f"{int(round(row['call'])):,}",
                transform=profile_ax.get_yaxis_transform(),
                color="#dce7e0",
                fontsize=row_font,
                weight="bold" if is_live_row else "normal",
                ha="right",
                va="center",
                zorder=7,
            )
            profile_ax.text(
                call_delta_x,
                y,
                cchg_text,
                transform=profile_ax.get_yaxis_transform(),
                color=cchg_color if cchg_text else "#53615a",
                fontsize=5.35,
                weight="bold",
                ha="center",
                va="center",
                zorder=8,
            )

            # Exact strike is the strongest text element in the ladder.
            profile_ax.text(
                strike_x,
                y,
                f"{row['strike']:,.2f}",
                transform=profile_ax.get_yaxis_transform(),
                color=TEXT if is_live_row else "#c5cec8",
                fontsize=strike_font,
                weight="bold",
                ha="center",
                va="center",
                zorder=9,
            )

            profile_ax.text(
                put_delta_x,
                y,
                pchg_text,
                transform=profile_ax.get_yaxis_transform(),
                color=pchg_color if pchg_text else "#53615a",
                fontsize=5.35,
                weight="bold",
                ha="center",
                va="center",
                zorder=8,
            )
            profile_ax.text(
                put_value_x,
                y,
                f"{int(round(row['put'])):,}",
                transform=profile_ax.get_yaxis_transform(),
                color="#f3d483",
                fontsize=row_font,
                weight="bold" if is_live_row else "normal",
                ha="left",
                va="center",
                zorder=7,
            )

        if live_row is not None:
            y = live_row["strike"]
            profile_ax.axhline(
                y,
                color=GREEN,
                linewidth=1.0,
                alpha=0.78,
                zorder=10,
            )
            profile_ax.text(
                0.985,
                y,
                f"LIVE  {_fmt(current_cfd)}",
                transform=profile_ax.get_yaxis_transform(),
                color=DARK,
                fontsize=6.5,
                weight="bold",
                ha="right",
                va="center",
                bbox=dict(
                    boxstyle="round,pad=0.16",
                    facecolor=GREEN,
                    edgecolor=GREEN,
                    linewidth=0.55,
                ),
                zorder=14,
            )

    # Keep the profile coordinate clean; exact strikes live inside the ladder.
    profile_ax.xaxis.set_visible(False)

    # The outer price axis gives a shared reference without duplicating strike
    # labels across both panes.
    profile_ax.set_yticks([])

    # ── Footer ───────────────────────────────────────────────────────────────
    footer_left = (
        f"OI mean {_fmt(oi_mean_cfd)}  ·  OI 1SD ±{_fmt(oi_std_cfd)}"
        if oi_mean_cfd is not None and oi_std_cfd is not None
        else "OI distribution unavailable"
    )
    footer_right = (
        f"CFD {_fmt(current_cfd)}  ·  FUT {_fmt(futures)}  ·  "
        f"BASIS {_fmt(basis)}  ·  {len(ladder)} strikes"
    )
    fig.text(
        0.028, 0.026,
        footer_left,
        color="#697770",
        fontsize=6.4,
        va="bottom",
    )
    fig.text(
        0.965, 0.026,
        footer_right,
        color="#697770",
        fontsize=6.4,
        ha="right",
        va="bottom",
    )

    out = BytesIO()
    fig.savefig(
        out,
        format="png",
        dpi=dpi,
        facecolor=DARK,
        bbox_inches="tight",
        pad_inches=0.035,
        pil_kwargs={"compress_level": 9},
    )
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_volatility_profile"]
