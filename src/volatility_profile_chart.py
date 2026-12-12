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
from datetime import datetime, timedelta, timezone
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
    """Return the latest valid source bars even while the market is closed.

    Weekend/maintenance timestamps are not a reason to discard historical
    price discovery. Only empty candles and tiny synthetic bars stamped inside
    known closed windows are removed; valid Friday/Sunday-reopen bars remain
    available for a last-available chart.
    """
    from datetime import datetime, timedelta, timezone

    ict = timezone(timedelta(hours=7))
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
            return dt.astimezone(ict)
        except (TypeError, ValueError):
            return None

    for row in rows:
        close = _n(row.get("close"))
        op = _n(row.get("open"))
        high = _n(row.get("high"))
        low = _n(row.get("low"))
        if None in (close, op, high, low):
            continue

        price_range = high - low
        dt = local_time(row.get("datetime") or row.get("time"))
        if dt is not None:
            weekday = dt.weekday()  # Mon=0 ... Sat=5, Sun=6
            minutes = dt.hour * 60 + dt.minute
            daily_break = 4 * 60 <= minutes < 5 * 60
            weekend_closed = (
                (weekday == 5 and minutes >= 4 * 60)
                or weekday == 6
                or (weekday == 0 and minutes < 5 * 60)
            )
            # Keep material bars with real price movement even if their
            # timestamp falls in a closed window. Drop only tiny synthetic
            # maintenance/weekend placeholders.
            if (daily_break or weekend_closed) and price_range < 0.25:
                continue

        if timeframe.lower() == "h1" and price_range < 0.25:
            continue
        if high == low and op == close:
            continue

        active.append({
            "datetime": row.get("datetime") or row.get("time"),
            "open": op, "high": high, "low": low, "close": close,
        })

    return active[-limit:]


def _has_live_profile_quote(parsed: dict[str, Any], timeframe: str, candles: list[dict[str, Any]]) -> bool:
    snapshot = parsed.get("delivery_price_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = ((parsed.get("raw_series") or {}).get("delivery_price_snapshot") or {})
    if str(snapshot.get("quality_status") or "").upper() != "FRESH" or _n(snapshot.get("price")) is None:
        return False
    quote_raw = snapshot.get("market_timestamp") or snapshot.get("received_at")
    observed_raw = parsed.get("observed_at") or parsed.get("retrieved_at") or snapshot.get("received_at")
    bar_raw = (candles[-1].get("datetime") or candles[-1].get("time")) if candles else None
    try:
        quote_time = datetime.fromisoformat(str(quote_raw).replace("Z", "+00:00"))
        observed_time = datetime.fromisoformat(str(observed_raw).replace("Z", "+00:00"))
        bar_time = datetime.fromisoformat(str(bar_raw).replace("Z", "+00:00"))
        if quote_time.tzinfo is None:
            quote_time = quote_time.replace(tzinfo=timezone.utc)
        if observed_time.tzinfo is None:
            observed_time = observed_time.replace(tzinfo=timezone.utc)
        if bar_time.tzinfo is None:
            bar_time = bar_time.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    lag = (quote_time.astimezone(timezone.utc) - bar_time.astimezone(timezone.utc)).total_seconds()
    if lag < -60 or lag > (45 if timeframe.lower() == "m15" else 135) * 60:
        return False
    local = observed_time.astimezone(timezone.utc) + timedelta(hours=7)
    weekday = local.weekday()
    minutes = local.hour * 60 + local.minute
    daily_break = 4 * 60 <= minutes < 5 * 60
    weekend = (
        (weekday == 5 and minutes >= 4 * 60)
        or weekday == 6
        or (weekday == 0 and minutes < 5 * 60)
    )
    return not (daily_break or weekend)


def _ict_bar_label(value: Any) -> str:
    if not value:
        return "TIME UNKNOWN"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (dt.astimezone(timezone.utc) + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M ICT")
    except (TypeError, ValueError):
        return str(value)[:16]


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
        "call_text_x": 0.63,
        "call_change_x": 0.77,
        "call_bar_left": 0.64,
        "call_bar_right": 0.755,
        "strike_x": 0.79,
        "put_bar_left": 0.825,
        "put_bar_right": 0.94,
        "put_text_x": 0.945,
        "put_change_x": 0.96,
        "price_axis_x": 0.975,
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
    """Render a polished TradingView-style chart with a compact OI profile.

    The image is deliberately presentation-only: no narrative, bias score,
    trade plan or desk commentary. Those belong in Telegram.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib.transforms import blended_transform_factory

    _font_setup()

    anchor = build_cfd_price_anchor(parsed)
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=96)
    if not candles:
        raise ValueError("VOL_PROFILE_NO_CFD_OHLC")

    live_bar = _has_live_profile_quote(parsed, timeframe, candles)
    current_cfd = (
        _n(parsed.get("cfd_price"))
        if live_bar else _n(candles[-1].get("close"))
    )
    price_marker_color = GREEN if live_bar else GOLD
    last_bar_label = _ict_bar_label(candles[-1].get("datetime"))
    profile = _profile(parsed, anchor)
    oi_sd = _oi_weighted_sd_levels(profile)
    oi_mean_cfd = oi_sd.get("mean")
    oi_std_cfd = oi_sd.get("std")
    sd_levels = dict(oi_sd.get("levels") or {})

    walls = _walls(parsed, anchor)
    gamma_concentrations = _gamma_concentrations(parsed)

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    psychology = raw.get("market_psychology") or {}
    volatility = state.get("volatility") or {}

    nearest_support = _n(levels.get("support_current"))
    nearest_resistance = _n(levels.get("resistance_current"))
    wall_cluster = (
        walls.get("call") is not None
        and walls.get("put") is not None
        and abs(walls["call"] - walls["put"]) < 0.05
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
        if in_window:
            ladder = sorted(in_window, key=lambda row: row["strike"])
            # Up to 61 rows gives a practical $5-strike ladder across $300.
            # If the source chain is denser, keep the nearest strikes to price.
            if len(ladder) > 61 and current_cfd is not None:
                ladder = sorted(
                    sorted(ladder, key=lambda row: abs(row["strike"] - current_cfd))[:61],
                    key=lambda row: row["strike"],
                )
        else:
            ladder = sorted(
                profile,
                key=lambda row: abs(row["strike"] - (current_cfd or 0.0)),
            )[:41]
            ladder = sorted(ladder, key=lambda row: row["strike"])
    else:
        ladder = []

    # TradingView-style canvas: one price coordinate, with the OI profile
    # overlaid on the right edge of the chart rather than placed in a separate box.
    fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor=DARK)
    fig.subplots_adjust(left=0.025, right=0.965, top=0.975, bottom=0.055)

    # ── Header / terminal status ────────────────────────────────────────────
    header_y = 0.965
    fig.text(0.025, header_y, "XAUUSD", color=TEXT, fontsize=19, weight="bold", va="top")
    fig.text(0.094, header_y, "LIVE" if live_bar else "LAST BAR", color=GREEN if live_bar else GOLD, fontsize=8.2, weight="bold", va="top")
    fig.text(0.150, header_y + 0.002, "•", color=GREEN if live_bar else GOLD, fontsize=11, va="top")
    fig.text(0.176, header_y - 0.002, timeframe.upper(), color=MUTED, fontsize=8.2, weight="bold", va="top")
    fig.text(0.025, 0.930, "GOLD / CFD", color="#66756e", fontsize=6.5, weight="bold", va="top")

    metrics = [
        ("PRICE" if live_bar else "LAST BAR", _fmt(current_cfd), GREEN if live_bar else GOLD),
        ("FUTURES", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("OI 1SD", f"±{oi_std_cfd:.2f}" if oi_std_cfd is not None else "—", BLUE),
        ("IV", _fmt_iv(iv), GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    ]
    mx=0.245
    for label,value,color in metrics:
        fig.text(mx, 0.944, label, color="#687770", fontsize=6.1, weight="bold", va="top")
        fig.text(mx, 0.921, value, color=color, fontsize=11.4, weight="bold", va="top")
        mx += 0.105

    pill_x=0.78
    for label in ("M5","M15","H1","H4"):
        active=label.lower()==timeframe.lower()
        fig.text(
            pill_x,0.939,label,
            color=DARK if active else MUTED,
            fontsize=6.5,weight="bold",ha="center",va="center",
            bbox=dict(boxstyle="round,pad=0.24",facecolor=GREEN if active else PANEL,
                      edgecolor=GREEN if active else "#26372f",linewidth=0.6),
        )
        pill_x += 0.031

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "")
    observed = observed.replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    observed_label = observed[:16] if observed else "—"
    fig.text(0.965, 0.966, f"{observed_label} ICT", color="#697770", fontsize=7.0, ha="right", va="top")

    # ── Single chart coordinate system ──────────────────────────────────────
    ax = fig.add_axes([0.025, 0.075, 0.940, 0.815], facecolor=PANEL)

    for spine in ax.spines.values():
        spine.set_color("#21312a")
        spine.set_linewidth(0.7)
    ax.spines["left"].set_visible(False)
    ax.spines["top"].set_visible(False)
    ax.spines["bottom"].set_color("#26352e")
    ax.spines["right"].set_color("#31443a")

    # Candles.
    for i,row in enumerate(candles):
        up=row["close"] >= row["open"]
        c=GREEN if up else RED
        ax.vlines(i,row["low"],row["high"],color=c,linewidth=0.8,alpha=0.90,zorder=3)
        bottom=min(row["open"],row["close"])
        body=max(abs(row["close"]-row["open"]),0.025)
        ax.add_patch(Rectangle((i-0.30,bottom),0.60,body,facecolor=c,edgecolor=c,
                               linewidth=0.30,alpha=0.93,zorder=4))

    low,high = visible_low, visible_high
    ax.set_xlim(-1,len(candles))
    ax.set_ylim(low,high)
    ax.set_axisbelow(True)

    # Calm TradingView-like grid.
    ax.grid(True,which="major",axis="both",color="#1c2923",alpha=0.52,linewidth=0.45,zorder=0)
    ax.tick_params(axis="x",colors="#83918a",labelsize=6.8,length=0,pad=5)
    ax.tick_params(axis="y",right=True,labelright=True,left=False,labelleft=False,
                   colors="#9ba7a1",labelsize=7.2,length=3,pad=6)
    ax.set_ylabel("")

    # SD structure: subtle, thin, full-width levels.
    sd_style={
        "-1SD":(BLUE,0.68,0.45), "+1SD":(BLUE,0.68,0.45),
        "-2SD":(PURPLE,0.68,0.38), "+2SD":(PURPLE,0.68,0.38),
        "-3SD":(PURPLE,0.72,0.34), "+3SD":(PURPLE,0.72,0.34),
    }
    for label,level in sd_levels.items():
        if level is None: continue
        color,lw,alpha=sd_style[label]
        ax.axhline(level,color=color,linestyle=(0,(4,5)),linewidth=lw,alpha=alpha,zorder=1)
        ax.text(
            len(candles)-1.8,level,label,color=color,fontsize=6.2,ha="right",va="bottom",
            bbox=dict(boxstyle="round,pad=0.08",facecolor=DARK,edgecolor="none",alpha=0.55),zorder=5,
        )

    # Mean is intentionally quieter than structural levels.
    if oi_mean_cfd is not None:
        ax.axhline(oi_mean_cfd,color="#819089",linewidth=0.55,alpha=0.30,zorder=1)

    # Structural levels sit behind candles/profile. Labels are compact.
    wall_specs = []
    if wall_cluster:
        wall_specs.append(("WALL CLUSTER", walls.get("call"), GOLD))
    else:
        wall_specs.extend((
            ("CALL WALL", walls.get("call"), BLUE),
            ("PUT WALL", walls.get("put"), GOLD),
        ))
    wall_specs.append(("GAMMA FLIP", walls.get("gamma"), PURPLE))

    for label, level, color in wall_specs:
        if level is None:
            continue
        ax.axhline(level, color=color, linewidth=0.95, alpha=0.78, zorder=2)
        ax.text(
            len(candles) * 0.47,
            level,
            f"{label}  {_fmt(level)}",
            color=color,
            fontsize=6.2,
            weight="bold",
            ha="left",
            va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor="none", alpha=0.68),
            zorder=6,
        )

    for label, level, color in (
        ("NEAREST RES", nearest_resistance, BLUE),
        ("NEAREST SUP", nearest_support, GOLD),
    ):
        if level is None:
            continue
        if wall_cluster and abs(level - (walls.get("call") or 0.0)) < 0.05:
            continue
        ax.axhline(
            level,
            color=color,
            linewidth=0.55,
            linestyle=(0, (2, 4)),
            alpha=0.55,
            zorder=1,
        )

    if current_cfd is not None:
        ax.axhline(current_cfd,color=GREEN,linewidth=0.95,alpha=0.92,zorder=6)

    # ── Psychology event markers ────────────────────────────────────────────
    # Observable wall reactions are shown on the price journey; interpretation
    # remains in the text layer so the chart does not become a paragraph.
    psych_events = [
        x for x in (psychology.get("wall_events") or [])
        if isinstance(x, dict)
    ]
    time_keys = {
        str(row.get("datetime") or "")[:16]: idx
        for idx, row in enumerate(candles)
    }
    for event in psych_events[-10:]:
        event_time = str(event.get("time") or "")[:16]
        idx = time_keys.get(event_time)
        if idx is None:
            for i, row in enumerate(candles):
                stamp = str(row.get("datetime") or "")
                if stamp[:13] == event_time[:13]:
                    idx = i
                    break
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue

        reaction = str(event.get("reaction") or "").upper()
        if reaction in {"ACCEPT_UP", "CROSS_UP"}:
            marker, color = "▲", GREEN
        elif reaction in {"ACCEPT_DOWN", "CROSS_DOWN"}:
            marker, color = "▼", GREEN
        else:
            marker, color = "×", RED

        ax.scatter(
            idx,
            level,
            s=34,
            marker=marker,
            color=color,
            edgecolors=DARK,
            linewidths=0.45,
            zorder=13,
        )
        ax.annotate(
            reaction.replace("_", " "),
            (idx, level),
            xytext=(0, 9 if marker != "×" else -12),
            textcoords="offset points",
            color="#d5dfd9",
            fontsize=5.4,
            ha="center",
            va="bottom" if marker != "×" else "top",
            bbox=dict(
                boxstyle="round,pad=0.12",
                facecolor=DARK,
                edgecolor="none",
                alpha=0.70,
            ),
            zorder=13,
        )

    squeeze = psychology.get("squeeze") or {}
    squeeze_label = str(squeeze.get("status") or "UNKNOWN").replace("_", " ")
    state_label = str(psychology.get("state") or "OBSERVE").replace("_", " ")
    fig.text(
        0.965,
        0.930,
        f"STATE  {state_label}  •  SQUEEZE  {squeeze_label}",
        color="#77857d",
        fontsize=6.3,
        ha="right",
        va="top",
    )
    ax.text(
        0.955,current_cfd,f"{_fmt(current_cfd)}",transform=blended_transform_factory(ax.transAxes,ax.transData),
        color=DARK,fontsize=7.5,weight="bold",ha="right",va="center",
        bbox=dict(boxstyle="round,pad=0.15",facecolor=GREEN,edgecolor=GREEN),zorder=12,
    )

    xticks=[0,len(candles)//4,len(candles)//2,3*len(candles)//4,len(candles)-1]
    xlabels=[]
    for idx in xticks:
        stamp=str(candles[int(idx)].get("datetime") or "")[:16]
        xlabels.append(stamp.replace("T","\n"))
    ax.set_xticks(xticks)
    ax.set_xticklabels(xlabels,color="#7d8a84",fontsize=6.4)

    # ── TradingView-style OI profile overlay ────────────────────────────────
    # The profile is drawn inside the same axes and shares the exact price axis.
    # This removes the artificial split-panel look from the previous version.
    geometry = _profile_geometry()
    profile_x0, profile_x1 = 0.625, 0.945
    strike_x = geometry["strike_x"]
    call_bar_left, call_bar_right = geometry["call_bar_left"], geometry["call_bar_right"]
    put_bar_left, put_bar_right = geometry["put_bar_left"], geometry["put_bar_right"]
    price_axis_x = geometry["price_axis_x"]
    profile_transform=blended_transform_factory(ax.transAxes,ax.transData)

    # Gentle shading only where the profile lives.
    ax.fill_betweenx([low,high],profile_x0,profile_x1,transform=profile_transform,
                     color="#08110d",alpha=0.46,zorder=1)
    ax.axvline(ax.get_xlim()[0],color="none")
    ax.vlines(0,0,1,color="none")
    ax.plot([strike_x,strike_x],[low,high],transform=profile_transform,
            color="#304039",linewidth=0.65,alpha=0.80,zorder=2)

    # Header row for the profile, matching a clean terminal ladder.
    ax.text(call_bar_left,0.965,"CALL OI",transform=ax.transAxes,color="#8db9ff",fontsize=6.4,
            weight="bold",ha="left",va="center",zorder=10)
    ax.text(call_bar_right-0.003,0.965,"ΔOI",transform=ax.transAxes,color="#6fdf64",fontsize=5.8,
            weight="bold",ha="right",va="center",zorder=10)
    ax.text(strike_x,0.965,"STRIKE",transform=ax.transAxes,color="#b4beb8",fontsize=6.4,
            weight="bold",ha="center",va="center",zorder=10)
    ax.text(put_bar_left+0.002,0.965,"PUT OI",transform=ax.transAxes,color="#f2cf78",fontsize=6.4,
            weight="bold",ha="left",va="center",zorder=10)
    ax.text(put_bar_right,0.965,"ΔOI",transform=ax.transAxes,color="#6fdf64",fontsize=5.8,
            weight="bold",ha="right",va="center",zorder=10)

    if ladder:
        max_oi=max(max((row["call"] for row in ladder),default=0.0),
                   max((row["put"] for row in ladder),default=0.0)) or 1.0
        strikes=[row["strike"] for row in ladder]
        gaps=[b-a for a,b in zip(strikes,strikes[1:]) if b>a]
        gap=min(gaps) if gaps else 1.0
        row_budget=max(len(ladder), 1)
        bar_height=max(min(gap*0.34, (high-low) / row_budget * 0.72), 0.16)
        call_span=call_bar_right-call_bar_left
        put_span=put_bar_right-put_bar_left

        for row in ladder:
            y=row["strike"]
            call_w=(row["call"]/max_oi)*call_span
            put_w=(row["put"]/max_oi)*put_span

            ax.add_patch(Rectangle((call_bar_right-call_w,y-bar_height/2),call_w,bar_height,
                                   transform=profile_transform,facecolor=BLUE,edgecolor="none",
                                   alpha=0.90,zorder=4))
            ax.add_patch(Rectangle((put_bar_left,y-bar_height/2),put_w,bar_height,
                                   transform=profile_transform,facecolor=GOLD,edgecolor="none",
                                   alpha=0.90,zorder=4))

            cchg=row.get("call_change")
            pchg=row.get("put_change")
            cchg_txt="" if cchg is None else f"{cchg:+.0f}"
            pchg_txt="" if pchg is None else f"{pchg:+.0f}"
            cchg_color=GREEN if (cchg or 0)>=0 else RED
            pchg_color=GREEN if (pchg or 0)>=0 else RED

            ax.text(call_bar_left-0.006,y,f"{int(round(row['call']))}",transform=profile_transform,
                    color="#dbe5df",fontsize=5.9,ha="right",va="center",zorder=7)
            if cchg_txt:
                ax.text(call_bar_right+0.004,y,cchg_txt,transform=profile_transform,color=cchg_color,
                        fontsize=5.6,weight="bold",ha="left",va="center",zorder=7)

            ax.text(strike_x,y,f"{row['strike']:,.2f}",transform=profile_transform,
                    color="#e5ece7",fontsize=6.3,weight="bold",ha="center",va="center",
                    bbox=dict(boxstyle="round,pad=0.08",facecolor=DARK,edgecolor="none",alpha=0.80),zorder=8)

            ax.text(put_bar_left+0.006,y,f"{int(round(row['put']))}",transform=profile_transform,
                    color="#f1d37f",fontsize=5.9,ha="left",va="center",zorder=7)
            if pchg_txt:
                ax.text(put_bar_right+0.004,y,pchg_txt,transform=profile_transform,color=pchg_color,
                        fontsize=5.6,weight="bold",ha="left",va="center",zorder=7)

        shown = list(strikes)
        # Keep TradingView's single right-side price scale as the only y labels.
        ax.set_yticks(shown)
        label_size = 6.9 if len(shown) <= 45 else 5.9
        ax.set_yticklabels([f"{v:,.2f}" for v in shown],color="#a8b3ad",fontsize=label_size,weight="bold")
        ax.yaxis.tick_right()

    # Current price marker and wall lines continue through the OI profile.
    if current_cfd is not None:
        marker_color = GREEN if live_bar else GOLD
        ax.text(price_axis_x,current_cfd,f" {_fmt(current_cfd)} ",transform=profile_transform,
                color=DARK,fontsize=7.4,weight="bold",ha="right",va="center",
                bbox=dict(boxstyle="round,pad=0.13",facecolor=marker_color,edgecolor=marker_color),zorder=15)

    for level,color in ((walls.get("call"),BLUE),(walls.get("put"),GOLD),(walls.get("gamma"),PURPLE)):
        if level is not None:
            ax.axhline(level,color=color,linewidth=0.65,alpha=0.40,zorder=2)

    visible_low,visible_high=ax.get_ylim()
    for level,_,_label in gamma_concentrations:
        if visible_low<=level<=visible_high and level not in {walls.get("call"),walls.get("put"),walls.get("gamma")}:
            ax.axhline(level,color=PURPLE,linewidth=0.48,alpha=0.20,zorder=1)

    # Footer kept minimal, like a terminal status line.
    footer_left=(
        f"CFD {_fmt(current_cfd)}  •  OI-MEAN {_fmt(oi_mean_cfd)}  •  OI-1SD ±{_fmt(oi_std_cfd)}"
        + (
            f"  •  SUP {_fmt(nearest_support)}  •  RES {_fmt(nearest_resistance)}"
            if nearest_support is not None and nearest_resistance is not None
            else ""
        )
    )
    footer_right=(f"FUT {_fmt(futures)}  •  Basis {basis:+.2f}  •  {timeframe.upper()}  •  {len(candles)} bars"
                  if futures is not None and basis is not None else f"{timeframe.upper()}  •  {len(candles)} bars")
    fig.text(0.025,0.023,footer_left,color="#697770",fontsize=6.2,va="bottom")
    fig.text(0.965,0.023,footer_right,color="#697770",fontsize=6.2,ha="right",va="bottom")
    profile_bar_label = "LIVE QUOTE" if live_bar else "LAST AVAILABLE OHLC BAR"
    fig.text(0.025,0.006,f"{profile_bar_label} · {last_bar_label}",color=GREEN if live_bar else GOLD,fontsize=6.0,va="bottom")

    out = BytesIO()
    fig.savefig(
        out, format="png", dpi=dpi, facecolor=DARK,
        bbox_inches="tight", pad_inches=0.035,
        pil_kwargs={"compress_level": 9},
    )
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_volatility_profile"]
