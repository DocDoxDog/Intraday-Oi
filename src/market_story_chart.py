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
from datetime import datetime, timedelta, timezone
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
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
PANEL = "#0c1712"
PROFILE = "#101c16"
GRID = "#25352d"
BORDER = "#415247"
TEXT = "#f8faf9"
MUTED = "#b0bbb4"
GREEN = "#69f15f"
RED = "#ff6666"
BLUE = "#5aa8ff"
GOLD = "#ffd166"
PURPLE = "#bd8cff"
PINK = "#ff6eae"
CYAN = "#62dcf5"
ORANGE = "#ff9a52"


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


# Right-side OI ladder geometry (fractions of the full chart width).
CANDLE_ZONE = 0.62      # candles + their labels live in the left 62%
BAR_RIGHT = 0.992       # OI bars anchor to the right edge
BAR_MAX_W = 0.46        # longest OI bar = 46% of chart width
LABEL_GAP = 0.006


def _pill(ax: Any, x: float, y: float, text: str, color: str, *, size: float = 7.4, z: float = 12) -> None:
    ax.text(
        x, y, text, transform=ax.get_yaxis_transform(), color=color, fontsize=size,
        weight="bold", ha="center", va="center", zorder=z,
        bbox=dict(boxstyle="round,pad=0.28,rounding_size=0.5", facecolor=DARK,
                  edgecolor=color, linewidth=1.0),
    )


def _row_label(ax: Any, fig: Any, x_right: float, y: float,
               parts: list[tuple[str, str]], *, size: float = 7.8) -> None:
    """Draw 'C 244 +84 P 0' with per-part colours, right-aligned at x_right."""
    renderer = fig.canvas.get_renderer()
    stroke = [pe.withStroke(linewidth=2.8, foreground=DARK, alpha=0.95)]
    trans = ax.get_yaxis_transform()
    ax_w = ax.bbox.width
    x = x_right
    for text, color in reversed(parts):
        t = ax.text(x, y, text, transform=trans, color=color, fontsize=size, weight="bold",
                    ha="right", va="center", zorder=9, path_effects=stroke, clip_on=False)
        x -= t.get_window_extent(renderer).width / ax_w + 0.0045


def _label_y(level: float, low: float, high: float, margin_ratio: float = 0.014) -> float:
    """Keep data-space labels inside the plot even when a level sits on a boundary."""
    span = max(high - low, 1.0)
    margin = span * margin_ratio
    return min(max(level, low + margin), high - margin)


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
    width = 0.72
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
                linewidth=0.55,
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





def _oi_wall_candidates(
    profile: list[dict[str, float | None]],
    current: float | None,
    side: str,
    *,
    limit: int = 5,
) -> list[float]:
    """Find multiple meaningful OI concentration walls."""
    if current is None or not profile:
        return []
    key = "call" if side == "call" else "put"
    rows = [
        r for r in profile
        if ((float(r.get("strike") or 0.0) > current) if side == "call"
            else (float(r.get("strike") or 0.0) < current))
        and (float(r.get(key) or 0.0) > 0)
    ]
    if not rows:
        return []
    values = sorted(float(r.get(key) or 0.0) for r in rows)
    q75 = values[max(0, int(len(values) * 0.75) - 1)]
    max_value = max(values)
    threshold = max(q75, max_value * 0.45)
    by_strike = {round(float(r["strike"]), 4): r for r in rows}
    strikes = sorted(by_strike)
    candidates: list[tuple[float, float]] = []
    for idx, strike in enumerate(strikes):
        value = float(by_strike[strike].get(key) or 0.0)
        if value < threshold:
            continue
        neighbors = []
        if idx > 0:
            neighbors.append(float(by_strike[strikes[idx - 1]].get(key) or 0.0))
        if idx + 1 < len(strikes):
            neighbors.append(float(by_strike[strikes[idx + 1]].get(key) or 0.0))
        if neighbors and value < max(neighbors) * 0.90:
            continue
        candidates.append((strike, value))
    for row in sorted(rows, key=lambda r: float(r.get(key) or 0.0), reverse=True)[:2]:
        candidates.append((float(row["strike"]), float(row.get(key) or 0.0)))
    candidates.sort(key=lambda item: (-item[1], abs(item[0] - current)))
    out: list[float] = []
    for strike, _value in candidates:
        if any(abs(strike - existing) < 0.5 for existing in out):
            continue
        out.append(strike)
        if len(out) >= limit:
            break
    return sorted(out)


def _gamma_concentration_fallback(
    gamma: dict[str, Any],
    low: float,
    high: float,
    *,
    positive: bool,
    limit: int = 4,
    anchor: dict[str, Any] | None = None,
) -> list[dict[str, float]]:
    """Derive visible +/- gamma concentrations when upstream zones are absent."""
    out = []
    for row in gamma.get("rows") or []:
        if not isinstance(row, dict):
            continue
        level = _n(row.get("strike_cfd"))
        if level is None and anchor is not None:
            level = futures_to_cfd(row.get("strike"), anchor)
        if level is None:
            # Unitless fallback for tests/legacy callers whose strike is already
            # in the chart's price space. Production callers pass the anchor.
            level = _n(row.get("strike"))
        value = _n(row.get("net_gex"))
        if level is None or value is None or not (low <= level <= high):
            continue
        if positive and value <= 0:
            continue
        if not positive and value >= 0:
            continue
        out.append({"strike_cfd": level, "aggregate_gex": value})
    out.sort(key=lambda r: abs(float(r["aggregate_gex"])), reverse=True)
    return out[:limit]


def _draw_gamma_blocks(ax: Any, gamma: dict[str, Any], low: float, high: float) -> None:
    """Show positive and negative gamma concentrations with bounded labels."""
    blocks = [
        ("+GAMMA BLOCK", gamma.get("positive_concentrations") or [], GREEN),
        ("-GAMMA BLOCK", gamma.get("negative_concentrations") or [], RED),
    ]
    for label, rows, color in blocks:
        valid = []
        for row in rows:
            level = _n(row.get("strike_cfd"))
            value = _n(row.get("aggregate_gex"))
            if level is not None and value is not None and low <= level <= high:
                valid.append((level, abs(value)))
        valid.sort(key=lambda item: item[1], reverse=True)
        for idx, (level, _value) in enumerate(valid[:4]):
            half = 3.0
            if idx + 1 < len(valid):
                half = min(7.0, max(2.5, abs(valid[idx + 1][0] - level) * 0.30))
            ax.axhspan(max(low, level-half), min(high, level+half),
                       color=color, alpha=0.085, zorder=0.4)
            ax.text(
                0.03 if label.startswith("+") else 0.19, _label_y(level, low, high),
                f"{label}  {_fmt(level)}",
                transform=ax.get_yaxis_transform(), color=color,
                fontsize=5.7, weight="bold", ha="left", va="center",
                clip_on=True,
                bbox=dict(boxstyle="round,pad=0.10", facecolor=PANEL,
                          edgecolor=color, linewidth=0.55, alpha=0.92),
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


REWARD = "#2bbfa4"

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
        risk_distance = abs(entry - stop)
        ax.text(
            0.02 + lane * 0.20, stop,
            f"SL {_fmt(stop)} ({risk_distance:.1f})",
            transform=ax.get_yaxis_transform(),
            color=RED, fontsize=6.8, weight="bold", ha="left", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=PANEL, edgecolor=RED, linewidth=0.6, alpha=0.94),
            zorder=18,
        )

    if low <= entry <= high:
        ax.axhline(entry, color=accent, linewidth=1.55, linestyle=(0, (7, 4)), alpha=1.0, zorder=11)
        role = "PRIMARY" if str(order.get("role") or "").upper().startswith("PRIMARY") else "ALT" if str(order.get("role") or "").upper().startswith("ALT") else ""
        side_label = "LONG" if is_long else "SHORT"
        if role:
            ax.text(
                0.02 + lane * 0.20, _label_y(entry, low, high),
                f"{role} {side_label}",
                transform=ax.get_yaxis_transform(),
                color=accent, fontsize=5.8, weight="bold", ha="left", va="bottom",
                bbox=dict(boxstyle="round,pad=0.08", facecolor=PANEL, edgecolor=accent, linewidth=0.45, alpha=0.94),
                zorder=19,
            )
        ax.text(
            0.02 + lane * 0.20, _label_y(entry, low, high) - (0.018 if role else 0.0),
            f"{order_type.replace('_', ' ')} {_fmt(entry)}",
            transform=ax.get_yaxis_transform(),
            color=accent, fontsize=6.8, weight="bold", ha="left", va="top",
            bbox=dict(boxstyle="round,pad=0.11", facecolor=PANEL, edgecolor=accent, linewidth=0.8, alpha=0.96),
            zorder=19,
        )

    target_color = GREEN if is_long else RED
    target_x = max(0.26, 0.70 - lane * 0.20)
    for idx, target in enumerate(targets, start=1):
        if not (low <= target <= high):
            continue
        rr_values = order.get("rr") or []
        rr = _n(rr_values[idx - 1]) if idx - 1 < len(rr_values) else None
        rr_text = (f"  {rr:.1f}R" if rr is not None and rr >= 5 and float(rr).is_integer() else f"  {rr:.2f}R" if rr is not None else "")
        ax.axhline(target, color=target_color, linewidth=0.82, linestyle=(0, (4, 4)), alpha=0.88, zorder=8)
        ax.text(
            target_x,
            _label_y(target, low, high),
            f"TP{idx} {_fmt(target)}{rr_text}",
            transform=ax.get_yaxis_transform(),
            color=target_color, fontsize=6.0, weight="bold", ha="left", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=PANEL, edgecolor=target_color, linewidth=0.5, alpha=0.93),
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

    expected_lower = _n(locked.get("expected_range_lower"))
    expected_upper = _n(locked.get("expected_range_upper"))
    direction = str(locked.get("direction") or "").upper()

    # Backward-compatible fallback for older locks: skew the 1SD window
    # from the deterministic structural trend without exposing model jargon.
    if expected_lower is None or expected_upper is None:
        state = raw.get("market_state") or {}
        decision = state.get("decision") or state.get("decision_framework") or {}
        structural = str(
            decision.get("structural_bias")
            or decision.get("bias")
            or ""
        ).upper()
        technical = parsed.get("technical_context") or {}
        timeframes = technical.get("timeframes") or {}
        h1 = str((timeframes.get("h1") or {}).get("trend") or "").upper()
        h4 = str((timeframes.get("h4") or {}).get("trend") or "").upper()
        direction = structural if structural in {"BULLISH", "BEARISH"} else (
            h1 if h1 in {"BULLISH", "BEARISH"} else h4
        )
        if direction == "BULLISH":
            lower_span, upper_span = 0.80 * std, 1.20 * std
        elif direction == "BEARISH":
            lower_span, upper_span = 1.20 * std, 0.80 * std
        else:
            lower_span = upper_span = std
        expected_lower = mean - lower_span
        expected_upper = mean + upper_span

    if expected_lower is not None and expected_upper is not None:
        out_levels["-1SD"] = expected_lower
        out_levels["+1SD"] = expected_upper
        out["expected_range_lower"] = expected_lower
        out["expected_range_upper"] = expected_upper
        out["direction"] = direction or "NEUTRAL"

    for k, mult in (("-2SD", -2), ("+2SD", 2)):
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
    """Asymmetric live-centered viewport with a hard M15 >=155 floor."""
    center = _n(current)
    if center is None:
        closes = [_n(row.get("close")) for row in (candles or []) if _n(row.get("close")) is not None]
        center = closes[-1] if closes else 0.0
    direction = str(trend or "").lower()
    minimum = 155.0
    if direction == "bullish":
        down, up = 0.40, 0.60
    elif direction == "bearish":
        down, up = 0.60, 0.40
    else:
        down = up = 0.50
    return center - minimum * down, center + minimum * up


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


def _profile_rows_for_chart(
    profile_all: list[dict[str, float | None]],
    low: float,
    high: float,
) -> list[dict[str, float | None]]:
    """Keep every populated strike inside the visible price window."""
    return sorted(
        [
            row for row in profile_all
            if low <= float(row.get("strike") or 0.0) <= high
            and ((row.get("call") or 0.0) > 0 or (row.get("put") or 0.0) > 0)
        ],
        key=lambda row: float(row["strike"]),
    )


def _oi_profile_font_sizes(row_count: int) -> tuple[float, float]:
    if row_count <= 28:
        return 5.4, 5.8
    if row_count <= 42:
        return 4.9, 5.3
    if row_count <= 60:
        return 4.4, 4.9
    return 4.0, 4.5


def _h1_price_window(candles: list[dict[str, Any]], current: float | None, trend: str = "neutral") -> tuple[float, float]:
    """H1 context window with a hard >=210 price span."""
    if not candles:
        center = current if current is not None else 0.0
        return center - 150.0, center + 150.0
    highs = [_n(row.get("high")) for row in candles if _n(row.get("high")) is not None]
    lows = [_n(row.get("low")) for row in candles if _n(row.get("low")) is not None]
    observed_low = min(lows) if lows else (current if current is not None else 0.0)
    observed_high = max(highs) if highs else (current if current is not None else 0.0)
    center = current if current is not None else (observed_low + observed_high) / 2.0
    span = observed_high - observed_low
    if span >= 300.0:
        return center - 150.0, center + 150.0
    target = min(300.0, max(210.0, span))
    if trend == "bullish":
        low = min(observed_low, center - target / 3.0)
        high = low + target
    elif trend == "bearish":
        high = max(observed_high, center + target / 3.0)
        low = high - target
    else:
        low = center - target / 2.0
        high = center + target / 2.0
    if low > observed_low:
        low = observed_low
        high = low + target
    if high < observed_high:
        high = observed_high
        low = high - target
    if high - low > 300.0:
        center = (low + high) / 2.0
        low, high = center - 150.0, center + 150.0
    return low, high


def _has_live_market_bar(parsed: dict[str, Any], timeframe: str, candles: list[dict[str, Any]]) -> bool:
    """Allow a live-price overlay only when both quote and latest bar are fresh.

    Closed-session charts remain useful: they show the provider's last real bar
    without repainting it with a stale or basis-derived current price.
    """
    if not candles:
        return False
    raw = parsed.get("raw_series") or {}
    snapshot = parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot") or {}
    if str(snapshot.get("quality_status") or "").upper() != "FRESH":
        return False

    observed_raw = parsed.get("observed_at") or parsed.get("retrieved_at") or snapshot.get("received_at")
    bar_raw = candles[-1].get("datetime") or candles[-1].get("time")
    try:
        observed = datetime.fromisoformat(str(observed_raw).replace("Z", "+00:00"))
        bar_time = datetime.fromisoformat(str(bar_raw).replace("Z", "+00:00"))
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        if bar_time.tzinfo is None:
            bar_time = bar_time.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False

    age_seconds = (observed.astimezone(timezone.utc) - bar_time.astimezone(timezone.utc)).total_seconds()
    max_lag = 45 * 60 if timeframe.lower() == "m15" else 135 * 60
    if age_seconds < -60 or age_seconds > max_lag:
        return False

    local = observed.astimezone(timezone.utc) + timedelta(hours=7)
    weekday = local.weekday()
    minutes = local.hour * 60 + local.minute
    daily_break = 4 * 60 <= minutes < 5 * 60
    weekend_closed = (
        (weekday == 5 and minutes >= 4 * 60)
        or weekday == 6
        or (weekday == 0 and minutes < 5 * 60)
    )
    return not (daily_break or weekend_closed)


def render_market_story_chart(parsed: dict[str, Any], timeframe: str = "m15") -> bytes:
    """Render one price journey with a reference-style OI map on the right."""
    timeframe = str(timeframe or "m15").lower()
    if timeframe not in {"m15", "h1"}:
        raise ValueError("UNSUPPORTED_TIMEFRAME")
    _font_setup()
    options = _chart_options(parsed)
    anchor = build_cfd_price_anchor(parsed)

    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=115)
    if len(candles) < 12:
        raise ValueError("MARKET_STORY_H1_NO_OHLC" if timeframe == "h1" else "MARKET_STORY_M15_NO_OHLC")

    live_bar = _has_live_market_bar(parsed, timeframe, candles)
    source_close = _n(candles[-1].get("close")) if candles else None
    current = (
        _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
        if live_bar else source_close
    )
    # Never rewrite a historical candle during the weekend, maintenance break,
    # or stale-feed condition. Only an independently fresh quote + recent bar
    # may receive a live-price overlay.
    if live_bar and candles and current is not None:
        candles[-1]["close"] = current
        candles[-1]["high"] = max(float(candles[-1]["high"]), current)
        candles[-1]["low"] = min(float(candles[-1]["low"]), current)
    walls = _walls(parsed, anchor)
    profile_all = _profile(parsed, anchor)
    oi_sd = _chart_oi_sd(parsed, _oi_weighted_sd_levels(profile_all))

    # Contractual range: uptrend +100/-50, downtrend -100/+50, neutral ±75.
    chart_trend = _chart_trend_direction(parsed)
    low, high = (_h1_price_window(candles, current, chart_trend) if timeframe == "h1" else _trend_price_window(current, chart_trend, candles))
    profile = _profile_rows_for_chart(profile_all, low, high)
    if not profile:
        profile = sorted(
            [r for r in profile_all if (r.get("call") or 0.0) > 0 or (r.get("put") or 0.0) > 0],
            key=lambda r: float(r["strike"]),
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
    call_walls = _oi_wall_candidates(profile_all, current, "call", limit=5)
    put_walls = _oi_wall_candidates(profile_all, current, "put", limit=5)
    if call_wall is not None and current is not None and call_wall > current:
        call_walls = sorted({round(call_wall, 4), *[round(x, 4) for x in call_walls]})
    if put_wall is not None and current is not None and put_wall < current:
        put_walls = sorted({round(put_wall, 4), *[round(x, 4) for x in put_walls]})
    gamma_state = raw.get("gamma") or state.get("gamma") or {}
    if not gamma_state.get("positive_concentrations") or not gamma_state.get("negative_concentrations"):
        gamma_state = dict(gamma_state)
        gamma_state["positive_concentrations"] = gamma_state.get("positive_concentrations") or _gamma_concentration_fallback(
            raw.get("gex") or {}, low, high, positive=True, limit=4, anchor=anchor
        )
        gamma_state["negative_concentrations"] = gamma_state.get("negative_concentrations") or _gamma_concentration_fallback(
            raw.get("gex") or {}, low, high, positive=False, limit=4, anchor=anchor
        )
    wall_cluster = (
        call_wall is not None and put_wall is not None
        and abs(call_wall - put_wall) < 0.25
    )
    cluster = (call_wall + put_wall) / 2 if wall_cluster else None

    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff"))
    futures = _n(parsed.get("future_price"))
    dte = _n(parsed.get("dte"))

    trade_plan: dict[str, Any] = {}
    if options["show_trade"]:
        # Presentation must consume the same execution plan delivered to
        # Telegram/Discord. Direct chart callers retain the deterministic
        # builder only as a backward-compatible test fallback.
        trade_plan = raw.get("canonical_execution_plan") or {}
        if not trade_plan:
            try:
                trade_plan = build_trade_execution_plan(state)
            except Exception:
                trade_plan = {}

    fig = plt.figure(
        figsize=(18, 10.5) if not options["mobile"] else (14, 9.5),
        facecolor=DARK,
    )

    # Price journey + one integrated OI profile. The profile shares the exact
    # CFD price axis with the candles; there is no separate OI table panel.
    ax = fig.add_axes([0.035, 0.105, 0.610, 0.775], facecolor=PANEL)
    bx = fig.add_axes([0.650, 0.105, 0.315, 0.775], sharey=ax, facecolor=PROFILE)

    _draw_candles(ax, candles)
    ax.set_xlim(-1, len(candles) - 0.1)
    ax.set_ylim(low, high)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, linewidth=0.48, alpha=0.48)
    ax.grid(axis="x", color=GRID, linewidth=0.32, alpha=0.12)
    for spine in ax.spines.values():
        spine.set_color(BORDER)
        spine.set_linewidth(0.7)
    ax.spines["top"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.spines["right"].set_color(BORDER)

    ax.tick_params(
        axis="y", left=True, labelleft=True, right=False, labelright=False,
        colors="#94a3b8", labelsize=8.2, length=3, pad=4
    )
    try:
        from matplotlib.ticker import MultipleLocator, FuncFormatter
        ax.yaxis.set_major_locator(MultipleLocator(10.0))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    except Exception:
        pass
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    tf = ax.get_yaxis_transform()

    # Explicitly show the statistical width of one standard deviation.
    sd_mean = _n(oi_sd.get("mean"))
    sd_up = _n((oi_sd.get("levels") or {}).get("+1SD"))
    sd_down = _n((oi_sd.get("levels") or {}).get("-1SD"))
    sd_width = None
    if sd_up is not None and sd_down is not None:
        sd_width = abs(sd_up - sd_down) / 2.0
    elif sd_up is not None and sd_mean is not None:
        sd_width = abs(sd_up - sd_mean)
    elif sd_down is not None and sd_mean is not None:
        sd_width = abs(sd_mean - sd_down)

    # SD/Mean rails: clear on price chart, mirrored on OI panels.
    if options["show_sd"] and sd_width is not None:
        ax.text(
            0.02, 0.018,
            f"1SD WIDTH  ±{_fmt(sd_width)}  |  RANGE {_fmt(sd_width * 2)}",
            transform=ax.transAxes, color=PINK, fontsize=6.3,
            weight="bold", ha="left", va="bottom", clip_on=True, zorder=20,
            bbox=dict(boxstyle="round,pad=0.12", facecolor=DARK,
                      edgecolor=PINK, linewidth=0.5, alpha=0.92),
        )

    sd_rows = (
        ("-3SD", oi_sd.get("levels", {}).get("-3SD"), PINK, 0.56, 0.72),
        ("-2SD", oi_sd.get("levels", {}).get("-2SD"), PINK, 0.50, 0.40),
        ("-1SD", oi_sd.get("levels", {}).get("-1SD"), PINK, 0.45, 0.30),
        ("MEAN", oi_sd.get("mean"), CYAN, 0.50, 0.78),
        ("+1SD", oi_sd.get("levels", {}).get("+1SD"), PINK, 0.45, 0.30),
        ("+2SD", oi_sd.get("levels", {}).get("+2SD"), PINK, 0.50, 0.40),
        ("+3SD", oi_sd.get("levels", {}).get("+3SD"), PINK, 0.56, 0.72),
    )
    if options["show_sd"] and oi_sd.get("status") in {"VALID", "LOCKED_3SD"}:
        for label, level, color, x_label, alpha in sd_rows:
            if level is None or not (low <= level <= high):
                continue
            ax.axhline(
                level, color=color,
                linewidth=0.68 if label != "MEAN" else 0.95,
                alpha=min(0.86, alpha + 0.08), linestyle=(0, (3, 5)), zorder=1,
            )
            ax.text(
                x_label, _label_y(level, low, high), f"{label} {_fmt(level)}",
                transform=tf, color=color, fontsize=6.1, weight="bold",
                ha="right", va="bottom",
                bbox=dict(boxstyle="round,pad=0.07", facecolor=DARK,
                          edgecolor=color, linewidth=0.35, alpha=0.88),
                zorder=18,
            )

    _draw_gamma_blocks(ax, gamma_state, low, high)
    if gamma_flip is not None and low <= gamma_flip <= high:
        ax.axhline(gamma_flip, color=ORANGE, linewidth=1.55, alpha=0.98, zorder=2)
        ax.text(
            0.74, _label_y(gamma_flip, low, high), f"GAMMA FLIP  {_fmt(gamma_flip)}",
            transform=tf, color=ORANGE, fontsize=6.2, weight="bold",
            ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", facecolor=DARK,
                      edgecolor=ORANGE, linewidth=0.7, alpha=0.94),
            zorder=18,
        )

    if wall_cluster and cluster is not None and low <= cluster <= high:
        ax.axhline(cluster, color=GOLD, linewidth=1.75, alpha=0.98, zorder=5)
        ax.text(0.48, _label_y(cluster, low, high), f"WALL CLUSTER  {_fmt(cluster)}",
                transform=tf, color=GOLD, fontsize=6.8, weight="bold",
                ha="center", va="bottom", clip_on=True, zorder=18,
                bbox=dict(boxstyle="round,pad=0.08", facecolor=DARK,
                          edgecolor=GOLD, linewidth=0.5, alpha=0.90))
    else:
        drawn = set()
        for label, levels_list, color, primary in (
            ("CALL WALL", call_walls, BLUE, call_wall),
            ("PUT WALL", put_walls, GOLD, put_wall),
        ):
            for level in levels_list[:5]:
                if not (low <= level <= high):
                    continue
                key = round(level, 3)
                if key in drawn:
                    continue
                drawn.add(key)
                is_primary = primary is not None and abs(level - primary) <= 0.5
                ax.axhline(level, color=color,
                           linewidth=1.60 if is_primary else 0.90,
                           alpha=0.98 if is_primary else 0.64,
                           linestyle="-" if is_primary else (0, (3, 4)),
                           zorder=3)
                x_label = 0.96 if label.startswith("CALL") else 0.76
                ax.text(
                    x_label, level, f"{label} {_fmt(level)}",
                    transform=tf, color=color,
                    fontsize=6.8 if is_primary else 5.8,
                    weight="bold" if is_primary else "bold",
                    ha="right", va="bottom", clip_on=True,
                    bbox=dict(boxstyle="round,pad=0.08", facecolor=DARK,
                              edgecolor=color, linewidth=0.45, alpha=0.90),
                    zorder=18,
                )


    for label, level, color, x_label in (
        ("SUP", support, GOLD, 0.69),
        ("RES", resistance, BLUE, 0.71),
    ):
        if level is not None and low <= level <= high:
            ax.axhline(level, color=color, linewidth=0.95,
                       linestyle=(0, (3, 4)), alpha=0.72, zorder=1)
            ax.text(
                x_label, _label_y(level, low, high), f"{label} {_fmt(level)}",
                transform=tf, color=color, fontsize=6.4, weight="bold", ha="right", va="bottom",
                bbox=dict(boxstyle="round,pad=0.06", facecolor=DARK,
                          edgecolor=color, linewidth=0.30, alpha=0.76),
                zorder=17,
            )

    for level in _profile_level_candidates(profile_all, current, "call", limit=4):
        if call_wall is None or abs(level - call_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=BLUE, linewidth=0.42, alpha=0.20, zorder=1)
    for level in _profile_level_candidates(profile_all, current, "put", limit=4):
        if put_wall is None or abs(level - put_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=GOLD, linewidth=0.30, alpha=0.13, zorder=1)

    # Price journey events.
    for event in (psychology.get("wall_events") or [])[-6:]:
        idx = _event_index(candles, event.get("time"))
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue
        reaction = str(event.get("reaction") or "").upper()
        marker, color = (
            ("^", GREEN) if reaction in {"ACCEPT_UP", "CROSS_UP"} else
            ("v", GREEN) if reaction in {"ACCEPT_DOWN", "CROSS_DOWN"} else
            ("x", RED) if reaction in {"REJECT_UP", "REJECT_DOWN"} else
            ("o", GOLD)
        )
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
        ax.scatter(idx, level, s=30, marker="D", color=CYAN,
                   edgecolors=DARK, linewidths=0.55, zorder=13)
        ax.annotate(label.replace("_", " "), (idx, level),
                    xytext=(0, -9), textcoords="offset points",
                    color=CYAN, fontsize=5.9, weight="bold",
                    ha="center", va="top", zorder=13)

    rendered_trades: list[dict[str, Any]] = []
    if options["show_trade"]:
        try:
            rendered_trades = _render_pending_orders(ax, trade_plan, low, high, len(candles))
            if not rendered_trades:
                legacy = _render_trade_setup(ax, trade_plan, low, high, len(candles))
                if legacy:
                    rendered_trades = [legacy]
        except Exception:
            rendered_trades = []

    # Integrated OI profile: bars + compact C/P/Δ labels share the same
    # price geometry as the candles. This is the visual contract used by
    # the supplied reference images; no separate OI positioning table exists.
    row_count = len(profile)
    table_size, strike_size = _oi_profile_font_sizes(row_count)
    strikes = [float(row["strike"]) for row in profile]
    min_step = min([b - a for a, b in zip(strikes, strikes[1:]) if b > a] or [5.0])
    row_h = min(
        max(min_step * 0.31, 0.38),
        (high - low) / max(row_count, 1) * 0.66,
    )

    max_put = max([float(row.get("put") or 0.0) for row in profile] or [1.0])
    max_call = max([float(row.get("call") or 0.0) for row in profile] or [1.0])
    max_put = max(max_put, 1.0)
    max_call = max(max_call, 1.0)

    delta_values = sorted([
        max(
            abs(_n(row.get("call_change")) or 0.0),
            abs(_n(row.get("put_change")) or 0.0),
        )
        for row in profile
    ])
    hot_threshold = (
        delta_values[
            max(0, min(len(delta_values) - 1, int(len(delta_values) * 0.85)))
        ]
        if delta_values else float("inf")
    )

    bx.set_xlim(-1.02, 1.02)
    bx.set_ylim(low, high)
    bx.set_axisbelow(True)
    bx.grid(axis="y", color=GRID, linewidth=0.42, alpha=0.28)
    bx.grid(axis="x", visible=False)
    for spine in bx.spines.values():
        spine.set_color(BORDER)
        spine.set_linewidth(0.65)
    bx.spines["left"].set_visible(False)
    bx.spines["right"].set_visible(False)
    bx.spines["top"].set_visible(False)
    bx.spines["bottom"].set_visible(False)
    bx.tick_params(axis="y", left=False, labelleft=False, right=False, labelright=False)
    bx.tick_params(axis="x", bottom=False, top=True, labeltop=True,
                   colors="#d7e0da", labelsize=6.4, length=0, pad=4)
    bx.set_xticks([0.02, 0.50, 0.98])
    bx.set_xticklabels(["PUT OI", "STRIKE", "CALL OI"])
    bx.axvline(0.50, color=BORDER, linewidth=0.85, alpha=0.95)

    if current is not None and low <= current <= high:
        bx.axhline(current, color=GREEN, linewidth=1.65, alpha=1.0, zorder=8)

    for row in profile:
        y = float(row["strike"])
        call = float(row.get("call") or 0.0)
        put = float(row.get("put") or 0.0)
        cdelta = _n(row.get("call_change"))
        pdelta = _n(row.get("put_change"))
        is_live = current is not None and abs(y-current) <= min_step*0.52
        is_wall = any(
            w is not None and abs(y-w) <= min_step*0.52
            for w in (call_wall, put_wall)
        )
        delta_impact = max(abs(cdelta or 0.0), abs(pdelta or 0.0))
        is_delta_hot = delta_impact > 0 and delta_impact >= hot_threshold

        if is_live:
            bx.axhspan(y-row_h*0.95, y+row_h*0.95, color=GREEN, alpha=0.10, zorder=0)
        elif is_wall:
            bx.axhspan(y-row_h*0.95, y+row_h*0.95, color=GOLD, alpha=0.06, zorder=0)
        elif is_delta_hot:
            bx.axhspan(y-row_h*0.88, y+row_h*0.88, color=CYAN, alpha=0.03, zorder=0)

        # Bars grow toward the strike center. Put = left, call = right.
        put_width = 0.34 * (put / max_put)
        call_width = 0.34 * (call / max_call)
        if options["show_oi"] and put_width > 0:
            bx.add_patch(Rectangle(
                (0.50 - put_width, y-row_h*0.44),
                put_width, row_h*0.88,
                facecolor="#ffd166", edgecolor="none", alpha=0.96, zorder=3,
            ))
        if options["show_oi"] and call_width > 0:
            bx.add_patch(Rectangle(
                (0.50, y-row_h*0.44),
                call_width, row_h*0.88,
                facecolor="#5aa8ff", edgecolor="none", alpha=0.96, zorder=3,
            ))

        # Compact evidence label is anchored to the right edge of the
        # integrated profile so the OI bars remain visible, matching the
        # supplied reference style without creating a second table panel.
        _row_label(
            bx,
            fig,
            0.975,
            y,
            [
                (f"C {call:,.0f}", BLUE),
                (f" {_fmt_delta(cdelta)}", GREEN if (cdelta or 0) >= 0 else RED),
                (f" P {put:,.0f}", GOLD),
                (f" {_fmt_delta(pdelta)}", GREEN if (pdelta or 0) >= 0 else RED),
            ],
            size=max(4.2, table_size + (0.25 if is_live else 0.0)),
        )
    # Mirror the same SD rails on the integrated OI profile.
    if options["show_sd"] and oi_sd.get("status") in {"VALID", "LOCKED_3SD"}:
        for label, level, color, width, alpha in sd_rows:
            if level is None or not (low <= level <= high):
                continue
            bx.axhline(
                level,
                color=color,
                linewidth=max(0.30, width if label in {"MEAN", "-3SD", "+3SD"} else 0.38),
                alpha=alpha * 0.76,
                linestyle=(0, (3, 5)),
                zorder=2,
            )

    if current is not None and low <= current <= high:
        bx.axhline(current, color=GREEN, linewidth=1.65, alpha=1.0, zorder=8)

    # Time labels for the full 60-candle journey.
    tick_idx = [
        round(i * (len(candles) - 1) / 6)
        for i in range(7)
    ] if len(candles) > 1 else [0]
    for i in sorted(set(tick_idx)):
        stamp = str(candles[i].get("datetime") or "")
        label = stamp[5:16].replace("T", " ") if len(stamp) >= 16 else stamp
        ax.text(i, low, label, color=MUTED, fontsize=6.2, ha="center", va="top")

    # Header: keep the user's required market data visible without stealing
    # chart space from the evidence map.
    fig.text(0.035, 0.963, "XAUUSD MARKET STORY", color="#ffffff",
             fontsize=18 if not options["mobile"] else 15, weight="bold", va="top")
    bar_state_label = "LIVE BAR" if live_bar else "LAST AVAILABLE BAR"
    fig.text(0.035, 0.941,
             f"{timeframe.upper()} • {chart_trend.upper()} RANGE • {len(candles)} BARS • {bar_state_label}",
             color=GREEN if live_bar else GOLD, fontsize=7.3, weight="bold", va="top")

    metrics = (
        ("CFD" if live_bar else "LAST", _fmt(current), GREEN if live_bar else GOLD),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("OI 1SD",
         f"{_fmt(oi_sd.get('expected_range_lower') or oi_sd.get('levels', {}).get('-1SD'), 1)} / {_fmt(oi_sd.get('expected_range_upper') or oi_sd.get('levels', {}).get('+1SD'), 1)}"
         if (oi_sd.get("expected_range_lower") or oi_sd.get("levels", {}).get("-1SD")) is not None
         and (oi_sd.get("expected_range_upper") or oi_sd.get("levels", {}).get("+1SD")) is not None
         else "—", PINK),
        ("IV", f"{iv:.2f}%" if iv is not None else "—", GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    )
    x = 0.225
    for label, value, color in metrics:
        fig.text(x, 0.963, label, color=MUTED, fontsize=5.6, weight="bold", va="top")
        fig.text(x, 0.941, value, color=color, fontsize=10.2, weight="bold", va="top")
        x += 0.085

    state_label = str(psychology.get("state") or "OBSERVE").replace("_", " ")
    squeeze_label = str(squeeze.get("status") or "NOT_CONFIRMED").replace("_", " ")
    fig.text(0.965, 0.963,
             f"STATE {state_label} • SQUEEZE {squeeze_label}",
             color=MUTED, fontsize=6.1, weight="bold", ha="right", va="top")

    if rendered_trades:
        plan_text = " | ".join(
            f"{item['order_type']} {_fmt(item['entry'])} • SL {_fmt(item['stop'])}"
            for item in rendered_trades[:2]
        )
        fig.text(0.965, 0.920, plan_text, color=TEXT, fontsize=6.3,
                 weight="bold", ha="right", va="top",
                 bbox=dict(boxstyle="round,pad=0.18", facecolor=PANEL,
                           edgecolor=BORDER, linewidth=0.65))

    observed = str(candles[-1].get("datetime") or candles[-1].get("time") or "") if candles else ""
    try:
        observed_dt = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        if observed_dt.tzinfo is None:
            observed_dt = observed_dt.replace(tzinfo=timezone.utc)
        observed = (observed_dt.astimezone(timezone.utc) + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        observed = observed.replace("T", " ").replace("Z", "").split("+")[0][:16]
    fig.text(0.965, 0.895, f"{'LIVE BAR' if live_bar else 'LAST AVAILABLE'} {observed} ICT" if observed else "LAST BAR TIME UNKNOWN",
             color=MUTED, fontsize=6.0, ha="right", va="top")

    fig.text(0.035, 0.035,
             f"{'CFD' if live_bar else 'LAST AVAILABLE'} {_fmt(current)} • RANGE {_fmt(high-low,0)}$ • {timeframe.upper()} {len(candles)}",
             color="#b8c4bc", fontsize=6.8, va="bottom")
    fig.text(0.965, 0.035,
             "OI PROFILE • CALL / ΔCALL / PUT / ΔPUT • CFD-ALIGNED",
             color="#b8c4bc", fontsize=6.5, ha="right", va="bottom")

    out = BytesIO()
    fig.savefig(out, format="png",
                dpi=250 if options["mobile"] else 260,
                facecolor=DARK, bbox_inches="tight", pad_inches=0.025,
                pil_kwargs={"compress_level": 9})
    plt.close(fig)
    return out.getvalue()

def render_market_story_charts(parsed: dict[str, Any]) -> dict[str, bytes]:
    """Render M15 and optional H1 pages independently."""
    out = {"m15": render_market_story_chart(parsed, "m15")}
    try:
        out["h1"] = render_market_story_chart(parsed, "h1")
    except ValueError:
        pass
    return out


def _trade_lane_count(plan: dict[str, Any]) -> int:
    return min(2, len(plan.get("pending_orders") or []))


def _trade_room(candle_count: int, lane_count: int) -> float:
    if lane_count <= 0 or candle_count <= 0:
        return 0.0
    return min(0.4, max(0.0, 0.20 * lane_count))


__all__ = ["render_market_story_chart", "render_market_story_charts"]
