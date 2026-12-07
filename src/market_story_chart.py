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
    _price_window_from_hilo,
    _oi_weighted_sd_levels,
)
from src.cfd_anchor import build_cfd_price_anchor, futures_to_cfd
from src.trade_plan_engine import build_trade_execution_plan

DARK = "#ffffff"
PANEL = "#ffffff"
PROFILE = "#fbfcfd"
GRID = "#d9dee3"
BORDER = "#c7cdd3"
TEXT = "#111827"
MUTED = "#667085"
GREEN = "#16a34a"
RED = "#dc2626"
BLUE = "#2563eb"
GOLD = "#d97706"
PURPLE = "#7c3aed"
CYAN = "#0891b2"
ORANGE = "#ea580c"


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
        price_range = max(120.0, min(400.0, float(pick('price_range', 'OI_MARKET_STORY_PRICE_RANGE', 300))))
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


def _render_trade_setup(ax: Any, plan: dict[str, Any], low: float, high: float, candle_count: int) -> dict[str, Any] | None:
    setup = plan.get('primary_setup') or {}
    if not bool(setup.get('execution_ready')):
        return None
    trigger = _n(setup.get('entry_reference') or setup.get('trigger'))
    stop = _n(setup.get('stop'))
    targets = [_n(x) for x in (setup.get('targets') or [])[:3]]
    targets = [x for x in targets if x is not None]
    if trigger is None or stop is None or not targets:
        return None
    side = str(setup.get('side') or '').upper()
    is_long = side.startswith('LONG')
    accent = GREEN if is_long else RED
    label = 'LONG' if is_long else 'SHORT'
    if low <= stop <= high:
        ax.axhline(stop, color=RED, linewidth=1.0, linestyle=(0, (3, 3)), alpha=0.9, zorder=8)
        ax.text(candle_count * 0.02, stop, f'SL {_fmt(stop)}', color=RED, fontsize=6.3, weight='bold', ha='left', va='bottom',
                bbox=dict(boxstyle='round,pad=0.11', facecolor='#fff1f2', edgecolor='#fecdd3', linewidth=0.6), zorder=12)
    if low <= trigger <= high:
        ax.axhline(trigger, color=accent, linewidth=1.35, alpha=0.96, zorder=9)
        ax.text(candle_count * 0.02, trigger, f'ENTRY REF {label} {_fmt(trigger)}', color=accent, fontsize=7.0, weight='bold',
                ha='left', va='bottom', bbox=dict(boxstyle='round,pad=0.12', facecolor='#ffffff', edgecolor=accent, linewidth=0.8), zorder=12)
    for idx, target in enumerate(targets, start=1):
        if not (low <= target <= high):
            continue
        rr_values = setup.get('rr') or []
        rr = _n(rr_values[idx - 1]) if idx - 1 < len(rr_values) else None
        suffix = f'  R:R {rr:.2f}' if rr is not None else ''
        color = GREEN if is_long else BLUE
        ax.axhline(target, color=color, linewidth=0.8, linestyle=(0, (4, 4)), alpha=0.78, zorder=7)
        ax.text(candle_count * 0.66, target, f'TP{idx} {_fmt(target)}{suffix}', color=color, fontsize=6.2, weight='bold',
                ha='center', va='bottom', bbox=dict(boxstyle='round,pad=0.10', facecolor='#f8fafc', edgecolor=BORDER, linewidth=0.5), zorder=11)
    return {'side': label, 'trigger': trigger, 'stop': stop, 'targets': targets, 'state': str(setup.get('state') or 'UNKNOWN'), 'title': str(setup.get('title') or label)}



def _chart_oi_sd(parsed: dict[str, Any], live_sd: dict[str, Any]) -> dict[str, Any]:
    """Use an explicit locked 3SD snapshot when upstream provides one.

    The chart never invents a locked level. If no snapshot is supplied, it
    falls back to the current OI-weighted distribution.
    """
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
    out["levels"] = out_levels
    out["lock_source"] = str(locked.get("source") or "upstream_snapshot")
    return out

def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    _font_setup()
    options = _chart_options(parsed)
    anchor = build_cfd_price_anchor(parsed)

    # M15 is the primary customer/execution map. H1 is fallback only when M15
    # data are actually missing.
    timeframe = "m15"
    candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=64)
    m5_candles = _cfd_ohlcv(parsed, timeframe="m5", limit=72)
    if len(candles) < 12:
        timeframe = "h1"
        candles = _cfd_ohlcv(parsed, timeframe=timeframe, limit=72)
    if len(candles) < 3:
        raise ValueError("MARKET_STORY_NO_OHLC")

    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))

    walls = _walls(parsed, anchor)
    profile_all = _profile(parsed, anchor)
    oi_sd_live = _oi_weighted_sd_levels(profile_all)
    oi_sd = _chart_oi_sd(parsed, oi_sd_live)
    oi_mean_cfd = oi_sd.get("mean")
    oi_std_cfd = oi_sd.get("std")

    # Default full view is a 300$ evidence map. Mobile/focus is a tighter
    # camera around the live CFD price.
    target_range = 120.0 if options["mobile"] else options["price_range"]
    low, high = _price_window_from_hilo(
        candles,
        current,
        target_range=target_range,
        min_range=80.0 if options["mobile"] else 180.0,
    )
    if m5_candles:
        m5_low, m5_high = _price_window_from_hilo(
            m5_candles,
            current,
            target_range=90.0 if options["mobile"] else 110.0,
            min_range=50.0 if options["mobile"] else 70.0,
        )
    else:
        m5_low, m5_high = low, high

    profile_in_window = [r for r in profile_all if low <= r["strike"] <= high]
    # Always keep a usable ladder. Some sources can have strikes just outside
    # the M15 camera; fall back to the nearest chain rows instead of rendering
    # an empty right panel.
    if profile_in_window:
        profile = _pick_profile_rows(
            profile_in_window,
            current,
            max_rows=10 if options["mobile"] else 60,
        )
    else:
        profile = _pick_profile_rows(
            profile_all,
            current,
            max_rows=10 if options["mobile"] else 60,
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
        figsize=(14, 10.5) if options["mobile"] else (18, 11),
        facecolor=DARK,
    )

    # Left: M15 market context + M5 execution zoom. Right: options ladder.
    left_width = 0.625 if options["mobile"] else 0.655
    profile_left = 0.655 if options["mobile"] else 0.690
    profile_width = 0.320 if options["mobile"] else 0.275
    ax = fig.add_axes([0.035, 0.365, left_width, 0.425], facecolor=PANEL)
    ax_m5 = fig.add_axes([0.035, 0.095, left_width, 0.215], facecolor=PANEL)
    px = fig.add_axes([profile_left, 0.095, profile_width, 0.805], sharey=ax, facecolor=PROFILE)

    # ──────────────── Main M15 price journey ────────────────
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
    ax.tick_params(
        axis="y",
        right=False,
        left=False,
        labelleft=False,
        colors="#667085",
        labelsize=8,
        length=0,
    )
    ax.tick_params(axis="x", colors="#667085", labelsize=7, length=0, pad=6)

    if options["show_sd"] and oi_sd.get("status") == "VALID":
        for label, level, color, alpha in (
            ("OI +1SD", oi_sd["levels"]["+1SD"], CYAN, 0.55),
            ("OI -1SD", oi_sd["levels"]["-1SD"], CYAN, 0.55),
            ("OI +2SD", oi_sd["levels"]["+2SD"], PURPLE, 0.38),
            ("OI -2SD", oi_sd["levels"]["-2SD"], PURPLE, 0.38),
            ("OI +3SD", oi_sd["levels"]["+3SD"], PINK if "PINK" in globals() else PURPLE, 0.55),
            ("OI -3SD", oi_sd["levels"]["-3SD"], PINK if "PINK" in globals() else PURPLE, 0.55),
        ):
            if low <= level <= high:
                ax.axhline(
                    level,
                    color=color,
                    linewidth=0.65,
                    alpha=alpha,
                    linestyle=(0, (4, 5)),
                    zorder=1,
                )
                ax.text(
                    len(candles) * 0.67,
                    level,
                    label,
                    color=color,
                    fontsize=6.5,
                    weight="bold",
                    ha="center",
                    va="center",
                    bbox=dict(
                        boxstyle="round,pad=0.12",
                        facecolor=DARK,
                        edgecolor=color,
                        linewidth=0.7,
                        alpha=0.90,
                    ),
                    zorder=8,
                )

    if options["show_gex"] and gamma_flip is not None and low <= gamma_flip <= high:
        ax.axhspan(gamma_flip, high, facecolor=GREEN, alpha=0.035, zorder=0)
        ax.axhspan(low, gamma_flip, facecolor=RED, alpha=0.025, zorder=0)

    if gamma_flip is not None and low <= gamma_flip <= high:
        ax.axhline(gamma_flip, color=ORANGE, linewidth=1.15, alpha=0.92, zorder=2)
        ax.text(
            len(candles) * 0.18,
            gamma_flip,
            f"FIX  {_fmt(gamma_flip)}",
            color=ORANGE,
            fontsize=6.7,
            weight="bold",
            ha="center",
            va="bottom",
            bbox=dict(
                boxstyle="round,pad=0.12",
                facecolor=DARK,
                edgecolor=ORANGE,
                linewidth=0.7,
                alpha=0.92,
            ),
            zorder=9,
        )

    if wall_cluster and cluster is not None and low <= cluster <= high:
        ax.axhline(cluster, color=GOLD, linewidth=1.55, alpha=0.96, zorder=3)
        ax.text(
            len(candles) * 0.46,
            cluster,
            f"WALL CLUSTER  {_fmt(cluster)}",
            color=GOLD,
            fontsize=7.5,
            weight="bold",
            ha="center",
            va="bottom",
            bbox=dict(
                boxstyle="round,pad=0.13",
                facecolor=DARK,
                edgecolor="none",
                alpha=0.88,
            ),
            zorder=10,
        )
    else:
        for label, level, color, va in (
            ("CALL WALL", call_wall, BLUE, "bottom"),
            ("PUT WALL", put_wall, GOLD, "top"),
        ):
            if level is not None and low <= level <= high:
                ax.axhline(level, color=color, linewidth=1.05, alpha=0.88, zorder=3)
                ax.text(
                    len(candles) * 0.46,
                    level,
                    f"{label}  {_fmt(level)}",
                    color=color,
                    fontsize=6.8,
                    weight="bold",
                    ha="center",
                    va=va,
                    bbox=dict(boxstyle="round,pad=0.11", facecolor=DARK, edgecolor="none", alpha=0.82),
                    zorder=10,
                )

    for label, level, color in (
        ("SUP", support, GOLD),
        ("RES", resistance, BLUE),
    ):
        if level is not None and low <= level <= high:
            ax.axhline(
                level,
                color=color,
                linewidth=0.55,
                linestyle=(0, (2, 4)),
                alpha=0.52,
                zorder=1,
            )

    # Secondary profile concentrations are quiet, like the references.
    for level in _profile_level_candidates(profile_all, current, "call"):
        if call_wall is None or abs(level - call_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=BLUE, linewidth=0.38, alpha=0.18, zorder=1)
    for level in _profile_level_candidates(profile_all, current, "put"):
        if put_wall is None or abs(level - put_wall) > 0.5:
            if low <= level <= high:
                ax.axhline(level, color=GOLD, linewidth=0.38, alpha=0.16, zorder=1)

    if current is not None and low <= current <= high:
        ax.axhline(current, color=GREEN, linewidth=0.95, alpha=0.95, zorder=7)

    # Observable event markers: no hidden intent is drawn.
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

        scatter_kwargs = {
            "s": 34,
            "marker": marker,
            "color": color,
            "zorder": 14,
        }
        if marker != "x":
            scatter_kwargs.update({"edgecolors": DARK, "linewidths": 0.45})
        ax.scatter(idx, level, **scatter_kwargs)

    for event in (psychology.get("structure_events") or [])[-6:]:
        label = str(event.get("event") or "").upper()
        if label not in {"BOS", "CHOCH", "LIQUIDITY_SWEEP", "SWEEP"}:
            continue
        idx = _event_index(candles, event.get("time"))
        level = _n(event.get("level"))
        if idx is None or level is None or not (low <= level <= high):
            continue
        ax.scatter(
            idx,
            level,
            s=22,
            marker="D",
            color=CYAN,
            edgecolors=DARK,
            linewidths=0.35,
            zorder=13,
        )
        ax.annotate(
            label.replace("_", " "),
            (idx, level),
            xytext=(0, -9),
            textcoords="offset points",
            color=CYAN,
            fontsize=5.2,
            weight="bold",
            ha="center",
            va="top",
            zorder=13,
        )

    # X labels show date/time only; no giant header overlays the candles.
    tick_idx = sorted(set([
        0,
        max(0, len(candles) // 4),
        max(0, len(candles) // 2),
        max(0, (3 * len(candles)) // 4),
        len(candles) - 1,
    ]))
    for i in tick_idx:
        stamp = str(candles[i].get("datetime") or "")
        label = stamp[5:16].replace("T", " ") if len(stamp) >= 16 else stamp
        ax.text(i, low, label, color="#667085", fontsize=6.3, ha="center", va="top")

    # ─────────────── M5 execution zoom ───────────────
    rendered_trade = None
    if m5_candles:
        _draw_candles(ax_m5, m5_candles)
        ax_m5.set_xlim(-1, len(m5_candles) - 0.1)
        ax_m5.set_ylim(m5_low, m5_high)
        ax_m5.set_axisbelow(True)
        ax_m5.grid(axis="y", color=GRID, linewidth=0.45, alpha=0.50)
        ax_m5.grid(axis="x", color=GRID, linewidth=0.28, alpha=0.14)
        for spine in ax_m5.spines.values():
            spine.set_color(BORDER)
            spine.set_linewidth(0.7)
        ax_m5.spines["left"].set_visible(False)
        ax_m5.spines["top"].set_visible(False)
        ax_m5.tick_params(axis="y", right=False, left=False, labelleft=False, colors=MUTED, labelsize=7, length=0)
        ax_m5.tick_params(axis="x", colors=MUTED, labelsize=6, length=0, pad=5)

        for label, level, color in (("RES", resistance, BLUE), ("SUP", support, GOLD)):
            if level is not None and m5_low <= level <= m5_high:
                ax_m5.axhline(level, color=color, linewidth=0.70, linestyle=(0, (2, 4)), alpha=0.62, zorder=2)
                ax_m5.text(
                    len(m5_candles) * 0.74, level, f"{label} {_fmt(level)}",
                    color=color, fontsize=5.6, weight="bold",
                    ha="center", va="bottom",
                    bbox=dict(boxstyle="round,pad=0.10", facecolor="#ffffff", edgecolor=BORDER, linewidth=0.45, alpha=0.90),
                    zorder=10,
                )

        if gamma_flip is not None and m5_low <= gamma_flip <= m5_high:
            ax_m5.axhline(gamma_flip, color=ORANGE, linewidth=0.75, linestyle=(0, (3, 4)), alpha=0.55, zorder=2)
        if current is not None and m5_low <= current <= m5_high:
            ax_m5.axhline(current, color=GREEN, linewidth=0.90, alpha=0.92, zorder=7)

        for event in (psychology.get("structure_events") or [])[-8:]:
            label = str(event.get("event") or "").upper()
            if label not in {"BOS", "CHOCH", "LIQUIDITY_SWEEP", "SWEEP"}:
                continue
            idx = _event_index(m5_candles, event.get("time"))
            level = _n(event.get("level"))
            if idx is None or level is None or not (m5_low <= level <= m5_high):
                continue
            ax_m5.scatter(idx, level, s=22, marker="D", color=CYAN, edgecolors=DARK, linewidths=0.35, zorder=13)
            ax_m5.annotate(
                label.replace("_", " "),
                (idx, level),
                xytext=(0, -8),
                textcoords="offset points",
                color=CYAN, fontsize=4.8, weight="bold",
                ha="center", va="top", zorder=13,
            )

        if options["show_trade"]:
            try:
                rendered_trade = _render_trade_setup(ax_m5, trade_plan, m5_low, m5_high, len(m5_candles))
            except Exception:
                rendered_trade = None
            if rendered_trade:
                ax_m5.text(0.985, 0.10, f"READY • {rendered_trade[\"side\"]}", transform=ax_m5.transAxes,
                            color=GREEN if rendered_trade["side"] == "LONG" else RED, fontsize=6.4,
                            weight="bold", ha="right", va="bottom",
                            bbox=dict(boxstyle="round,pad=0.14", facecolor="#ffffff", edgecolor=BORDER, linewidth=0.6))
            else:
                setup_state = str((trade_plan.get("primary_setup") or {}).get("state") or "WAIT").replace("_", " ")
                ax_m5.text(0.985, 0.10, f"WAIT • {setup_state}", transform=ax_m5.transAxes,
                            color=MUTED, fontsize=6.1, weight="bold", ha="right", va="bottom",
                            bbox=dict(boxstyle="round,pad=0.14", facecolor="#f8fafc", edgecolor=BORDER, linewidth=0.5))

        ax_m5.text(
            0.015, 0.90, "M5 • EXECUTION",
            transform=ax_m5.transAxes, color=TEXT, fontsize=8.0, weight="bold", ha="left", va="top",
        )
        ax_m5.text(
            0.985, 0.90, "PRICE • BOS / SWEEP • TRADE GATE",
            transform=ax_m5.transAxes, color=MUTED, fontsize=5.6, weight="bold", ha="right", va="top",
        )

        ticks = sorted(set([0, max(0, len(m5_candles)//3), max(0, (2*len(m5_candles))//3), len(m5_candles)-1]))
        for i in ticks:
            stamp = str(m5_candles[i].get("datetime") or "")
            label = stamp[5:16].replace("T", " ") if len(stamp) >= 16 else stamp
            ax_m5.text(i, m5_low, label, color=MUTED, fontsize=5.3, ha="center", va="top")
    else:
        ax_m5.set_xticks([])
        ax_m5.set_yticks([])
        ax_m5.text(
            0.015, 0.90, "M5 • NO DATA",
            transform=ax_m5.transAxes, color=RED, fontsize=8.0, weight="bold", ha="left", va="top",
        )

    # ──────────────── Right OI vertical profile ────────────────
    px.set_xlim(0, 1)
    px.set_ylim(low, high)
    px.set_axisbelow(True)
    px.grid(axis="y", color=GRID, linewidth=0.42, alpha=0.42)
    px.grid(axis="x", visible=False)
    for spine in px.spines.values():
        spine.set_color(BORDER)
        spine.set_linewidth(0.7)
    px.spines["left"].set_visible(False)
    px.spines["top"].set_visible(False)
    px.spines["bottom"].set_color(BORDER)
    px.spines["right"].set_color(BORDER)
    px.tick_params(
        axis="y",
        right=True,
        labelright=True,
        left=False,
        labelleft=False,
        colors="#667085",
        labelsize=8,
        length=3,
        pad=4,
    )
    px.tick_params(axis="x", bottom=False, labelbottom=False, length=0)

    # Clean right-side reference layout: labels first, bars second, price axis last.
    profile_title = {"oi": "OI POSITIONING", "gex": "GEX BY STRIKE", "dex": "DEX BY STRIKE"}[options["profile_mode"]]
    px.text(0.02, high, profile_title, color=TEXT, fontsize=7.4, weight="bold", ha="left", va="bottom")
    subtitle = (
        "C OI  +ΔOI  P OI" if options["profile_mode"] == "oi"
        else "NET GEX • MODELLED" if options["profile_mode"] == "gex"
        else "OI × OPTION DELTA"
    )
    px.text(0.02, high - (high - low) * 0.035, subtitle, color=MUTED, fontsize=5.8, weight="bold", ha="left", va="top")

    label_x = 0.035
    bar_left = 0.43
    bar_right = 0.94
    max_oi = max(
        max((r.get("call") or 0.0) for r in profile),
        max((r.get("put") or 0.0) for r in profile),
        1.0,
    )

    strikes = sorted(float(r["strike"]) for r in profile)
    min_step = min(
        [b - a for a, b in zip(strikes, strikes[1:]) if b > a] or [1.0]
    )
    bar_h = min(max(min_step * 0.36, 0.45), (high - low) / max(len(profile), 1) * 0.72)

    px.axvline(bar_left - 0.01, color=BORDER, linewidth=0.55, alpha=0.7)

    metric_rows = _metric_profile_rows(parsed, anchor, profile, options['profile_mode']) if options['profile_mode'] in {'gex', 'dex'} else []
    max_metric = max((abs(v or 0.0) for _, v in metric_rows), default=1.0)

    for row in profile:
        y = float(row['strike'])
        if options['profile_mode'] == 'oi':
            call = float(row.get('call') or 0.0)
            put = float(row.get('put') or 0.0)
            cdelta = _n(row.get('call_change'))
            pdelta = _n(row.get('put_change'))

            is_live = current is not None and abs(y - current) <= min_step * 0.52
            is_wall = (
                (call_wall is not None and abs(y - call_wall) <= min_step * 0.52)
                or (put_wall is not None and abs(y - put_wall) <= min_step * 0.52)
            )
            if is_live:
                px.axhspan(y - bar_h * 0.75, y + bar_h * 0.75, color=GREEN, alpha=0.075, zorder=0)
            elif is_wall:
                px.axhspan(y - bar_h * 0.75, y + bar_h * 0.75, color=GOLD, alpha=0.045, zorder=0)

            call_width = 0.51 * (call / max_oi)
            put_width = 0.51 * (put / max_oi)
            if options['show_oi'] and call_width > 0:
                px.add_patch(Rectangle((bar_right - call_width, y), call_width, bar_h * 0.43, facecolor=BLUE, edgecolor='none', alpha=0.90, zorder=3))
            if options['show_oi'] and put_width > 0:
                px.add_patch(Rectangle((bar_right - put_width, y - bar_h * 0.43), put_width, bar_h * 0.43, facecolor=GOLD, edgecolor='none', alpha=0.90, zorder=3))

            if options['show_oi']:
                c_txt = f'C {call:,.0f}'
                p_txt = f'P {put:,.0f}'
                px.text(label_x, y, c_txt, color=BLUE, fontsize=5.2 if not options['mobile'] else 5.8, weight='bold', ha='left', va='center', zorder=6)
                px.text(label_x + 0.145, y, _fmt_delta(cdelta), color=GREEN if (cdelta or 0) >= 0 else RED, fontsize=5.0 if not options['mobile'] else 5.5, weight='bold', ha='left', va='center', zorder=6)
                px.text(label_x + 0.205, y, p_txt, color=GOLD, fontsize=5.2 if not options['mobile'] else 5.8, weight='bold', ha='left', va='center', zorder=6)
                if pdelta is not None and abs(pdelta) > 0:
                    px.text(label_x + 0.292, y, _fmt_delta(pdelta), color=GREEN if pdelta >= 0 else RED, fontsize=4.9 if not options['mobile'] else 5.4, weight='bold', ha='left', va='center', zorder=6)

        else:
            value = next((v for strike, v in metric_rows if abs(strike - y) < 0.01), None)
            signed = value or 0.0
            half = 0.48 * (abs(signed) / max_metric) if max_metric else 0.0
            baseline = 0.48
            if signed >= 0:
                x0 = baseline
                bar_color = GREEN if options['profile_mode'] == 'gex' else BLUE
            else:
                x0 = baseline - half
                bar_color = RED if options['profile_mode'] == 'gex' else GOLD
            if half > 0:
                px.add_patch(Rectangle((x0, y - bar_h * 0.34), half, bar_h * 0.68, facecolor=bar_color, edgecolor='none', alpha=0.82, zorder=3))
            value_label = f'{signed/1_000_000:+.1f}M'
            px.text(0.02, y, value_label, color=bar_color, fontsize=5.6 if not options['mobile'] else 6.0, weight='bold', ha='left', va='center', zorder=6)
    if current is not None and low <= current <= high:
        px.axhline(current, color=GREEN, linewidth=0.95, alpha=0.92, zorder=6)
        px.text(
            0.995,
            current,
            f"{current:,.2f}",
            color=DARK,
            fontsize=8.3,
            weight="bold",
            ha="right",
            va="center",
            bbox=dict(boxstyle="round,pad=0.16", facecolor=GREEN, edgecolor=GREEN),
            zorder=15,
        )

    # Price ticks stay on the far right like the references.
    px.set_yticks([t for t in px.get_yticks() if low <= t <= high])

    # ──────────────── Compact terminal header ────────────────
    fig.text(0.035, 0.968, "XAUUSD MARKET STORY", color=TEXT, fontsize=15 if options["mobile"] else 18, weight="bold", va="top")
    fig.text(0.132, 0.968, "M15 STRUCTURE • M5 EXECUTION", color=GREEN, fontsize=7.6, weight="bold", va="top")

    metrics = (
        ("PRICE", _fmt(current), GREEN),
        ("FUT", _fmt(futures), TEXT),
        ("BASIS", f"{basis:+.2f}" if basis is not None else "—", GOLD),
        ("OI 1SD", f"±{oi_std_cfd:.2f}" if oi_std_cfd is not None else "—", CYAN),
        ("IV", f"{iv:.2f}%" if iv is not None else "—", GREEN),
        ("DTE", f"{dte:.2f}" if dte is not None else "—", TEXT),
    )
    x = 0.31
    for label, value, color in metrics:
        fig.text(x, 0.968, label, color=MUTED, fontsize=5.8, weight="bold", va="top")
        fig.text(x, 0.944, value, color=color, fontsize=10.6, weight="bold", va="top")
        x += 0.085

    state_label = str(psychology.get("state") or "OBSERVE").replace("_", " ")
    squeeze_label = str(squeeze.get("status") or "NOT_CONFIRMED").replace("_", " ")
    fig.text(
        0.965,
        0.968,
        f"M15 • STATE {state_label} • SQUEEZE {squeeze_label}",
        color=MUTED,
        fontsize=6.2,
        weight="bold",
        ha="right",
        va="top",
    )

    if rendered_trade:
        plan_text = f"PLAN {rendered_trade['side']} • ENTRY {_fmt(rendered_trade['trigger'])} • SL {_fmt(rendered_trade['stop'])}"
        fig.text(
            0.965, 0.905, plan_text,
            color=GREEN if rendered_trade['side'] == 'LONG' else RED,
            fontsize=7.0, weight='bold', ha='right', va='top',
            bbox=dict(boxstyle='round,pad=0.18', facecolor='#f8fafc', edgecolor=BORDER, linewidth=0.7),
        )
    observed = str(parsed.get("observed_at") or parsed.get("retrieved_at") or "").replace("T", " ").replace("Z", "")
    if "+" in observed:
        observed = observed.split("+")[0]
    fig.text(
        0.965,
        0.944,
        f"{observed[:16]} ICT" if observed else "—",
        color=MUTED,
        fontsize=6.2,
        ha="right",
        va="top",
    )

    fig.text(
        0.035,
        0.035,
        f"CFD {_fmt(current)} • RANGE {high-low:.0f}$ • PROFILE {options['profile_mode'].upper()} • M15 {len(candles)} • M5 {len(m5_candles)}",
        color=MUTED,
        fontsize=6.1,
        va="bottom",
    )
    fig.text(
        0.965,
        0.035,
        f"{'MOBILE FOCUS' if options['mobile'] else 'FULL VIEW'} • M15 CONTEXT + M5 EXECUTION • CFD-NORMALIZED",
        color=MUTED,
        fontsize=6.1,
        ha="right",
        va="bottom",
    )
    if options["show_oi"] and options["profile_mode"] == "oi":
        fig.text(
            0.690 if not options["mobile"] else 0.655,
            0.062,
            "CALL OI  •  PUT OI  •  +ΔOI / -ΔOI",
            color=MUTED,
            fontsize=5.8,
            ha="left",
            va="bottom",
        )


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
