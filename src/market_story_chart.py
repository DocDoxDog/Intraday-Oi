"""Reference-style M15 XAUUSD Price Journey + OI vertical profile.

Visual contract derived from the supplied reference images:
- M15 candles are the main price journey.
- One shared CFD price axis spans the chart and OI profile.
- Right side uses compact per-strike labels: C OI / ΔOI / P OI.
- OI bars are anchored to the right edge, with call/put halves at the same strike.
- SD / FIX / Wall / Live are source-bound levels, not LLM prose.
- The chart is a clean evidence map; interpretation stays in Telegram text.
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
    _walls,
    _profile,
    _oi_weighted_sd_levels,
)
from src.cfd_anchor import build_cfd_price_anchor, futures_to_cfd
from src.trade_plan_engine import build_trade_execution_plan

DARK = "#07100c"
PANEL = "#0b1511"
PROFILE = "#0f1915"
GRID = "#1d2a24"
BORDER = "#334238"
TEXT = "#f1f5f2"
MUTED = "#9aa79f"
GREEN = "#65e35c"
RED = "#ff5d5d"
BLUE = "#4c9cff"
GOLD = "#f4bd3b"
PURPLE = "#b56cff"
PINK = "#ff5da2"
CYAN = "#45c7e8"
ORANGE = "#ff8a3d"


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
    return "—" if v is None else f"{v:+.0f}"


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


def _event_index(candles: list[dict[str, Any]], event_time: Any) -> int | None:
    if not event_time:
        return None
    target_raw = str(event_time).replace("Z", "")
    try:
        target = datetime.fromisoformat(target_raw.replace("+00:00", ""))
    except ValueError:
        target = None

    best_i: int | None = None
    best_dist: float | None = None
    for i, row in enumerate(candles):
        raw = str(row.get("datetime") or "").replace("Z", "")
        try:
            stamp = datetime.fromisoformat(raw.replace("+00:00", ""))
        except ValueError:
            continue
        dist = abs((stamp - target).total_seconds()) if target else (0 if raw[:16] == target_raw[:16] else 1e12)
        if best_dist is None or dist < best_dist:
            best_i, best_dist = i, dist
    return best_i


def _draw_candles(ax: Any, candles: list[dict[str, Any]]) -> None:
    width = 0.60
    for i, row in enumerate(candles):
        o = _n(row.get("open"))
        h = _n(row.get("high"))
        l = _n(row.get("low"))
        c = _n(row.get("close"))
        if None in (o, h, l, c):
            continue
        color = GREEN if c >= o else RED
        ax.vlines(i, l, h, color=color, linewidth=0.85, alpha=0.95, zorder=5)
        body_low = min(o, c)
        body_h = max(abs(c - o), 0.025)
        ax.add_patch(
            Rectangle(
                (i - width / 2, body_low),
                width,
                body_h,
                facecolor=color,
                edgecolor=color,
                linewidth=0.25,
                zorder=6,
            )
        )


def _pick_profile_rows(
    profile: list[dict[str, float | None]],
    current: float | None,
    *,
    max_rows: int = 60,
) -> list[dict[str, float | None]]:
    if not profile:
        return []
    if current is None:
        return sorted(profile, key=lambda r: r["strike"])[-max_rows:]

    near = sorted(profile, key=lambda r: abs(r["strike"] - current))[:max_rows]
    strongest = sorted(
        profile,
        key=lambda r: max(r.get("call") or 0.0, r.get("put") or 0.0),
        reverse=True,
    )[:8]

    merged: dict[float, dict[str, float | None]] = {}
    for row in near + strongest:
        merged[round(float(row["strike"]), 4)] = row

    rows = sorted(merged.values(), key=lambda r: abs(r["strike"] - current))
    return sorted(rows[:max_rows], key=lambda r: r["strike"])



def _draw_gamma_blocks(ax: Any, gamma: dict[str, Any], low: float, high: float) -> None:
    """Show a few price blocks for positive/negative gamma concentrations without clutter."""
    blocks = [
        ("+GAMMA BLOCK", gamma.get("positive_concentrations") or [], GREEN),
        ("-GAMMA BLOCK", gamma.get("negative_concentrations") or [], RED),
    ]
    for label, rows, color in blocks:
        valid = []
        for row in rows[:4]:
            level = _n(row.get("strike_cfd"))
            value = _n(row.get("aggregate_gex"))
            if level is not None and value is not None and low <= level <= high:
                valid.append((level, abs(value)))
        if not valid:
            continue
        for idx, (level, _) in enumerate(valid[:3]):
            half = 4.0
            if idx + 1 < len(valid):
                half = min(8.0, max(3.0, abs(valid[idx + 1][0] - level) * 0.35))
            block_low = max(low, level - half)
            block_high = min(high, level + half)
            ax.axhspan(
                block_low,
                block_high,
                color=color,
                alpha=0.085,
                zorder=0.4,
            )
            rail_x = 0.025 if label.startswith("+") else 0.17
            ax.text(
                rail_x,
                level,
                f"{label} {_fmt(level)}",
                transform=ax.get_yaxis_transform(),
                color=color,
                fontsize=5.2,
                weight="bold",
                ha="left",
                va="center",
                bbox=dict(
                    boxstyle="round,pad=0.10",
                    facecolor=PANEL,
                    edgecolor=color,
                    linewidth=0.5,
                    alpha=0.90,
                ),
                zorder=10,
            )

def _profile_level_candidates(
    profile: list[dict[str, float | None]],
    current: float | None,
    side: str,
    *,
    limit: int = 4,
) -> list[float]:
    if current is None:
        return []
    key = "call" if side == "call" else "put"
    rows = [
        r for r in profile
        if ((r["strike"] > current) if side == "call" else (r["strike"] < current))
        and (r.get(key) or 0.0) > 0
    ]
    rows.sort(key=lambda r: (-(r.get(key) or 0.0), abs(r["strike"] - current)))
    out: list[float] = []
    for row in rows:
        level = float(row["strike"])
        if any(abs(level - x) < 0.5 for x in out):
            continue
        out.append(level)
        if len(out) >= limit:
            break
    return out


def _split_layers(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        return {str(x).strip().lower() for x in value if str(x).strip()}
    return {x.strip().lower() for x in str(value or '').split(',') if x.strip()}


def _chart_options(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get('raw_series') or {}
    configured = raw.get('market_story_chart') or raw.get('chart_config') or {}

    def pick(name: str, env_name: str, default: Any) -> Any:
        if name in configured:
            return configured.get(name)
        import os
        return os.environ.get(env_name, default)

    try:
        price_range = max(120.0, min(300.0, float(pick('price_range', 'OI_MARKET_STORY_PRICE_RANGE', 200))))
    except (TypeError, ValueError):
        price_range = 300.0

    mode = str(pick('mode', 'OI_MARKET_STORY_MODE', 'full') or 'full').strip().lower()
    mobile = mode in {'mobile', 'focus'}
    layers = _split_layers(pick('layers', 'OI_MARKET_STORY_LAYERS', 'oi,sd,trade'))
    profile_mode = str(pick('profile_mode', 'OI_MARKET_STORY_PROFILE_MODE', 'oi') or 'oi').strip().lower()
    if profile_mode not in {'oi', 'gex', 'dex'}:
        profile_mode = 'oi'

    return {
        'price_range': price_range,
        'mobile': mobile,
        'layers': layers,
        'profile_mode': profile_mode,
        'show_oi': 'oi' in layers,
        'show_sd': 'sd' in layers,
        'show_trade': 'trade' in layers,
        'show_gex': 'gex' in layers or profile_mode == 'gex',
        'show_dex': 'dex' in layers or profile_mode == 'dex',
    }


def _metric_profile_rows(parsed: dict[str, Any], anchor: dict[str, Any], profile: list[dict[str, float | None]], mode: str) -> list[tuple[float, float | None]]:
    raw = parsed.get('raw_series') or {}
    source = raw.get('gex') if mode == 'gex' else raw.get('dex')
    rows = (source or {}).get('rows') or []
    if not isinstance(rows, list):
        return []
    derived = []
    for row in rows:
        strike_cfd = futures_to_cfd(row.get('strike'), anchor)
        if strike_cfd is None:
            continue
        value = _n(row.get('net_gex')) if mode == 'gex' else _n(row.get('aggregate_oi_dex_usd'))
        derived.append((strike_cfd, value))
    output = []
    for row in profile:
        strike = float(row['strike'])
        nearest = None
        distance = None
        for level, value in derived:
            dist = abs(level - strike)
            if distance is None or dist < distance:
                nearest, distance = value, dist
        output.append((strike, nearest))
    return output


def _render_trade_order(ax: Any, order: dict[str, Any], low: float, high: float, candle_count: int, lane: int = 0) -> dict[str, Any] | None:
    entry = _n(order.get("entry"))
    stop = _n(order.get("stop"))
    targets = [_n(x) for x in (order.get("targets") or [])[:4] if _n(x) is not None]
    if entry is None or stop is None or not targets:
        return None

    side = str(order.get("side") or "").upper()
    is_long = side.startswith("LONG")
    accent = GREEN if is_long else RED
    order_type = str(order.get("order_type") or ("BUY_STOP" if is_long else "SELL_STOP")).upper()

    if low <= stop <= high:
        ax.axhline(stop, color=RED, linewidth=1.15, linestyle=(0, (3, 3)), alpha=0.95, zorder=10)
        ax.text(
            0.02 + lane * 0.20, stop,
            f"SL {_fmt(stop)}",
            transform=ax.get_yaxis_transform(),
            color=RED, fontsize=6.2, weight="bold", ha="left", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=PANEL, edgecolor=RED, linewidth=0.6, alpha=0.94),
            zorder=18,
        )

    if low <= entry <= high:
        ax.axhline(entry, color=accent, linewidth=1.55, linestyle=(0, (7, 4)), alpha=1.0, zorder=11)
        ax.text(
            0.02 + lane * 0.20, entry,
            f"{order_type} {_fmt(entry)}",
            transform=ax.get_yaxis_transform(),
            color=accent, fontsize=6.8, weight="bold", ha="left", va="top",
            bbox=dict(boxstyle="round,pad=0.11", facecolor=PANEL, edgecolor=accent, linewidth=0.8, alpha=0.96),
            zorder=19,
        )

    color = GREEN if is_long else BLUE
    for idx, target in enumerate(targets, start=1):
        if not (low <= target <= high):
            continue
        rr_values = order.get("rr") or []
        rr = _n(rr_values[idx - 1]) if idx - 1 < len(rr_values) else None
        rr_text = f"  {rr:.2f}R" if rr is not None else ""
        ax.axhline(target, color=color, linewidth=0.82, linestyle=(0, (4, 4)), alpha=0.88, zorder=8)
        ax.text(
            0.70,
            target,
            f"TP{idx} {_fmt(target)}{rr_text}",
            transform=ax.get_yaxis_transform(),
            color=color, fontsize=6.0, weight="bold", ha="left", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=PANEL, edgecolor=color, linewidth=0.5, alpha=0.93),
            zorder=17,
        )

    return {
        "side": "LONG" if is_long else "SHORT",
        "order_type": order_type,
        "entry": entry,
        "stop": stop,
        "targets": targets,
        "trigger": entry,
        "pending": True,
    }


def _render_trade_setup(ax: Any, plan: dict[str, Any], low: float, high: float, candle_count: int) -> dict[str, Any] | None:
    """Backward-compatible renderer for a single primary setup."""
    execution = plan if "primary_setup" in plan else {}
    setup = execution.get("primary_setup") or {}
    if setup and setup.get("trigger") is not None:
        order = {
            "side": setup.get("side"),
            "order_type": setup.get("order_type"),
            "entry": setup.get("trigger") or setup.get("entry_reference"),
            "stop": setup.get("stop"),
            "targets": list(setup.get("targets") or [])[:4],
            "rr": list(setup.get("rr") or [])[:4],
        }
        return _render_trade_order(ax, order, low, high, candle_count, 0)

    pending = execution.get("pending_orders") or []
    if pending:
        return _render_trade_order(ax, pending[0], low, high, candle_count, 0)
    return None


def _render_pending_orders(ax: Any, plan: dict[str, Any], low: float, high: float, candle_count: int) -> list[dict[str, Any]]:
    orders = list(plan.get("pending_orders") or [])[:2]
    rendered = []
    for lane, order in enumerate(orders):
        result = _render_trade_order(ax, order, low, high, candle_count, lane)
        if result:
            rendered.append(result)
    return rendered

def _chart_oi_sd(parsed: dict[str, Any], live_sd: dict[str, Any]) -> dict[str, Any]:
    """Prefer an upstream locked OI 3SD snapshot so the chart does not jump between scrapes."""
    raw = parsed.get("raw_series") or {}
    cfg = raw.get("market_story_chart") or {}
    locked = cfg.get("oi_sd_lock") or cfg.get("oi_3sd_lock")
    if not isinstance(locked, dict):
        return live_sd
    levels = locked.get("levels") if isinstance(locked.get("levels"), dict) else locked
    low = _n(levels.get("-3SD") or levels.get("low"))
    high = _n(levels.get("+3SD") or levels.get("high"))
    if low is None or high is None or low >= high:
        return live_sd
    out = dict(live_sd)
    out["status"] = "LOCKED_3SD"
    out_levels = dict(live_sd.get("levels") or {})
    out_levels["-3SD"] = low
    out_levels["+3SD"] = high
    mean = _n(locked.get("mean")) or _n(live_sd.get("mean"))
    std = _n(locked.get("std")) or _n(live_sd.get("std"))
    if mean is None:
        mean = (low + high) / 2.0
    if std is None or std <= 0:
        std = (high - low) / 6.0
    out["mean"] = mean
    out["std"] = std
    for k, mult in (("-1SD", -1), ("+1SD", 1), ("-2SD", -2), ("+2SD", 2)):
        out_levels[k] = mean + mult * std
    out["levels"] = out_levels
    out["lock_source"] = str(locked.get("source") or "upstream_snapshot")
    return out


def _fixed_300_window(candles: list[dict[str, Any]], current: float | None) -> tuple[float, float]:
    """Legacy helper kept for older tests/consumers; live rendering uses 200 dollars."""
    highs = [_n(row.get("high")) for row in candles if _n(row.get("high")) is not None]
    lows = [_n(row.get("low")) for row in candles if _n(row.get("low")) is not None]
    if not highs or not lows:
        center = current if current is not None else 0.0
    else:
        center = (min(lows) + max(highs)) / 2.0
        if current is not None and abs(current - center) > 120.0:
            center = current
    return center - 150.0, center + 150.0


def _chart_trend_direction(parsed: dict[str, Any]) -> str:
    """Choose a deterministic range direction from the strongest available trend evidence."""
    technical = parsed.get("technical_context") or {}
    timeframes = technical.get("timeframes") or {}
    if not timeframes:
        timeframes = ((parsed.get("raw_series") or {}).get("market_state") or {}).get("technical") or {}

    def trend(tf: str) -> str:
        value = str((timeframes.get(tf) or {}).get("trend") or "").lower()
        return value if value in {"bullish", "bearish"} else "neutral"

    h4, h1, m15 = trend("h4"), trend("h1"), trend("m15")
    if h4 == h1 and h4 in {"bullish", "bearish"}:
        return h4
    if m15 in {"bullish", "bearish"}:
        return m15
    if h1 in {"bullish", "bearish"}:
        return h1
    return "neutral"


def _trend_price_window(
    current: float | None,
    trend: str,
    candles: list[dict[str, Any]] | None = None,
) -> tuple[float, float]:
    """Use the requested asymmetric live-price window.

    Uptrend:  $100 above / $50 below.
    Downtrend: $100 below / $50 above.
    Neutral/unknown: $75 each side.
    """
    center = _n(current)
    if center is None:
        closes = [_n(row.get("close")) for row in (candles or []) if _n(row.get("close")) is not None]
        center = closes[-1] if closes else 0.0

    direction = str(trend or "").lower()
    if direction == "bullish":
        return center - 50.0, center + 100.0
    if direction == "bearish":
        return center - 100.0, center + 50.0
    return center - 75.0, center + 75.0


def _fixed_price_window(candles: list[dict[str, Any]], current: float | None, total_range: float = 200.0) -> tuple[float, float]:
    """Legacy symmetric price window retained for older consumers/tests."""
    try:
        total_range = max(100.0, min(300.0, float(total_range)))
    except (TypeError, ValueError):
        total_range = 200.0
    center = current
    if center is None:
        highs = [_n(row.get("high")) for row in candles if _n(row.get("high")) is not None]
        lows = [_n(row.get("low")) for row in candles if _n(row.get("low")) is not None]
        if highs and lows:
            center = (min(lows) + max(highs)) / 2.0
        else:
            center = 0.0
    half = total_range / 2.0
    return center - half, center + half


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    """Render the reference chart: ONE timeframe only (M15) + right-side OI profile."""
    _font_setup()
    options = _chart_options(parsed)
    anchor = build_cfd_price_anchor(parsed)

    # IMPORTANT: one page = one timeframe. M15 is the market-story page.
    # M5 is execution evidence elsewhere; it must never become a subplot here.
    timeframe = "m15"
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=60)
    if len(candles) < 12:
        raise ValueError("MARKET_STORY_M15_NO_OHLC")
    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))

    walls = _walls(parsed, anchor)
    profile_all = _profile(parsed, anchor)
    oi_sd_live = _oi_weighted_sd_levels(profile_all)
    oi_sd = _chart_oi_sd(parsed, oi_sd_live)
    oi_std_cfd = oi_sd.get("std")

    chart_trend = _chart_trend_direction(parsed)
    low, high = _trend_price_window(current, chart_trend, candles)

    profile_in_window = [r for r in profile_all if low <= r["strike"] <= high]
    profile = _pick_profile_rows(
        profile_in_window or profile_all,
        current,
        max_rows=16 if options["mobile"] else 22,
    )

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = state.get("levels") or {}
    psychology = raw.get("market_psychology") or {}
    squeeze = psychology.get("squeeze") or {}
    volatility = state.get("volatility") or {}

    support = _n(levels.get("support_current"))
    resistance = _n(levels.get("resistance_current"))
    call_wall = _n(walls.get("call"))
    put_wall = _n(walls.get("put"))
    gamma_flip = _n(walls.get("gamma"))
    gamma_state = raw.get("gamma") or state.get("gamma") or {}
    wall_cluster = (
        call_wall is not None
        and put_wall is not None
        and abs(call_wall - put_wall) < 0.25
    )
    cluster = (call_wall + put_wall) / 2 if wall_cluster else None

    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))

    trade_plan = {}
    if options["show_trade"]:
        try:
            trade_plan = build_trade_execution_plan(state)
        except Exception:
            trade_plan = {}

    fig = plt.figure(
        figsize=(14, 9.5) if options["mobile"] else (18, 10.5),
        facecolor=DARK,
    )

    # Layout: price journey first, large visible Call/Put bars second,
    # compact OI positioning at the far right.
    ax = fig.add_axes([0.045, 0.105, 0.565, 0.775], facecolor=PANEL)
    bx = fig.add_axes([0.625, 0.105, 0.195, 0.775], sharey=ax, facecolor=PROFILE)
    px = fig.add_axes([0.835, 0.105, 0.120, 0.775], sharey=ax, facecolor=PROFILE)

    _draw_candles(ax, candles)
    ax.set_xlim(-1, len(candles) - 0.1)
    ax.set_ylim(low, high)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, linewidth=0.50, alpha=0.62)
    ax.grid(axis="x", color=GRID, linewidth=0.34, alpha=0.20)

    for spine in ax.spines.values():
        spine.set_color(BORDER)
        spine.set_linewidth(0.7)
    ax.spines["left"].set_visible(False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_color(BORDER)

    # Detailed price axis belongs to the main price chart so every visible
    # structural line can be read against an exact CFD price.
    ax.tick_params(
        axis="y", right=True, labelright=True, left=False, labelleft=False,
        colors=MUTED, labelsize=7.6, length=3, pad=5
    )
    try:
        from matplotlib.ticker import MultipleLocator, FormatStrFormatter
        ax.yaxis.set_major_locator(MultipleLocator(5.0))
        ax.yaxis.set_major_formatter(FormatStrFormatter("%.2f"))
    except Exception:
        pass
    ax.tick_params(axis="x", colors=MUTED, labelsize=7, length=0, pad=6)

    if options["show_sd"] and oi_sd.get("status") in {"VALID", "LOCKED_3SD"}:
        for label, level, alpha in (
            ("-3SD", oi_sd["levels"].get("-3SD"), 0.42),
            ("-2SD", oi_sd["levels"].get("-2SD"), 0.24),
            ("-1SD", oi_sd["levels"].get("-1SD"), 0.20),
            ("MEAN", oi_sd.get("mean"), 0.44),
            ("+1SD", oi_sd["levels"].get("+1SD"), 0.20),
            ("+2SD", oi_sd["levels"].get("+2SD"), 0.24),
            ("+3SD", oi_sd["levels"].get("+3SD"), 0.42),
        ):
            if level is not None and low <= level <= high:
                color = PINK if "SD" in label else CYAN
                ax.axhline(
                    level, color=color, linewidth=0.48 if "SD" in label else 0.72,
                    alpha=alpha, linestyle=(0, (4, 5)) if "SD" in label else (0, (2, 3)), zorder=1,
                )
                ax.text(
                    0.58, level, f"{label} {_fmt(level)}",
                    transform=ax.get_yaxis_transform(), color=color, fontsize=5.8, weight="bold",
                    ha="right", va="bottom",
                    bbox=dict(boxstyle="round,pad=0.08", facecolor=DARK, edgecolor=color, linewidth=0.35, alpha=0.86),
                    zorder=18,
                )

    _draw_gamma_blocks(ax, gamma_state, low, high)

    if gamma_flip is not None and low <= gamma_flip <= high:
        ax.axhline(gamma_flip, color=ORANGE, linewidth=1.15, alpha=0.92, zorder=2)
        ax.text(
            0.72, gamma_flip, f"GAMMA FLIP  {_fmt(gamma_flip)}",
            transform=ax.get_yaxis_transform(), color=ORANGE, fontsize=6.2, weight="bold",
            ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor=ORANGE, linewidth=0.7, alpha=0.94),
            zorder=18,
        )

    for label, level, color, va in (
        ("CALL WALL", call_wall, BLUE, "bottom"),
        ("PUT WALL", put_wall, GOLD, "top"),
    ):
        if level is not None and low <= level <= high:
            ax.axhline(level, color=color, linewidth=1.25, alpha=0.95, zorder=3)
            wall_x = 0.78 if label == "CALL WALL" else 0.985
            ax.text(
                wall_x, level, f"{label}  {_fmt(level)}",
                transform=ax.get_yaxis_transform(), color=color, fontsize=6.25, weight="bold",
                ha="right", va=va,
                bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK, edgecolor=color, linewidth=0.55, alpha=0.94),
                zorder=18,
            )
    if wall_cluster and cluster is not None and low <= cluster <= high:
        ax.axhline(cluster, color=GOLD, linewidth=0.45, alpha=0.35, zorder=2)

    for label, level, color in (("SUP", support, GOLD), ("RES", resistance, BLUE)):
        if level is not None and low <= level <= high:
            ax.axhline(level, color=color, linewidth=0.60, linestyle=(0, (2, 4)), alpha=0.55, zorder=1)
            ax.text(
                0.90, level, f"{label} {_fmt(level)}",
                transform=ax.get_yaxis_transform(), color=color, fontsize=5.2, ha="right", va="bottom",
                bbox=dict(boxstyle="round,pad=0.07", facecolor=DARK, edgecolor=color, linewidth=0.3, alpha=0.78),
                zorder=17,
            )

    for level in _profile_level_candidates(profile_all, current, "call"):
        if call_wall is None or abs(level - call_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=BLUE, linewidth=0.38, alpha=0.18, zorder=1)
    for level in _profile_level_candidates(profile_all, current, "put"):
        if put_wall is None or abs(level - put_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=GOLD, linewidth=0.38, alpha=0.16, zorder=1)

    if current is not None and low <= current <= high:
        ax.axhline(current, color=GREEN, linewidth=1.05, alpha=0.95, zorder=7)
        ax.text(
            0.985, current, f"LIVE {_fmt(current)}",
            transform=ax.get_yaxis_transform(), color=DARK, fontsize=7.2, weight="bold",
            ha="right", va="center",
            bbox=dict(boxstyle="round,pad=0.12", facecolor=GREEN, edgecolor=GREEN, linewidth=0.7),
            zorder=15,
        )

    for event in (psychology.get("wall_events") or [])[-6:]:
        idx = _event_index(candles, event.get("time"))
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue
        reaction = str(event.get("reaction") or "").upper()
        if reaction in {"ACCEPT_UP", "CROSS_UP"}:
            marker, color = "^", GREEN
        elif reaction in {"ACCEPT_DOWN", "CROSS_DOWN"}:
            marker, color = "v", GREEN
        elif reaction in {"REJECT_UP", "REJECT_DOWN"}:
            marker, color = "x", RED
        else:
            marker, color = "o", GOLD
        kwargs = {"s": 34, "marker": marker, "color": color, "zorder": 14}
        if marker != "x":
            kwargs.update({"edgecolors": DARK, "linewidths": 0.45})
        ax.scatter(idx, level, **kwargs)

    for event in (psychology.get("structure_events") or [])[-8:]:
        label = str(event.get("event") or "").upper()
        if label not in {"BOS", "CHOCH", "LIQUIDITY_SWEEP", "SWEEP"}:
            continue
        idx = _event_index(candles, event.get("time"))
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue
        ax.scatter(idx, level, s=22, marker="D", color=CYAN, edgecolors=DARK, linewidths=0.35, zorder=13)
        ax.annotate(
            label.replace("_", " "), (idx, level), xytext=(0, -9), textcoords="offset points",
            color=CYAN, fontsize=5.2, weight="bold", ha="center", va="top", zorder=13,
        )

    tick_idx = sorted(set([
        0, max(0, len(candles)//6), max(0, 2*len(candles)//6),
        max(0, 3*len(candles)//6), max(0, 4*len(candles)//6),
        max(0, 5*len(candles)//6), len(candles)-1
    ]))
    for i in tick_idx:
        stamp = str(candles[i].get("datetime") or "")
        label = stamp[5:16].replace("T", " ") if len(stamp) >= 16 else stamp
        ax.text(i, low, label, color=MUTED, fontsize=6.0, ha="center", va="top")

    rendered_trades = []
    if options["show_trade"]:
        try:
            rendered_trades = _render_pending_orders(ax, trade_plan, low, high, len(candles))
            if not rendered_trades:
                legacy = _render_trade_setup(ax, trade_plan, low, high, len(candles))
                if legacy:
                    rendered_trades = [legacy]
        except Exception:
            rendered_trades = []

    profile_in_window = [r for r in profile_all if low <= r["strike"] <= high]
    profile = _pick_profile_rows(profile_in_window or profile_all, current, max_rows=32 if options["mobile"] else 34)
    strikes = sorted(float(r["strike"]) for r in profile)
    min_step = min([b-a for a,b in zip(strikes, strikes[1:]) if b > a] or [5.0])
    bar_h = min(max(min_step*0.34, 0.46), (high-low)/max(len(profile),1)*0.72)
    max_oi = max(
        max((r.get("call") or 0.0) for r in profile),
        max((r.get("put") or 0.0) for r in profile),
        1.0,
    )

    # ── Call/Put OI bars: wide, readable, centered on exact strikes ────────
    bx.set_xlim(-1.08, 1.08)
    bx.set_ylim(low, high)
    bx.set_axisbelow(True)
    bx.grid(axis="y", color=GRID, linewidth=0.42, alpha=0.34)
    bx.grid(axis="x", visible=False)
    for spine in bx.spines.values():
        spine.set_color(BORDER)
        spine.set_linewidth(0.7)
    bx.spines["left"].set_visible(False)
    bx.spines["top"].set_visible(False)
    bx.spines["right"].set_visible(False)
    bx.tick_params(axis="y", left=False, labelleft=False)
    bx.tick_params(axis="x", bottom=False, top=True, labeltop=True, colors=MUTED, labelsize=5.8, length=0, pad=4)
    bx.set_xticks([-0.62, 0.0, 0.62])
    bx.set_xticklabels(["PUT OI", "STRIKE", "CALL OI"])
    bx.axvline(0.0, color=BORDER, linewidth=0.70, alpha=0.95)

    # ── Far-right compact positioning table ───────────────────────────────
    px.set_xlim(0, 1)
    px.set_ylim(low, high)
    px.set_axisbelow(True)
    px.grid(axis="y", color=GRID, linewidth=0.32, alpha=0.22)
    px.grid(axis="x", visible=False)
    for spine in px.spines.values():
        spine.set_color(BORDER)
        spine.set_linewidth(0.7)
    px.spines["left"].set_visible(False)
    px.spines["top"].set_visible(False)
    px.tick_params(
        axis="y", right=True, labelright=True, left=False, labelleft=False,
        colors=MUTED, labelsize=6.2, length=2.5, pad=3
    )
    px.tick_params(axis="x", bottom=False, labelbottom=False, length=0)

    try:
        from matplotlib.ticker import MultipleLocator, FormatStrFormatter
        px.yaxis.set_major_locator(MultipleLocator(5.0))
        px.yaxis.set_major_formatter(FormatStrFormatter("%.2f"))
    except Exception:
        pass

    px.text(0.02, high, "OI POSITIONING", color=TEXT, fontsize=6.4, weight="bold", ha="left", va="bottom")
    px.text(
        0.02, high - (high-low)*0.034,
        "C OI  ΔC   STRIKE   P OI  ΔP",
        color=MUTED, fontsize=5.0, weight="bold", ha="left", va="top"
    )

    max_put = max((float(row.get("put") or 0.0) for row in profile), default=1.0) or 1.0
    max_call = max((float(row.get("call") or 0.0) for row in profile), default=1.0) or 1.0

    for row in profile:
        y = float(row["strike"])
        call = float(row.get("call") or 0.0)
        put = float(row.get("put") or 0.0)
        cdelta = _n(row.get("call_change"))
        pdelta = _n(row.get("put_change"))
        is_live = current is not None and abs(y-current) <= min_step*0.52
        is_wall = (
            (call_wall is not None and abs(y-call_wall) <= min_step*0.52)
            or (put_wall is not None and abs(y-put_wall) <= min_step*0.52)
        )

        if is_live:
            bx.axhspan(y-bar_h*0.92, y+bar_h*0.92, color=GREEN, alpha=0.08, zorder=0)
            px.axhspan(y-bar_h*0.92, y+bar_h*0.92, color=GREEN, alpha=0.07, zorder=0)
        elif is_wall:
            bx.axhspan(y-bar_h*0.92, y+bar_h*0.92, color=GOLD, alpha=0.055, zorder=0)
            px.axhspan(y-bar_h*0.92, y+bar_h*0.92, color=GOLD, alpha=0.045, zorder=0)

        put_width = 0.84 * (put / max_put)
        call_width = 0.84 * (call / max_call)

        if options["show_oi"] and put_width > 0:
            bx.add_patch(
                Rectangle(
                    (-0.94, y-bar_h*0.40), put_width, bar_h*0.80,
                    facecolor=GOLD, edgecolor="none", alpha=0.92, zorder=3
                )
            )
        if options["show_oi"] and call_width > 0:
            bx.add_patch(
                Rectangle(
                    (0.10, y-bar_h*0.40), call_width, bar_h*0.80,
                    facecolor=BLUE, edgecolor="none", alpha=0.92, zorder=3
                )
            )

        # Strike stays visually centered between the two bars.
        bx.text(
            0.0, y, f"{y:,.2f}", color=TEXT if not is_live else DARK,
            fontsize=5.7 if is_live else 5.0, weight="bold", ha="center", va="center", zorder=8,
            bbox=dict(
                boxstyle="round,pad=0.08",
                facecolor=GREEN if is_live else PROFILE,
                edgecolor=GREEN if is_live else BORDER,
                linewidth=0.4,
                alpha=0.95 if is_live else 0.72,
            ),
        )

        # Numeric positioning remains at the far right, intentionally separate
        # from the visual OI bars.
        px.text(0.01, y, f"{call:,.0f}", color=BLUE, fontsize=4.75, weight="bold", ha="left", va="center", zorder=6)
        px.text(0.28, y, _fmt_delta(cdelta), color=GREEN if (cdelta or 0) >= 0 else RED, fontsize=4.55, weight="bold", ha="left", va="center", zorder=6)
        px.text(0.50, y, f"{y:,.2f}", color=TEXT, fontsize=4.75, weight="bold", ha="center", va="center", zorder=8)
        px.text(0.69, y, f"{put:,.0f}", color=GOLD, fontsize=4.75, weight="bold", ha="left", va="center", zorder=6)
        px.text(0.99, y, _fmt_delta(pdelta), color=GREEN if (pdelta or 0) >= 0 else RED, fontsize=4.55, weight="bold", ha="right", va="center", zorder=6)

    if options["show_sd"] and oi_sd.get("status") in {"VALID", "LOCKED_3SD"}:
        sd_levels = [
            ("-3SD", oi_sd["levels"].get("-3SD"), PINK, (0, (5, 5))),
            ("-2SD", oi_sd["levels"].get("-2SD"), PINK, (0, (3, 5))),
            ("-1SD", oi_sd["levels"].get("-1SD"), PINK, (0, (2, 5))),
            ("MEAN", oi_sd.get("mean"), CYAN, (0, (2, 3))),
            ("+1SD", oi_sd["levels"].get("+1SD"), PINK, (0, (2, 5))),
            ("+2SD", oi_sd["levels"].get("+2SD"), PINK, (0, (3, 5))),
            ("+3SD", oi_sd["levels"].get("+3SD"), PINK, (0, (5, 5))),
        ]
        for label, level, color, dash in sd_levels:
            if level is None or not (low <= level <= high):
                continue
            bx.axhline(
                level, color=color,
                linewidth=0.95 if label in {"MEAN", "-3SD", "+3SD"} else 0.50,
                alpha=0.78 if label in {"MEAN", "-3SD", "+3SD"} else 0.34,
                linestyle=dash, zorder=1
            )
            px.axhline(
                level, color=color,
                linewidth=0.72 if label in {"MEAN", "-3SD", "+3SD"} else 0.40,
                alpha=0.70 if label in {"MEAN", "-3SD", "+3SD"} else 0.28,
                linestyle=dash, zorder=1
            )
            px.text(
                0.02, level, f"{label} {_fmt(level)}",
                color=color, fontsize=4.65, weight="bold",
                ha="left", va="bottom",
                bbox=dict(boxstyle="round,pad=0.07", facecolor=PROFILE, edgecolor=color, linewidth=0.35, alpha=0.88)
            )

    if current is not None and low <= current <= high:
        bx.axhline(current, color=GREEN, linewidth=1.0, alpha=0.95, zorder=6)
        px.axhline(current, color=GREEN, linewidth=0.90, alpha=0.90, zorder=6)

    # Compact footer labels stay aligned with the visual columns.
    fig.text(
        0.045, 0.035,
        f"CFD {_fmt(current)} • TREND {chart_trend.upper()} • RANGE {_fmt(high-low,0)}$ • M15 {len(candles)}",
        color=MUTED, fontsize=6.1, va="bottom"
    )
    fig.text(
        0.625, 0.062,
        "PUT OI  ←  STRIKE  →  CALL OI",
        color=MUTED, fontsize=5.2, ha="left", va="bottom"
    )
    fig.text(
        0.835, 0.062,
        "C OI / ΔC • STRIKE • P OI / ΔP",
        color=MUTED, fontsize=4.95, ha="left", va="bottom"
    )

    # Main footer for the image geometry.
    fig.text(0.045, 0.035,
             f"CFD {_fmt(current)} • TREND {chart_trend.upper()} • RANGE {_fmt(high-low,0)}$ • M15 {len(candles)}",
             color=MUTED, fontsize=6.1, va="bottom")
    fig.text(0.640, 0.062,
             "PUT OI  ← bars →  CALL OI     •     OI POSITIONING → far right",
             color=MUTED, fontsize=5.2, ha="left", va="bottom")
    fig.text(0.795, 0.062,
             "CALL OI / ΔCALL   STRIKE   PUT OI / ΔPUT • MEAN ±1/2/3SD",
             color=MUTED, fontsize=5.0, ha="left", va="bottom")

    # Compact header: M15 only. Do not imply a second timeframe exists in this image.
    fig.text(0.045, 0.965, "XAUUSD MARKET STORY", color=TEXT, fontsize=15 if options["mobile"] else 18, weight="bold", va="top")
    fig.text(0.045, 0.944, f"M15 • {chart_trend.upper()} RANGE", color=GREEN, fontsize=7.0, weight="bold", va="top")
    fig.text(0.210, 0.965, "PRICE + OPTIONS MAP", color=MUTED, fontsize=7.2, weight="bold", va="top")

    metrics = (
        ("PRICE", _fmt(current), GREEN),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("OI 3SD", f"{_fmt(oi_sd.get('levels', {}).get('-3SD'), 1)} / {_fmt(oi_sd.get('levels', {}).get('+3SD'), 1)}" if oi_sd.get("levels", {}).get("-3SD") is not None and oi_sd.get("levels", {}).get("+3SD") is not None else "—", PINK),
        ("IV", f"{iv:.2f}%" if iv is not None else "—", GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    )
    x = 0.32
    for label, value, color in metrics:
        fig.text(x, 0.965, label, color=MUTED, fontsize=5.8, weight="bold", va="top")
        fig.text(x, 0.941, value, color=color, fontsize=10.6, weight="bold", va="top")
        x += 0.085

    state_label = str(psychology.get("state") or "OBSERVE").replace("_", " ")
    squeeze_label = str(squeeze.get("status") or "NOT_CONFIRMED").replace("_", " ")
    fig.text(0.955, 0.965, f"STATE {state_label} • SQUEEZE {squeeze_label}", color=MUTED, fontsize=6.2, weight="bold", ha="right", va="top")

    if rendered_trades:
        cards = []
        for item in rendered_trades[:2]:
            cards.append(f"{item['order_type']} {_fmt(item['entry'])} • SL {_fmt(item['stop'])}")
        plan_text = " | ".join(cards)
        fig.text(
            0.955, 0.900, plan_text,
            color=TEXT,
            fontsize=6.5, weight="bold", ha="right", va="top",
            bbox=dict(boxstyle="round,pad=0.18", facecolor=PANEL, edgecolor=BORDER, linewidth=0.7),
        )

    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "").replace("T"," ").replace("Z","")
    if "+" in observed:
        observed = observed.split("+")[0]
    fig.text(0.955, 0.941, f"{observed[:16]} ICT" if observed else "—", color=MUTED, fontsize=6.2, ha="right", va="top")

    out = BytesIO()
    fig.savefig(
        out,
        format="png",
        dpi=165 if options["mobile"] else 170,
        facecolor=DARK,
        bbox_inches="tight",
        pad_inches=0.025,
    )
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_market_story_chart"]
