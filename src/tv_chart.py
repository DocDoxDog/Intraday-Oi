"""Standalone TradingView-style XAUUSD chart for Telegram/Discord.

This renderer is intentionally self-contained. It reads only parsed market
evidence plus the canonical execution plan and does not import legacy chart
helpers or recompute trade logic.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea
from matplotlib.patches import Rectangle
from matplotlib.ticker import FuncFormatter, MaxNLocator, MultipleLocator

BG = "#10141c"
GRID = "#293241"
TEXT = "#f3f4f6"
MUTED = "#a7afb9"
UP = "#22c55e"
DOWN = "#f04444"
CALL = "#60a5fa"
PUT = "#fbbf24"
LIVE = "#d7ff3f"
ORANGE = "#fb923c"
GOLD = "#fde047"
GREEN_Z = "#22c55e"
RED_Z = "#ef4444"
SD_COLORS = {1: "#67e8f9", 2: "#c4b5fd", 3: "#f9a8d4"}
ICT = timezone(timedelta(hours=7))

BARS = {"m15": 115, "h1": 115}
TF_LABEL = {"m15": "M15", "h1": "H1"}
MIN_BARS = 30
FUTURE_SLOTS = 18
LEFT_MARGIN = 17
CHART_DPI = 260


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _fmt(value: Any, digits: int = 2) -> str:
    number = _n(value)
    return "n/a" if number is None else f"{number:,.{digits}f}"


def _delivery_snapshot(parsed: dict[str, Any]) -> dict[str, Any]:
    snapshot = parsed.get("delivery_price_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = ((parsed.get("raw_series") or {}).get("delivery_price_snapshot") or {})
    return snapshot if isinstance(snapshot, dict) else {}


def _spot_reference_price(parsed: dict[str, Any]) -> float | None:
    snapshot = _delivery_snapshot(parsed)
    quality = str(snapshot.get("quality_status") or "").upper()
    if quality in {"STALE", "INVALID", "UNAVAILABLE"}:
        return None
    return _n(snapshot.get("price") or parsed.get("spot_reference_price"))


def _rebase_market_state_to_spot_reference(
    state: dict[str, Any],
    parsed: dict[str, Any],
) -> dict[str, Any]:
    """Translate CFD-coordinate OI levels from the analysis anchor to the delivery spot."""
    snapshot = _delivery_snapshot(parsed)
    spot = _spot_reference_price(parsed)
    analysis_cfd = _n(snapshot.get("analysis_cfd_price"))
    if spot is None or analysis_cfd is None:
        return state

    delta = spot - analysis_cfd
    if abs(delta) < 1e-9:
        return state

    rebased = dict(state)
    levels = dict(state.get("levels") or {})
    scalar_level_keys = (
        "resistance_far", "resistance_main", "resistance_current",
        "support_current", "support_main", "support_deep",
        "gamma_wall_up_next", "gamma_wall_down_next",
        "range_low", "range_high", "active_range_low", "active_range_high",
    )
    for key in scalar_level_keys:
        value = _n(levels.get(key))
        if value is not None:
            levels[key] = round(value + delta, 5)
    for key in ("gamma_wall_up_chain", "gamma_wall_down_chain", "structure_up_chain", "structure_down_chain"):
        values = levels.get(key)
        if isinstance(values, list):
            levels[key] = [
                round(number + delta, 5) if (number := _n(value)) is not None else value
                for value in values
            ]
    rebased["levels"] = levels
    for key in ("range_low", "range_high", "active_range_low", "active_range_high"):
        value = _n(state.get(key))
        if value is not None:
            rebased[key] = round(value + delta, 5)
    for key in ("range", "price_range"):
        range_data = state.get(key)
        if isinstance(range_data, dict):
            shifted_range = dict(range_data)
            for bound in ("low", "high", "min", "max"):
                value = _n(shifted_range.get(bound))
                if value is not None:
                    shifted_range[bound] = round(value + delta, 5)
            rebased[key] = shifted_range

    gamma = dict(state.get("gamma") or {})
    for key in (
        "gamma_mean", "gamma_pivot", "gamma_flip",
        "positive_zone", "negative_zone", "call_wall", "put_wall",
    ):
        value = _n(gamma.get(key))
        if value is not None:
            gamma[key] = round(value + delta, 5)

    future = _n(parsed.get("future_price"))
    for key in ("positive_concentrations", "negative_concentrations", "acceleration_zones", "rows"):
        rows = gamma.get(key)
        if not isinstance(rows, list):
            continue
        rebased_rows = []
        for row in rows:
            if not isinstance(row, dict):
                rebased_rows.append(row)
                continue
            item = dict(row)
            strike_futures = _n(item.get("strike_futures"))
            strike_cfd = _n(item.get("strike_cfd"))
            strike = _n(item.get("strike"))
            if strike_futures is not None and future is not None:
                rebased_strike = round(strike_futures - future + spot, 5)
                item["strike_cfd"] = rebased_strike
                if "strike" in item:
                    item["strike"] = rebased_strike
            elif strike_cfd is not None:
                item["strike_cfd"] = round(strike_cfd + delta, 5)
            elif strike is not None:
                item["strike"] = round(strike + delta, 5)
            rebased_rows.append(item)
        gamma[key] = rebased_rows
    rebased["gamma"] = gamma
    return rebased


def _rebase_setups_to_spot_reference(
    setups: list[dict[str, Any]],
    parsed: dict[str, Any],
) -> list[dict[str, Any]]:
    """Rebase chart-only setup geometry to the delivery spot coordinate system."""
    snapshot = _delivery_snapshot(parsed)
    spot = _spot_reference_price(parsed)
    analysis_cfd = _n(snapshot.get("analysis_cfd_price"))
    if spot is None or analysis_cfd is None:
        return setups
    delta = spot - analysis_cfd
    if abs(delta) < 1e-9:
        return setups

    rebased: list[dict[str, Any]] = []
    for setup in setups:
        item = dict(setup)
        for key in ("entry", "stop", "max_chase"):
            value = _n(item.get(key))
            if value is not None:
                item[key] = round(value + delta, 5)
        item["targets"] = [
            round(value + delta, 5) if (value := _n(target)) is not None else target
            for target in (item.get("targets") or [])
        ]
        rebased.append(item)
    return rebased


def implied_sd(
    spot: float | None, iv_pct: float | None, dte_days: float | None
) -> float | None:
    """ATM IV implied 1-sigma move with the same 2-hour 0DTE floor as quant_metrics."""
    if spot is None or iv_pct is None or dte_days is None:
        return None
    if spot <= 0 or iv_pct <= 0 or dte_days <= 0:
        return None
    eff_dte = max(dte_days, 2.0 / 24.0)
    return spot * (iv_pct / 100.0) * math.sqrt(eff_dte / 365.0)


def sd_levels(spot: float | None, sd: float | None) -> dict[int, tuple[float, float]]:
    if spot is None or sd is None or sd <= 0:
        return {}
    return {k: (spot - k * sd, spot + k * sd) for k in (1, 2, 3)}


def _extract_candles(
    parsed: dict[str, Any], timeframe: str, limit: int
) -> list[dict[str, Any]]:
    from datetime import datetime, timedelta, timezone

    ICT = timezone(timedelta(hours=7))
    tech = parsed.get("technical_context") or {}
    ohlcv = tech.get("ohlcv") or (parsed.get("raw_series") or {}).get("ohlcv") or {}
    rows = ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or []
    out: list[dict[str, Any]] = []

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
        if not isinstance(row, dict):
            continue
        o, h, l, c = (_n(row.get(key)) for key in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue

        dt = local_time(row.get("datetime") or row.get("time"))
        if dt is not None:
            weekday = dt.weekday()
            minutes = dt.hour * 60 + dt.minute
            daily_break = 4 * 60 <= minutes < 5 * 60
            weekend = (
                (weekday == 5 and minutes >= 4 * 60)
                or weekday == 6
                or (weekday == 0 and minutes < 5 * 60)
            )
            if daily_break or weekend:
                continue

        if timeframe.lower() == "h1" and (h - l) < 0.25:
            continue
        if h == l and o == c:
            continue

        out.append(
            {
                "datetime": row.get("datetime") or row.get("time") or "",
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": _n(row.get("volume")) or 0.0,
            }
        )
    return out[-limit:]


def _sync_live_candle(candles: list[dict[str, Any]], live_cfd: float | None) -> list[dict[str, Any]]:
    if not candles or live_cfd is None:
        return candles
    last = candles[-1]
    last["close"] = live_cfd
    last["high"] = max(float(last["high"]), live_cfd)
    last["low"] = min(float(last["low"]), live_cfd)
    return candles


def _extract_oi_profile(parsed: dict[str, Any], basis: float) -> list[dict[str, Any]]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or raw.get("oi_profile") or []
    snapshot_price = _spot_reference_price(parsed)
    future = _n(parsed.get("future_price"))
    delivery_basis = future - snapshot_price if future is not None and snapshot_price is not None else basis
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike_cfd = None if snapshot_price is not None else _n(row.get("strike_cfd"))
        if strike_cfd is None:
            strike = _n(row.get("strike"))
            if strike is None:
                continue
            strike_cfd = strike - delivery_basis
        call_oi = (
            _n(row.get("oiCall"))
            if row.get("oiCall") is not None
            else _n(row.get("call"))
        )
        put_oi = (
            _n(row.get("oiPut"))
            if row.get("oiPut") is not None
            else _n(row.get("put"))
        )
        out.append(
            {
                "strike": strike_cfd,
                "call": call_oi or 0.0,
                "put": put_oi or 0.0,
                "call_change": (
                    _n(row.get("call_change"))
                    if row.get("call_change") is not None
                    else _n(row.get("oiCallChange"))
                ),
                "put_change": (
                    _n(row.get("put_change"))
                    if row.get("put_change") is not None
                    else _n(row.get("oiPutChange"))
                ),
                "net_gex": _n(row.get("net_gex") or row.get("aggregate_gex")),
            }
        )
    return sorted(out, key=lambda item: item["strike"])


def _normalise_setup(
    setup: dict[str, Any] | None,
    role: str,
    min_rr: float | None = 1.0,
    *,
    confirmed_hint: bool | None = None,
) -> dict[str, Any] | None:
    if not isinstance(setup, dict):
        return None
    if str(setup.get("status") or "").upper() in {"SKIP", "INVALID", "CANCELLED"}:
        return None

    entry = _n(
        setup.get("entry")
        if setup.get("entry") is not None
        else setup.get("trigger")
        if setup.get("trigger") is not None
        else setup.get("entry_reference")
    )
    stop = _n(setup.get("stop") if setup.get("stop") is not None else setup.get("sl"))
    raw_targets = list(setup.get("targets") or [])
    if not raw_targets:
        raw_targets = [
            setup.get(key)
            for key in ("tp1", "tp2", "tp3", "tp4")
            if setup.get(key) is not None
        ]
    targets = [_n(item) for item in raw_targets[:4]]
    targets = [item for item in targets if item is not None]

    if entry is None or stop is None or not targets:
        return None

    side = str(setup.get("side") or setup.get("direction") or "").upper()
    is_long = side.startswith(("LONG", "BUY"))
    is_short = side.startswith(("SHORT", "SELL"))
    if is_long == is_short:
        return None

    risk = abs(entry - stop)
    if risk <= 0:
        return None
    if is_long and not (stop < entry and all(target > entry for target in targets)):
        return None
    if is_short and not (stop > entry and all(target < entry for target in targets)):
        return None

    targets = sorted(targets, reverse=is_short)
    rr_in = [_n(value) for value in (setup.get("rr") or [])]
    rr = [
        rr_in[index]
        if index < len(rr_in) and rr_in[index] is not None
        else abs(target - entry) / risk
        for index, target in enumerate(targets)
    ]
    if not rr:
        return None
    if min_rr is not None and rr[0] < min_rr:
        return None

    risk_status = str(setup.get("risk_status") or setup.get("risk_gate") or "").upper()
    state = str(setup.get("state") or "").upper()
    execution_ready = bool(setup.get("execution_ready"))
    confirmed = (
        confirmed_hint
        if confirmed_hint is not None
        else (
            execution_ready
            or state in {"CONFIRMED", "TRIGGERED", "ENTERED"}
            or risk_status in {"PASS", "PASSED"}
        )
    )

    order_type = str(
        setup.get("order_type") or ("BUY_STOP" if is_long else "SELL_STOP")
    ).replace("_", " ")
    return {
        "role": role,
        "side": "LONG" if is_long else "SHORT",
        "order_type": order_type,
        "entry": entry,
        "stop": stop,
        "targets": targets,
        "rr": rr,
        "risk_status": risk_status,
        "execution_ready": execution_ready,
        "confirmed": confirmed,
    }


def extract_setups(
    parsed: dict[str, Any],
    ai_result: dict[str, Any] | None = None,
    min_rr: float | None = 1.0,
) -> list[dict[str, Any]]:
    """Read only the canonical execution plan; never rebuild a plan for the chart."""
    ai_result = ai_result or {}
    plan = (
        (ai_result.get("trade_plan") or {}).get("execution_plan")
        or ai_result.get("execution_plan")
        or ((parsed.get("raw_series") or {}).get("canonical_execution_plan") or {})
    )
    out: list[dict[str, Any]] = []
    plan_permission = str(plan.get("trade_permission") or "").upper()
    plan_state = str(plan.get("state") or "").upper()
    plan_confirmed = (
        plan_state in {"CONFIRMED", "TRIGGERED", "ENTERED"}
        and plan_permission == "ENTER_CONDITION_SATISFIED"
    )

    for index, order in enumerate(plan.get("pending_orders") or []):
        item = _normalise_setup(
            order,
            "PRIMARY" if str(order.get("role") or "").upper().startswith("PRIMARY") else "ALT",
            min_rr=min_rr,
            confirmed_hint=plan_confirmed,
        )
        if item is not None:
            out.append(item)

    if out:
        return out[:2]

    for key, role in (("primary_setup", "PRIMARY"), ("alternative_setup", "ALT")):
        item = _normalise_setup(
            plan.get(key),
            role,
            min_rr=min_rr,
            confirmed_hint=plan_confirmed,
        )
        if item is not None:
            out.append(item)
    return out[:2]


def _ict_label(raw: Any, with_date: bool) -> str:
    text = str(raw or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(text[:19], fmt).replace(tzinfo=timezone.utc)
            dt = dt.astimezone(ICT)
            return dt.strftime("%d %b") if with_date else dt.strftime("%H:%M")
        except ValueError:
            continue
    return text[:10]


def _ict_date(raw: Any) -> str:
    text = str(raw or "").strip().replace("T", " ")
    try:
        dt = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone(ICT).strftime("%Y-%m-%d")
    except ValueError:
        return text[:10]


def _active_range_bounds(state: dict[str, Any]) -> tuple[float | None, float | None]:
    """Return the source-bound active consolidation range when available."""
    levels = state.get("levels") or {}
    range_data = state.get("range") or state.get("price_range") or {}
    low = _n(
        state.get("range_low")
        if state.get("range_low") is not None
        else range_data.get("low")
        if isinstance(range_data, dict) and range_data.get("low") is not None
        else levels.get("support_current")
    )
    high = _n(
        state.get("range_high")
        if state.get("range_high") is not None
        else range_data.get("high")
        if isinstance(range_data, dict) and range_data.get("high") is not None
        else levels.get("resistance_current")
    )
    if low is None or high is None or high <= low:
        return None, None
    return low, high


def _price_window(
    candles: list[dict[str, Any]],
    current: float | None,
    sd: float | None,
    setups: list[dict[str, Any]],
    *,
    timeframe: str = "m15",
    direction: str = "SIDEWAYS",
    down_1sd: float | None = None,
    up_1sd: float | None = None,
) -> tuple[float, float]:
    """Keep price action readable; distant IV/OI SD values stay in the header."""
    candle_low = min(row["low"] for row in candles)
    candle_high = max(row["high"] for row in candles)
    if current is not None:
        candle_low = min(candle_low, current)
        candle_high = max(candle_high, current)
    candle_span = max(candle_high - candle_low, 1.0)
    direction = str(direction or "SIDEWAYS").upper()
    if direction == "BULLISH":
        up_share, down_share = 0.60, 0.40
    elif direction == "BEARISH":
        up_share, down_share = 0.40, 0.60
    else:
        up_share = down_share = 0.50
    if timeframe == "m15":
        span = max(candle_span * 1.45, 55.0)
        if candle_span <= 85.0 / 1.45:
            span = min(span, 85.0)
    else:
        span = max(candle_span * 1.35, 130.0)
        if candle_span <= 170.0 / 1.35:
            span = min(span, 170.0)
    center = current if current is not None else (candle_low + candle_high) / 2.0
    low = center - span * down_share
    high = center + span * up_share
    low = min(low, candle_low)
    high = max(high, candle_high)
    if high - low < span:
        deficit = span - (high - low)
        low -= deficit * down_share
        high += deficit * up_share
    if current is not None:
        proximity = span * 0.20
        for setup in setups:
            for level in (setup["entry"], setup["stop"], *setup["targets"][:2]):
                if abs(level - current) <= span + proximity:
                    low = min(low, level)
                    high = max(high, level)
    return low, high
def _label_y(level: float, low: float, high: float, margin_ratio: float = 0.014) -> float:
    span = max(high - low, 1.0)
    margin = span * margin_ratio
    return min(max(level, low + margin), high - margin)


def _draw_candles(ax: Any, candles: list[dict[str, Any]]) -> None:
    for index, row in enumerate(candles):
        color = UP if row["close"] >= row["open"] else DOWN
        ax.plot(
            [index, index],
            [row["low"], row["high"]],
            color=color,
            linewidth=1.15,
            zorder=4,
            solid_capstyle="butt",
        )
        body_low, body_high = sorted((row["open"], row["close"]))
        ax.add_patch(
            Rectangle(
                (index - 0.35, body_low),
                0.70,
                max(body_high - body_low, 0.06),
                facecolor=color,
                edgecolor=color,
                linewidth=0.5,
                zorder=5,
            )
        )


def _tag(
    ax: Any,
    x: float,
    y: float,
    text: str,
    color: str,
    *,
    fg: str = "white",
    ha: str = "center",
    va: str = "center",
    fs: float = 7.2,
    alpha: float = 1.0,
    edge: str | None = None,
    dy: float = 0.0,
) -> None:
    ax.annotate(
        text,
        (x, y),
        xytext=(0, dy),
        textcoords="offset points",
        color=fg,
        fontsize=fs,
        fontweight="bold",
        ha=ha,
        va=va,
        zorder=15,
        annotation_clip=False,
        bbox=dict(
            boxstyle="round,pad=0.22,rounding_size=0.25",
            facecolor=color,
            edgecolor=edge or color,
            linewidth=0.6,
            alpha=alpha,
        ),
    )


def _oi_1sd_bounds(parsed: dict[str, Any], current: float | None, sd: float | None) -> tuple[float | None, float | None]:
    if current is None or sd is None or sd <= 0:
        return None, None
    raw = parsed.get("raw_series") or {}
    cfg = raw.get("market_story_chart") or {}
    locked = cfg.get("oi_sd_lock") or cfg.get("oi_3sd_lock") or {}
    levels = locked.get("levels") if isinstance(locked.get("levels"), dict) else locked
    lower = _n(locked.get("expected_range_lower") or levels.get("expected_range_lower") or levels.get("-1SD"))
    upper = _n(locked.get("expected_range_upper") or levels.get("expected_range_upper") or levels.get("+1SD"))
    if lower is not None and upper is not None and lower < upper:
        return lower, upper
    state = raw.get("market_state") or {}
    decision = state.get("decision") or state.get("decision_framework") or {}
    bias = str(decision.get("structural_bias") or decision.get("bias") or "").upper()
    technical = parsed.get("technical_context") or {}
    h1 = str(((technical.get("timeframes") or {}).get("h1") or {}).get("trend") or "").upper()
    h4 = str(((technical.get("timeframes") or {}).get("h4") or {}).get("trend") or "").upper()
    bias = bias if bias in {"BULLISH", "BEARISH"} else (h1 if h1 in {"BULLISH", "BEARISH"} else h4)
    if bias == "BULLISH": return current - (2.0 * sd * 0.35), current + (2.0 * sd * 0.65)
    if bias == "BEARISH": return current - (2.0 * sd * 0.65), current + (2.0 * sd * 0.35)
    return current - sd, current + sd


def _draw_setup(
    ax: Any,
    setup: dict[str, Any],
    x0: float,
    width: float,
    low: float,
    high: float,
    *,
    timeframe: str = "m15",
) -> None:
    is_long = setup["side"] == "LONG"
    primary = setup["role"] == "PRIMARY"
    confirmed = bool(setup.get("confirmed"))
    scale = 1.0 if primary else 0.55
    entry = setup["entry"]
    stop = setup["stop"]
    targets = setup["targets"]
    rr = setup["rr"]

    boundary_style = "solid" if confirmed else "dashed"
    box_alpha = 0.12 if confirmed else 0.22
    line_alpha = scale if confirmed else max(0.58, scale * 0.80)

    def zone(y0: float, y1: float, color: str, alpha: float) -> None:
        ax.add_patch(
            Rectangle(
                (x0, min(y0, y1)),
                width,
                abs(y1 - y0),
                facecolor=color,
                edgecolor=color,
                linewidth=0.65,
                linestyle=boundary_style,
                alpha=alpha * scale,
                zorder=2,
            )
        )

    zone(entry, targets[0], UP, box_alpha)
    zone(entry, stop, DOWN, box_alpha)

    for previous, target in zip(targets[:-1], targets[1:3]):
        if low <= target <= high:
            zone(previous, target, UP, 0.08 if confirmed else 0.12)

    for level, color in ((entry, "#b2b5be"), (targets[0], UP), (stop, DOWN)):
        ax.plot(
            [x0, x0 + width],
            [level, level],
            color=color,
            linewidth=1.15,
            alpha=line_alpha,
            linestyle=boundary_style,
            zorder=7,
        )

    cx = x0 + width / 2.0
    tp1_close_to_entry = abs(targets[0] - entry) < 12.0
    h1_tp1 = str(timeframe).lower() == "h1" and tp1_close_to_entry
    _tag(
        ax,
        cx,
        targets[0],
        f"TP1 {_fmt(targets[0])}  {rr[0]:.2f}R",
        UP,
        va=("bottom" if is_long else "top") if h1_tp1 else ("bottom" if not is_long else "top"),
        dy=(9 if is_long else -9) if h1_tp1 else (4 if not is_long else -4),
        alpha=0.95,
    )
    risk_points = abs(entry - stop)
    risk_span = max(high - low, 1.0)
    thin_risk = risk_points / risk_span < 0.025
    _tag(
        ax,
        cx,
        stop,
        f"SL {_fmt(stop)}  ({risk_points:.1f})",
        DOWN,
        va=("bottom" if is_long else "top") if thin_risk else ("top" if not is_long else "bottom"),
        dy=(8 if is_long else -8) if thin_risk else (-4 if not is_long else 4),
        alpha=0.95,
    )
    _tag(
        ax,
        cx,
        entry,
        f"{setup['order_type']} {_fmt(entry)}",
        "#2a2e39",
        fg=TEXT,
        edge="#b2b5be",
        fs=7.0,
        alpha=0.95,
    )

    for index, (target, reward_risk) in enumerate(zip(targets[1:4], rr[1:4]), start=2):
        if not low <= target <= high:
            continue
        ax.plot(
            [x0, x0 + width],
            [target, target],
            color=UP,
            linewidth=0.8,
            linestyle=(0, (3, 3)),
            alpha=0.9,
            zorder=7,
        )
        ax.annotate(
            f"TP{index} {_fmt(target)}  {reward_risk:.2f}R",
            (x0 + width - 0.3, target),
            xytext=(0, 3 if is_long else -3),
            textcoords="offset points",
            color="#ffffff",
            fontsize=7.2,
            fontweight="bold",
            ha="right",
            va="bottom" if is_long else "top",
            zorder=16,
            annotation_clip=False,
            bbox=dict(
                boxstyle="round,pad=0.12",
                facecolor="#15803d",
                edgecolor="#15803d",
                linewidth=0.5,
                alpha=0.92,
            ),
        )

    top_edge = max(entry, stop, *targets)
    chip_color = UP if is_long else DOWN
    chip_text = f"{setup['role']} {setup['side']}" + ("" if confirmed else " · PENDING")
    ax.annotate(
        chip_text,
        (x0 + 0.25, top_edge),
        xytext=(0, 7),
        textcoords="offset points",
        color=chip_color,
        fontsize=7.8,
        fontweight="bold",
        ha="left",
        va="bottom",
        zorder=17,
        annotation_clip=False,
        bbox=dict(
            boxstyle="round,pad=0.12",
            facecolor=BG,
            edgecolor=chip_color,
            linewidth=0.55,
            linestyle=boundary_style,
            alpha=0.96,
        ),
    )

def _draw_oi_profile(
    px: Any,
    rows: list[dict[str, Any]],
    low: float,
    high: float,
) -> None:
    rows = [row for row in rows if low <= float(row["strike"]) <= high]
    if not rows:
        return

    strikes = sorted(float(row["strike"]) for row in rows)
    gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b - a > 0]
    step = min(gaps) if gaps else 5.0
    height = max(step * 0.34, 1.0)
    max_oi = max(
        max(float(row.get("call") or 0.0), float(row.get("put") or 0.0))
        for row in rows
    ) or 1.0

    # Tight OI panel: both profiles stay anchored at the right spine and
    # extend left without creating a large empty black gutter.
    px.set_xlim(-max_oi * 1.35, 0.0)
    _draw_net_gex_spline(px, rows, max_oi)
    px.axvline(0, color=TEXT, linewidth=1.05, alpha=0.70, zorder=2)

    for row in rows:
        y = float(row["strike"])
        call_oi = float(row.get("call") or 0.0)
        put_oi = float(row.get("put") or 0.0)
        if call_oi > 0:
            px.barh(
                y + height * 0.48,
                -call_oi,
                height=height,
                left=0,
                color="#60a5fa",
                alpha=0.96,
                zorder=3,
            )
        if put_oi > 0:
            px.barh(
                y - height * 0.48,
                -put_oi,
                height=height,
                left=0,
                color="#fbbf24",
                alpha=0.96,
                zorder=3,
            )

    # Strike labels live directly on the right price spine.
    display_strikes = strikes
    if len(display_strikes) > 32:
        stride = max(1, math.ceil(len(display_strikes) / 32))
        display_strikes = display_strikes[::stride]
        if strikes[-1] not in display_strikes:
            display_strikes.append(strikes[-1])

    px.yaxis.tick_right()
    px.tick_params(
        axis="y", left=False, right=True, labelleft=False, labelright=True,
        colors="#e2e8f0", labelsize=8.5, length=3, pad=3,
    )
    px.yaxis.set_major_locator(MultipleLocator(10.0))
    px.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))

    # Combined OI/ΔOI label sits immediately left of the longer bar.
    ranked = sorted(
        rows,
        key=lambda row: (float(row.get("call") or 0.0) + float(row.get("put") or 0.0)),
        reverse=True,
    )[:18]
    label_gap = max((high - low) * 0.036, step * 1.2)
    chosen: list[float] = []
    for row in ranked:
        strike = float(row["strike"])
        if all(abs(strike - existing) >= label_gap for existing in chosen):
            chosen.append(strike)

    for strike in sorted(chosen):
        row = min(rows, key=lambda item: abs(float(item["strike"]) - strike))
        call_value = int(round(float(row.get("call") or 0.0)))
        put_value = int(round(float(row.get("put") or 0.0)))
        call_change = _n(row.get("call_change"))
        put_change = _n(row.get("put_change"))
        longest = max(call_value, put_value, 1)
        call_delta = f"{call_change:+.0f}" if call_change is not None else "—"
        put_delta = f"{put_change:+.0f}" if put_change is not None else "—"
        def _delta_color(value: float | None) -> str:
            if value is None or abs(value) < 0.5:
                return "#64748b"
            return "#4ade80" if value > 0 else "#f87171"

        children = [TextArea(
            f"C {call_value}",
            textprops={"color": "#eef2f7", "fontsize": 6.8, "fontweight": "bold"},
        )]
        if call_change is not None:
            children.append(TextArea(
                f" {call_change:+.0f}",
                textprops={"color": _delta_color(call_change), "fontsize": 6.8, "fontweight": "bold"},
            ))
        children.append(TextArea(
            f" · P {put_value}",
            textprops={"color": "#eef2f7", "fontsize": 6.8, "fontweight": "bold"},
        ))
        if put_change is not None:
            children.append(TextArea(
                f" {put_change:+.0f}",
                textprops={"color": _delta_color(put_change), "fontsize": 6.8, "fontweight": "bold"},
            ))
        delta_box = HPacker(children=children, align="center", sep=1.5, mode="fixed")
        label_box = AnnotationBbox(
            delta_box,
            (-longest * 1.04, strike),
            xybox=(0, 0),
            xycoords="data",
            boxcoords="offset points",
            box_alignment=(1.0, 0.5),
            frameon=True,
            bboxprops=dict(
                boxstyle="round,pad=0.16",
                facecolor=BG,
                edgecolor=GRID,
                linewidth=0.45,
                alpha=0.95,
            ),
            pad=0.0,
            zorder=12,
        )
        label_box.set_clip_on(True)
        px.add_artist(label_box)





def _draw_flow_guides(ax: Any, candles: list[dict[str, Any]], timeframe: str) -> None:
    """Subtle session VWAP + EMA21 guides behind price action."""
    if str(timeframe).lower() not in {"m15", "h1"} or len(candles) < 3:
        return
    ema = None
    alpha_ema = 2.0 / 22.0
    session_pv = 0.0
    session_vol = 0.0
    previous_session = None
    vwap_values = []
    ema_values = []
    for row in candles:
        close = float(row["close"])
        typical = (float(row["high"]) + float(row["low"]) + close) / 3.0
        volume = max(float(row.get("volume") or 0.0), 0.0)
        session = _ict_date(row.get("datetime"))
        if session != previous_session:
            session_pv = 0.0
            session_vol = 0.0
            previous_session = session
        session_pv += typical * volume
        session_vol += volume
        vwap_values.append(session_pv / session_vol if session_vol > 0 else typical)
        ema = close if ema is None else (alpha_ema * close + (1.0 - alpha_ema) * ema)
        ema_values.append(ema)
    xs = list(range(len(candles)))
    ax.plot(xs, vwap_values, color="#f8fafc", linewidth=0.85, linestyle=(0, (3, 4)),
            alpha=0.50, antialiased=True, zorder=2.5)
    ax.plot(xs, ema_values, color="#38bdf8", linewidth=1.1,
            alpha=0.45, antialiased=True, zorder=2.6)


def _cubic_spline_points(points: list[tuple[float, float]], samples_per_segment: int = 8) -> list[tuple[float, float]]:
    """Piecewise cubic Hermite interpolation without a SciPy dependency."""
    if len(points) < 3:
        return points
    points = sorted(points)
    out = []
    for index in range(len(points) - 1):
        x0, y0 = points[max(0, index - 1)]
        x1, y1 = points[index]
        x2, y2 = points[index + 1]
        x3, y3 = points[min(len(points) - 1, index + 2)]
        dt = max(x2 - x1, 1e-9)
        m1 = (y2 - y0) / max(x2 - x0, 1e-9)
        m2 = (y3 - y1) / max(x3 - x1, 1e-9)
        for step in range(samples_per_segment):
            t = step / float(samples_per_segment)
            h00 = 2*t**3 - 3*t**2 + 1
            h10 = t**3 - 2*t**2 + t
            h01 = -2*t**3 + 3*t**2
            h11 = t**3 - t**2
            y = h00*y1 + h10*dt*m1 + h01*y2 + h11*dt*m2
            x = x1 + (x2 - x1) * t
            out.append((x, y))
    out.append(points[-1])
    return out


def _draw_net_gex_spline(px: Any, rows: list[dict[str, Any]], max_oi: float) -> None:
    usable = [(float(row["strike"]), float(row.get("net_gex") or 0.0))
              for row in rows if row.get("net_gex") is not None]
    if len(usable) < 3:
        return
    max_abs = max(abs(value) for _, value in usable) or 1.0
    points = [(strike, -(gex / max_abs) * max_oi * 0.82) for strike, gex in usable]
    curve = _cubic_spline_points(points, samples_per_segment=10)
    px.plot([x for _, x in curve], [y for y, _ in curve], color="#5eead4",
            linewidth=1.15, alpha=0.78, antialiased=True, zorder=8)

def _draw_gamma_blocks(ax: Any, state: dict[str, Any], low: float, high: float) -> None:
    gamma = state.get("gamma") or {}
    positive = list(gamma.get("positive_concentrations") or [])
    negative = list(gamma.get("negative_concentrations") or [])

    if not positive and not negative:
        for row in gamma.get("rows") or []:
            strike = _n(row.get("strike_cfd") or row.get("strike"))
            gex = _n(row.get("net_gex"))
            if strike is None or gex is None or not low <= strike <= high:
                continue
            target = positive if gex > 0 else negative
            target.append({"strike_cfd": strike, "aggregate_gex": gex})

    for label, rows, fill, text_color in (
        ("+GAMMA", positive, GREEN_Z, GREEN_Z),
        ("-GAMMA", negative, RED_Z, RED_Z),
    ):
        rows = sorted(
            (
                (_n(row.get("strike_cfd") or row.get("strike")), abs(_n(row.get("aggregate_gex") or row.get("net_gex")) or 0.0))
                for row in rows
                if isinstance(row, dict)
            ),
            key=lambda item: item[1],
            reverse=True,
        )
        for strike, _ in rows[:4]:
            if strike is None or not low <= strike <= high:
                continue
            ax.axhspan(
                max(low, strike - 3.0),
                min(high, strike + 3.0),
                color=fill,
                alpha=0.24,
                zorder=1,
            )
            band_low = max(low, strike - 3.0)
            band_high = min(high, strike + 3.0)
            ax.axhline(
                band_low,
                color=text_color,
                linewidth=1.05,
                alpha=0.80,
                zorder=2,
            )
            ax.axhline(
                band_high,
                color=text_color,
                linewidth=0.9,
                alpha=0.70,
                zorder=2,
            )
            ax.text(
                0.02 if label == "+GAMMA" else 0.18,
                _label_y(strike, low, high),
                f"{label} {_fmt(strike)}",
                transform=ax.get_yaxis_transform(),
                color=TEXT,
                fontsize=7.8,
                fontweight="bold",
                ha="left",
                va="center",
                bbox=dict(
                    boxstyle="round,pad=0.13",
                    facecolor=text_color,
                    edgecolor=text_color,
                    linewidth=0.55,
                    alpha=0.95,
                ),
                zorder=13,
            )


def _draw_structure_lines(
    ax: Any,
    state: dict[str, Any],
    low: float,
    high: float,
    current: float | None,
) -> None:
    levels = state.get("levels") or {}
    gamma = state.get("gamma") or {}

    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    resistance = _n(levels.get("resistance_current"))
    support = _n(levels.get("support_current"))

    # Fix #3: one line when RES/WALL are the exact same structural price.
    call_put_cluster = (
        call_wall is not None
        and put_wall is not None
        and abs(call_wall - put_wall) <= 0.25
    )

    seen: set[str] = set()
    specs: list[tuple[str, float | None, str, str]] = []
    if call_put_cluster:
        specs.append(("WALL", call_wall, GOLD, "solid"))
    else:
        specs.extend(
            [
                ("C-WALL", call_wall, CALL, "solid"),
                ("P-WALL", put_wall, PUT, "solid"),
            ]
        )
    specs.append(("FLIP", gamma_flip, ORANGE, "solid"))
    # Main LIVE badge is drawn on the right price spine; keep the left gutter marker only.

    if support is not None and not (
        put_wall is not None and abs(support - put_wall) <= 0.25
    ):
        specs.append(("SUP", support, PUT, "dashed"))
    if resistance is not None and not (
        call_wall is not None and abs(resistance - call_wall) <= 0.25
    ):
        specs.append(("RES", resistance, CALL, "dashed"))

    # ACTIVE RANGE has a visible pill at its upper boundary and its text
    # includes the lower boundary. Reserve both levels so SUP/RES labels do
    # not sit directly on top of that annotation.
    range_low, range_high = _active_range_bounds(state)
    used_label_levels: list[float] = [
        level
        for level in (range_low, range_high)
        if level is not None and low <= level <= high
    ]
    min_gap = max((high - low) * 0.038, 0.75)
    # ACTIVE RANGE text contains both boundaries, so reserve a wider vertical
    # footprint than the line itself; this prevents SUP/RES pills from touching
    # the range label when support sits on the lower boundary.
    range_text_gap = max((high - low) * 0.065, 1.5)
    for label, level, color, style in specs:
        if level is None or not low <= level <= high:
            continue
        if label in seen:
            continue
        seen.add(label)
        label_level = _label_y(level, low, high, margin_ratio=0.02)
        for existing in used_label_levels:
            gap = range_text_gap if existing in {range_low, range_high} else min_gap
            if abs(label_level - existing) < gap:
                candidate = min(high - min_gap, existing + gap)
                if abs(candidate - label_level) < 1e-9:
                    candidate = max(low + min_gap, existing - gap)
                label_level = candidate
        used_label_levels.append(label_level)
        ax.axhline(
            level,
            color=color,
            linewidth=1.65 if label in {"FLIP", "WALL"} else 1.05,
            linestyle="--" if style == "dashed" else "-",
            alpha=0.96,
            zorder=6 if label != "LIVE" else 8,
        )
        ax.annotate(
            f"{label} {_fmt(level)}",
            (0.015, label_level),
            xytext=(0, 0),
            textcoords="offset points",
            transform=ax.get_yaxis_transform(),
            color=color,
            fontsize=8.2,
            fontweight="bold",
            ha="left",
            va="bottom" if label != "LIVE" else "top",
            bbox={
                "boxstyle": "round,pad=0.12",
                "facecolor": BG,
                "edgecolor": color,
                "linewidth": 0.55,
                "alpha": 0.95,
            },
            zorder=16,
        )


def _draw_header(fig: Any, parsed: dict[str, Any], timeframe: str) -> None:
    snapshot = _delivery_snapshot(parsed)
    spot_reference = _spot_reference_price(parsed)
    cfd_equivalent = _n(parsed.get("cfd_price"))
    current = spot_reference if spot_reference is not None else cfd_equivalent
    future = _n(parsed.get("future_price"))
    basis = future - current if spot_reference is not None and future is not None else _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol"))
    dte = _n(parsed.get("dte"))
    observed = str(
        snapshot.get("market_timestamp")
        if spot_reference is not None and snapshot.get("market_timestamp")
        else parsed.get("observed_at") or parsed.get("retrieved_at") or ""
    )
    try:
        dt = datetime.fromisoformat(observed.replace("Z", "+00:00")).astimezone(ICT)
        time_label = dt.strftime("%H:%M")
        date_label = dt.strftime("%d %b %Y")
    except (TypeError, ValueError):
        time_label, date_label = "--:--", "--"

    fig.text(
        0.015,
        0.965,
        f"GOLD MARKET — {time_label} ICT",
        color=TEXT,
        fontsize=16.5,
        fontweight="bold",
        va="top",
    )
    sd = implied_sd(current, iv, dte)
    down_1sd, up_1sd = _oi_1sd_bounds(parsed, current, sd)
    oi_label = f"OI 1SD {_fmt(down_1sd, 1)} / {_fmt(up_1sd, 1)}" if down_1sd is not None and up_1sd is not None else f"OI 1SD {_fmt(sd)}"
    if spot_reference is not None:
        price_line = (
            f"XAU/USD SPOT REF {_fmt(spot_reference)}  ·  CFD-EQUIV {_fmt(cfd_equivalent)}"
            f"  ·  FUT {_fmt(future)}  ·  FUT-SPOT BASIS {_fmt(basis)}"
            f"  ·  {oi_label}  ·  IV {_fmt(iv)}%  ·  DTE {_fmt(dte)}"
        )
        source = str(snapshot.get("source") or "unknown").upper()
        endpoint = str(snapshot.get("source_endpoint") or "").upper()
        quality = str(snapshot.get("quality_status") or "UNKNOWN").upper()
        snapshot_id = str(snapshot.get("snapshot_id") or "NO-ID")[:10]
        reference_meta = (
            f"SPOT REF SOURCE {source}/{endpoint}  ·  "
            f"SNAPSHOT {snapshot_id}  ·  {quality}  ·  NOT BROKER EXECUTION QUOTE"
        )
        meta_color = ORANGE if quality != "FRESH" else MUTED
    else:
        price_line = (
            f"CFD-EQUIV {_fmt(cfd_equivalent)}  ·  FUT {_fmt(future)}"
            f"  ·  BASIS {_fmt(basis)}  ·  {oi_label}  ·  IV {_fmt(iv)}%  ·  DTE {_fmt(dte)}"
        )
        reference_meta = "LIVE SPOT REFERENCE UNAVAILABLE — CFD-EQUIVALENT ANCHOR SHOWN"
        meta_color = ORANGE

    fig.text(
        0.015, 0.929, price_line,
        color="#eef2f7", fontsize=11.2, fontweight="bold", va="top",
    )
    fig.text(
        0.015, 0.902, reference_meta,
        color=meta_color, fontsize=7.8, fontweight="bold", va="top",
    )
    fig.text(0.985, 0.965, f"{date_label}  ·  {TF_LABEL[timeframe]}", color=MUTED, fontsize=8.0, fontweight="bold", ha="right", va="top")


def render_tv_chart(
    parsed: dict[str, Any],
    timeframe: str = "m15",
    ai_result: dict[str, Any] | None = None,
) -> bytes:
    timeframe = str(timeframe or "m15").lower()
    if timeframe not in BARS:
        raise ValueError(f"TV_CHART_UNSUPPORTED_TIMEFRAME:{timeframe}")

    candles = _extract_candles(parsed, timeframe, BARS[timeframe])
    if len(candles) < MIN_BARS:
        raise ValueError(f"TV_CHART_{timeframe.upper()}_NOT_ENOUGH_CANDLES:{len(candles)}")

    spot_reference = _spot_reference_price(parsed)
    current = spot_reference or _n(parsed.get("cfd_price")) or _n(parsed.get("spot_price")) or candles[-1]["close"]
    _sync_live_candle(candles, current)
    futures = _n(parsed.get("future_price"))
    basis = futures - current if spot_reference is not None and futures is not None else _n((parsed.get("price_conversion") or {}).get("used_diff"))
    if basis is None:
        basis = _n(parsed.get("basis_diff"))
    if basis is None and futures is not None:
        basis = futures - current

    iv = _n(parsed.get("vol"))
    dte = _n(parsed.get("dte"))
    sd = implied_sd(current, iv, dte)
    down_1sd, up_1sd = _oi_1sd_bounds(parsed, current, sd)
    setups = extract_setups(parsed, ai_result=ai_result, min_rr=None)
    setups = _rebase_setups_to_spot_reference(setups, parsed)
    oi_direction = str(
        ((parsed.get("raw_series") or {}).get("market_story_chart") or {})
        .get("oi_sd_lock", {}).get("direction")
        or "SIDEWAYS"
    ).upper()
    low, high = _price_window(
        candles, current, sd, setups,
        timeframe=timeframe,
        direction=oi_direction,
        down_1sd=down_1sd,
        up_1sd=up_1sd,
    )

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    display_state = _rebase_market_state_to_spot_reference(state, parsed)
    profile = _extract_oi_profile(parsed, basis or 0.0)

    fig = plt.figure(figsize=(18.0, 11.5), dpi=CHART_DPI, facecolor=BG)
    ax = fig.add_axes([0.012, 0.085, 0.790, 0.80], facecolor=BG)
    px = fig.add_axes([0.805, 0.085, 0.150, 0.80], sharey=ax, facecolor=BG)
    price_scale = fig.add_axes([0.958, 0.085, 0.030, 0.80], sharey=ax, facecolor=BG)

    for axis in (ax, px):
        for spine in axis.spines.values():
            spine.set_visible(False)
        axis.set_axisbelow(True)
        axis.grid(axis="y", color=GRID, linewidth=0.48, alpha=0.52)

    _draw_header(fig, parsed, timeframe)

    count = len(candles)
    # Reserve a dedicated future lane for the execution plan. Historical candles
    # always end before this lane begins.
    ax.set_xlim(-LEFT_MARGIN, count + FUTURE_SLOTS)
    ax.set_ylim(low, high)
    ax.tick_params(axis="x", colors=TEXT, labelsize=7.6, length=0, pad=3)
    ax.yaxis.tick_left()
    ax.tick_params(
        axis="y",
        left=True,
        labelleft=True,
        right=False,
        labelright=False,
        colors="#e2e8f0",
        labelsize=8.5,
        length=3,
        pad=4,
    )
    ax.yaxis.set_major_locator(MultipleLocator(10.0))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    ax.grid(axis="x", color=GRID, linewidth=0.45, alpha=0.46)

    px.tick_params(axis="x", bottom=False, labelbottom=False)
    px.yaxis.tick_right()
    px.tick_params(
        axis="y",
        left=False,
        right=True,
        labelleft=False,
        labelright=True,
        colors="#e2e8f0",
        labelsize=8.0,
        length=3,
        pad=3,
    )
    px.axvline(0, color="#566273", linewidth=1.05, alpha=0.80, zorder=2)

    for spine in price_scale.spines.values():
        spine.set_visible(False)
    price_scale.spines["right"].set_visible(True)
    price_scale.spines["right"].set_color("#394352")
    price_scale.spines["right"].set_linewidth(1.0)
    price_scale.tick_params(
        axis="y", right=True, labelright=True, left=False, labelleft=False,
        colors="#e2e8f0", labelsize=8.5, length=3, pad=4,
    )
    price_scale.yaxis.set_major_locator(MultipleLocator(5.0))
    price_scale.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    price_scale.tick_params(axis="x", bottom=False, top=False, labelbottom=False, labeltop=False)

    _draw_flow_guides(ax, candles, timeframe)
    _draw_candles(ax, candles)
    _draw_gamma_blocks(ax, display_state, low, high)
    _draw_structure_lines(ax, display_state, low, high, current)

    range_low, range_high = _active_range_bounds(display_state)
    if range_low is not None and range_high is not None:
        visible_low = max(low, range_low)
        visible_high = min(high, range_high)
        if visible_low < visible_high:
            ax.axhspan(visible_low, visible_high, color="#38bdf8", alpha=0.06, zorder=0)
            ax.axhline(range_low, color="#38bdf8", linewidth=0.78, linestyle=(0, (4, 4)), alpha=0.68, zorder=2)
            ax.axhline(range_high, color="#38bdf8", linewidth=0.78, linestyle=(0, (4, 4)), alpha=0.68, zorder=2)
            # Keep the range badge out of the left structural-label gutter.
            # SUP/RES pills live at x≈0.015; the range badge starts farther right
            # so identical levels remain readable on narrow mobile renders.
            ax.annotate(
                f"ACTIVE RANGE {_fmt(range_low)} – {_fmt(range_high)}",
                (0.20, range_high),
                xytext=(0, 3),
                textcoords="offset points",
                transform=ax.get_yaxis_transform(),
                color="#7dd3fc",
                fontsize=6.3,
                fontweight="bold",
                ha="left",
                va="bottom",
                bbox=dict(boxstyle="round,pad=0.10", facecolor=BG, edgecolor="#38bdf8", linewidth=0.45, alpha=0.92),
                zorder=17,
            )

    # TradingView-style watermark: quiet enough to sit behind the evidence map.
    ax.text(
        0.53,
        0.50,
        f"XAUUSD · {TF_LABEL[timeframe]} · CFD",
        transform=ax.transAxes,
        color="#ffffff",
        alpha=0.075,
        fontsize=22,
        fontweight="bold",
        ha="center",
        va="center",
        zorder=0,
    )

    # SD is an expected-move magnitude; OI 1SD uses directional bounds.
    for k, (minus, plus) in sd_levels(current, sd).items():
        pairs = ((down_1sd, "-"), (up_1sd, "+")) if k == 1 and down_1sd is not None and up_1sd is not None else ((minus, "-"), (plus, "+"))
        for value, sign in pairs:
            if not low <= value <= high:
                continue
            ax.axhline(
                value,
                color=SD_COLORS[k],
                linewidth=0.95,
                linestyle=(0, (5, 4)),
                alpha=0.78,
                zorder=1,
            )
            ax.annotate(
                f"{sign}{k}SD {_fmt(value)}",
                (0.40, value),
                transform=ax.get_yaxis_transform(),
                color=SD_COLORS[k],
                fontsize=6.4,
                fontweight="bold",
                ha="left",
                va="bottom",
                bbox=dict(
                    boxstyle="round,pad=0.08",
                    facecolor=BG,
                    edgecolor="none",
                    alpha=0.84,
                ),
                zorder=14,
            )

    # Trade plans live only in the future area, immediately after the latest candle.
    # This is intentionally independent of historical candle x-coordinates.
    box_x0 = count + 1.5
    box_width = FUTURE_SLOTS - 3.0
    for setup in setups[:2]:
        _draw_setup(
            ax,
            setup,
            box_x0,
            box_width,
            low,
            high,
            timeframe=timeframe,
        )

    # Current price marker in the main chart.
    if current is not None and low <= current <= high:
        ax.axhline(current, color=LIVE, linewidth=1.9, alpha=1.0, zorder=20)
        px.axhline(current, color=LIVE, linewidth=1.4, alpha=0.92, zorder=20)
        price_scale.axhline(current, color=LIVE, linewidth=1.45, alpha=1.0, zorder=20)
        price_scale.text(
            0.01,
            current,
            f" {_fmt(current)} ",
            transform=price_scale.get_yaxis_transform(),
            color="#0b0e11",
            fontsize=9.4,
            fontweight="bold",
            ha="left",
            va="center",
            clip_on=False,
            zorder=24,
            bbox=dict(boxstyle="square,pad=0.28", facecolor=LIVE, edgecolor=LIVE, linewidth=0.75),
        )

    # Time axis.
    final_tick = count - 1
    interval = max(1, count // 8)
    collision_gap = max(6, count // 14)
    ticks = [i for i in range(0, count, interval) if abs(i - final_tick) >= collision_gap]
    if final_tick not in ticks: ticks.append(final_tick)
    labels: list[str] = []
    previous_date: str | None = None
    for index in ticks:
        date = _ict_date(candles[index]["datetime"])
        labels.append(
            _ict_label(
                candles[index]["datetime"],
                with_date=(previous_date is not None and date != previous_date),
            )
        )
        previous_date = date
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels)

    # Right OI profile: both Put and Call are right-anchored at x=0.
    _draw_oi_profile(px, profile, low, high)

    # Compact profile caption follows the same left/center/right geometry.
    fig.text(
        0.855,
        0.905,
        "PUT / CALL OI (ΔOI)  |  STRIKE",
        color=MUTED,
        fontsize=6.5,
        ha="center",
    )

    # Footer with the same coordinate context used by the text cards.
    down_span = (current - down_1sd) if current is not None and down_1sd is not None else None
    up_span = (up_1sd - current) if current is not None and up_1sd is not None else None
    sd_footer = (
        f"1SD -{_fmt(down_span, 1)} / +{_fmt(up_span, 1)}"
        if down_span is not None and up_span is not None
        else f"IV SD ±{_fmt(sd)}"
    )
    fig.text(
        0.015,
        0.032,
        (
            f"{TF_LABEL[timeframe]} PRICE JOURNEY  ·  {count} bars  ·  "
            f"OI 1SD {_fmt(down_1sd, 1)} / {_fmt(up_1sd, 1)}  ·  {sd_footer}  ·  CFD {_fmt(current)}"
            if down_1sd is not None and up_1sd is not None
            else f"{TF_LABEL[timeframe]} PRICE JOURNEY  ·  {count} bars  ·  "
                 f"IV SD ±{_fmt(sd)}  ·  CFD {_fmt(current)}"
        ),
        color=MUTED,
        fontsize=6.8,
        va="bottom",
    )
    fig.text(
        0.985,
        0.032,
        "OI = structure / ΔOI = position-change evidence / SD = expected move magnitude",
        color=MUTED,
        fontsize=6.1,
        ha="right",
        va="bottom",
    )

    out = BytesIO()
    fig.savefig(
        out,
        format="png",
        dpi=220,
        facecolor=BG,
        bbox_inches="tight",
        pad_inches=0.035,
        pil_kwargs={"compress_level": 9},
    )
    plt.close(fig)
    return out.getvalue()


__all__ = ["render_tv_chart", "extract_setups", "_normalise_setup"]
