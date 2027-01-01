"""Standalone TradingView-style XAUUSD chart for Telegram/Discord.

This renderer is intentionally self-contained. It reads only parsed market
evidence plus the canonical execution plan and does not import legacy chart
helpers or recompute trade logic.
"""
from __future__ import annotations

import sys

import os

import hashlib

import math
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any

from src.market_calendar import is_bar_open, is_market_open, parse_market_timestamp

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
GAMMA_POS_SOFT = "#789783"
GAMMA_NEG_SOFT = "#a78080"
GAMMA_POS_FILL = "#496653"
GAMMA_NEG_FILL = "#704f4f"
SD_COLORS = {1: "#67e8f9", 2: "#c4b5fd", 3: "#f9a8d4"}
ICT = timezone(timedelta(hours=7))

# Keep one full intraday day for M15 and roughly one trading week for H1.
# The upstream Twelve Data request already fetches more than this window.
BARS = {"m15": 150, "h1": 150}
TF_LABEL = {"m15": "M15", "h1": "H1"}
MIN_BARS = 30
FUTURE_SLOTS = 18
LEFT_MARGIN = 17
CHART_DPI = 260
# Telegram shrinks photos to about 2560 px on the long side, so extra pixels only
# cost render time and upload size. Text is sized in points and scales with DPI.
OUTPUT_DPI = 145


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
    if quality in {"STALE", "INVALID", "UNAVAILABLE", "CLOSED_SESSION_NO_LIVE_OVERLAY"}:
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
    parsed: dict[str, Any], timeframe: str, limit: int,
    *, market_profile: str = "GOLD_COMPOSITE",
) -> list[dict[str, Any]]:
    tech = parsed.get("technical_context") or {}
    ohlcv = tech.get("ohlcv") or (parsed.get("raw_series") or {}).get("ohlcv") or {}
    rows = ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or []
    out: list[dict[str, Any]] = []
    valid_source: list[dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        o, h, l, c = (_n(row.get(key)) for key in ("open", "high", "low", "close"))
        stamp = row.get("datetime") or row.get("time")
        if None in (o, h, l, c) or not stamp:
            continue
        candle_range = h - l
        if timeframe.lower() == "h1" and candle_range < 0.25:
            continue
        if h == l and o == c:
            continue
        item = {
            "datetime": stamp, "open": o, "high": h, "low": l, "close": c,
            "volume": _n(row.get("volume")) or 0.0,
        }
        valid_source.append(item)
        if is_bar_open(stamp, timeframe, market_profile):
            out.append(item)

    # Closed-session bars are never used to pad a short window.
    return out[-limit:]


def _has_live_chart_quote(parsed: dict[str, Any], timeframe: str, candles: list[dict[str, Any]]) -> bool:
    """Require a fresh Spot quote, a recent matching bar, and an open session."""
    if not candles:
        return False
    snapshot = _delivery_snapshot(parsed)
    if str(snapshot.get("quality_status") or "").upper() != "FRESH" or _spot_reference_price(parsed) is None:
        return False
    quote_raw = snapshot.get("market_timestamp") or snapshot.get("received_at")
    bar_raw = candles[-1].get("datetime") or candles[-1].get("time")
    try:
        quote_time = datetime.fromisoformat(str(quote_raw).replace("Z", "+00:00"))
        bar_time = datetime.fromisoformat(str(bar_raw).replace("Z", "+00:00"))
        if quote_time.tzinfo is None:
            quote_time = quote_time.replace(tzinfo=timezone.utc)
        if bar_time.tzinfo is None:
            bar_time = bar_time.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    age = (quote_time.astimezone(timezone.utc) - bar_time.astimezone(timezone.utc)).total_seconds()
    max_lag = 45 * 60 if timeframe.lower() == "m15" else 135 * 60
    if age < -60 or age > max_lag:
        return False
    observed_raw = parsed.get("observed_at") or parsed.get("retrieved_at") or snapshot.get("received_at")
    try:
        observed_time = datetime.fromisoformat(str(observed_raw).replace("Z", "+00:00"))
        if observed_time.tzinfo is None:
            observed_time = observed_time.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    return is_market_open(observed_time, "GOLD_COMPOSITE")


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
            for key in ("tp1", "tp2", "tp3", "tp4", "tp5")
            if setup.get(key) is not None
        ]
    targets = [_n(item) for item in raw_targets[:5]]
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
        reach = span + span * 0.20 if timeframe == "m15" else span * 0.45
        for index, setup in enumerate(setups):
            # Keep the primary execution plan through TP5 visible. Nearby
            # alternative setups remain contextual and do not distort the scale.
            levels = (
                (setup["entry"], setup["stop"], *setup["targets"])
                if index == 0
                else (setup["entry"], setup["stop"], *setup["targets"][:2])
            )
            for level in levels:
                if index == 0 or abs(level - current) <= reach:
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
    if os.environ.get("OI_SD_DIRECTIONAL_SKEW") != "1":
        return current - sd, current + sd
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

    for previous, target in zip(targets[:-1], targets[1:]):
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

    for index, (target, reward_risk) in enumerate(zip(targets[1:], rr[1:]), start=2):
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

def _draw_oi_overlay(
    ax: Any,
    rows: list[dict[str, Any]],
    low: float,
    high: float,
    current: float | None = None,
    *,
    frac: float = 0.40,
    labels: bool = True,
    alpha_scale: float = 1.0,
) -> None:
    """GEX-style OI profile drawn on the price chart itself.

    Call (blue) sits directly above Put (amber) at each strike, anchored to the
    right edge and growing left under the candles. Thin strikes fade so the real
    walls stand out; each labelled strike carries `C oi ΔOI  P oi ΔOI`.
    """
    rows = [row for row in rows if low <= float(row["strike"]) <= high]
    if not rows:
        return
    x0, x1 = ax.get_xlim()
    span = (x1 - x0) * frac
    strikes = sorted(float(row["strike"]) for row in rows)
    gaps = [b - a for a, b in zip(strikes, strikes[1:]) if b - a > 0]
    step = min(gaps) if gaps else 5.0
    h = max(step * 0.34, 0.8)
    max_oi = max(max(float(r.get("call") or 0.0), float(r.get("put") or 0.0)) for r in rows) or 1.0

    for row in rows:
        y = float(row["strike"])
        c = float(row.get("call") or 0.0)
        pu = float(row.get("put") or 0.0)
        weight = max(c, pu) / max_oi
        alpha = (0.26 + 0.64 * min(1.0, weight * 3.0)) * alpha_scale
        if c > 0:
            ax.barh(y + h / 2, -(c / max_oi) * span, left=x1, height=h,
                    color="#3b82f6", alpha=alpha, linewidth=0, zorder=2.2)
        if pu > 0:
            ax.barh(y - h / 2, -(pu / max_oi) * span, left=x1, height=h,
                    color="#e0a82e", alpha=alpha, linewidth=0, zorder=2.2)

    def _dc(v: float | None) -> str:
        if v is None or abs(v) < 0.5:
            return "#64748b"
        return "#4ade80" if v > 0 else "#f87171"

    ranked = sorted(
        rows,
        key=lambda r: float(r.get("call") or 0.0) + float(r.get("put") or 0.0),
        reverse=True,
    )
    gap = max((high - low) * 0.030, step * 1.9)
    chosen: list[dict[str, Any]] = []
    for row in (ranked if labels else []):
        total = float(row.get("call") or 0.0) + float(row.get("put") or 0.0)
        if total < max_oi * 0.05 or len(chosen) >= 26:
            continue
        if all(abs(float(row["strike"]) - float(o["strike"])) >= gap for o in chosen):
            chosen.append(row)

    mono = {"fontfamily": MONO, "fontsize": 9.6, "fontweight": "bold"}
    for row in chosen:
        strike = float(row["strike"])
        c = int(round(float(row.get("call") or 0.0)))
        pu = int(round(float(row.get("put") or 0.0)))
        cc, pc = _n(row.get("call_change")), _n(row.get("put_change"))
        longest = max(float(row.get("call") or 0.0), float(row.get("put") or 0.0))
        parts = [TextArea(f"C {c}", textprops={"color": "#93c5fd", **mono})]
        if cc is not None and abs(cc) >= 0.5:
            parts.append(TextArea(f"{cc:+.0f}", textprops={"color": _dc(cc), **mono}))
        parts.append(TextArea(f"P {pu}", textprops={"color": "#fcd34d", **mono}))
        if pc is not None and abs(pc) >= 0.5:
            parts.append(TextArea(f"{pc:+.0f}", textprops={"color": _dc(pc), **mono}))
        box = HPacker(children=parts, align="center", sep=7, pad=0)
        y_off = 0
        if current is not None and abs(strike - float(current)) < step * 0.8:
            y_off = 11
        ab = AnnotationBbox(
            box,
            (x1 - (longest / max_oi) * span - (x1 - x0) * 0.008, strike),
            xybox=(0, y_off),
            xycoords="data",
            boxcoords="offset points",
            box_alignment=(1.0, 0.5),
            frameon=True,
            bboxprops=dict(boxstyle="round,pad=0.22,rounding_size=0.4", facecolor="#0b1118",
                           edgecolor="none", alpha=0.88),
            pad=0.0,
            zorder=13,
        )
        ab.set_clip_on(False)
        ax.add_artist(ab)


def _draw_oi_profile(
    px: Any,
    rows: list[dict[str, Any]],
    low: float,
    high: float,
    current: float | None = None,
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
        # Reference style: Call (blue) stacked over Put (orange) per strike;
        # thin OI strikes fade so the real walls stand out.
        weight = max(call_oi, put_oi) / max_oi
        bar_alpha = 0.42 + 0.58 * min(1.0, weight * 2.2)
        if call_oi > 0:
            px.barh(
                y + height * 0.52, -call_oi, height=height, left=0,
                color="#3b82f6", alpha=bar_alpha, zorder=3, linewidth=0,
            )
        if put_oi > 0:
            px.barh(
                y - height * 0.52, -put_oi, height=height, left=0,
                color="#e0a82e", alpha=bar_alpha, zorder=3, linewidth=0,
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
    )[:30]
    label_gap = max((high - low) * 0.030, step * 1.3)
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
            textprops={"color": "#eef2f7", "fontsize": 9.4, "fontweight": "bold"},
        )]
        if call_change is not None and abs(call_change) >= 0.5:
            children.append(TextArea(
                f" {call_change:+.0f}",
                textprops={"color": _delta_color(call_change), "fontsize": 9.4, "fontweight": "bold"},
            ))
        children.append(TextArea(
            f" · P {put_value}",
            textprops={"color": "#eef2f7", "fontsize": 9.4, "fontweight": "bold"},
        ))
        if put_change is not None and abs(put_change) >= 0.5:
            children.append(TextArea(
                f" {put_change:+.0f}",
                textprops={"color": _delta_color(put_change), "fontsize": 9.4, "fontweight": "bold"},
            ))
        delta_box = HPacker(children=children, align="center", sep=1.5, mode="fixed")
        label_box = AnnotationBbox(
            delta_box,
            (-longest * 1.04, strike),
            # Lift the label clear of the live-price line when sitting on it.
            xybox=(0, 11 if (current is not None and abs(strike - float(current)) < step * 0.8) else 0),
            xycoords="data",
            boxcoords="offset points",
            box_alignment=(1.0, 0.5),
            frameon=True,
            bboxprops=dict(
                boxstyle="round,pad=0.14",
                facecolor=BG,
                edgecolor="none",
                linewidth=0,
                alpha=0.96,
            ),
            pad=0.0,
            zorder=12,
        )
        label_box.set_clip_on(False)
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
            linewidth=0.9, alpha=0.45, antialiased=True, zorder=2.8)

def _draw_gamma_blocks(ax: Any, state: dict[str, Any], low: float, high: float) -> None:
    gamma = state.get("gamma") or {}
    positive = list(gamma.get("positive_concentrations") or [])
    negative = list(gamma.get("negative_concentrations") or [])

    # Fall back independently per sign: one valid concentration side must
    # not suppress the other side when the multi-expiry payload is partial.
    need_positive = not positive
    need_negative = not negative
    if need_positive or need_negative:
        for row in gamma.get("rows") or []:
            if not isinstance(row, dict):
                continue
            strike = _n(row.get("strike_cfd"))
            gex = _n(row.get("net_gex"))
            if strike is None or gex is None or not low <= strike <= high:
                continue
            if gex > 0 and need_positive:
                positive.append({"strike_cfd": strike, "aggregate_gex": gex})
            elif gex < 0 and need_negative:
                negative.append({"strike_cfd": strike, "aggregate_gex": gex})

    for label, rows, fill, text_color in (
        ("+GAMMA", positive, GAMMA_POS_FILL, GAMMA_POS_SOFT),
        ("-GAMMA", negative, GAMMA_NEG_FILL, GAMMA_NEG_SOFT),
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
                alpha=0.11,
                zorder=1,
            )
            band_low = max(low, strike - 3.0)
            band_high = min(high, strike + 3.0)
            ax.axhline(
                band_low,
                color=text_color,
                linewidth=0.72,
                alpha=0.48,
                zorder=2,
            )
            ax.axhline(
                band_high,
                color=text_color,
                linewidth=0.65,
                alpha=0.42,
                zorder=2,
            )
            ax.text(
                -LEFT_MARGIN + 0.35 if label == "+GAMMA" else 1.5,
                _label_y(strike, low, high),
                f"{label} {_fmt(strike)}",
                color=text_color,
                fontsize=8.8,
                fontweight="bold",
                ha="left",
                va="center",
                bbox=dict(
                    boxstyle="round,pad=0.13",
                    facecolor=BG,
                    edgecolor=text_color,
                    linewidth=0.45,
                    alpha=0.90,
                ),
                zorder=13,
            )


_PILL_NAMES = {
    "C-WALL": "Call Wall", "P-WALL": "Put Wall", "WALL": "Wall", "FLIP": "Flip",
    "MAX PAIN": "Max Pain", "SUP": "Support", "RES": "Resist",
}
MONO = "DejaVu Sans Mono"


def _tick_step(span: float, max_ticks: int, options: tuple[float, ...]) -> float:
    for option in options:
        if span / option <= max_ticks:
            return option
    return options[-1]


def _gutter_pill(ax: Any, y: float, text: str, color: str, column: int = 0, size: float = 10.0) -> None:
    """TradingView-style rounded level pill in the left gutter (monospace).

    Pills never overlap: a pill that would land on an earlier one is nudged
    up or down (its line stays at the true price).
    """
    low_y, high_y = ax.get_ylim()
    gap = (high_y - low_y) * 0.024
    placed: list[float] = getattr(ax, "_gutter_pill_ys", None) or []
    ax._gutter_pill_ys = placed
    candidate = y
    for k in range(0, 5):
        found = False
        for sign in ((1,) if k == 0 else (1, -1)):
            trial = y + sign * k * gap
            if low_y + gap * 0.5 <= trial <= high_y - gap * 0.5 and all(abs(trial - other) >= gap for other in placed):
                candidate, found = trial, True
                break
        if found:
            break
    placed.append(candidate)
    y = candidate
    ax.annotate(
        text,
        (0.015 + column * 0.12, y),
        xytext=(0, 0),
        textcoords="offset points",
        xycoords=ax.get_yaxis_transform(),
        color=color,
        fontsize=size,
        fontfamily=MONO,
        fontweight="bold",
        ha="left",
        va="center",
        bbox={
            "boxstyle": "round,pad=0.30,rounding_size=0.55",
            "facecolor": "#0b1118",
            "edgecolor": color,
            "linewidth": 1.0,
            "alpha": 0.96,
        },
        zorder=16,
        annotation_clip=False,
    )


def _draw_structure_lines(
    ax: Any,
    state: dict[str, Any],
    low: float,
    high: float,
    current: float | None,
    max_pain: float | None = None,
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
                ("C-WALL", call_wall, GREEN_Z, "solid"),
                ("P-WALL", put_wall, RED_Z, "solid"),
            ]
        )
    specs.append(("FLIP", gamma_flip, ORANGE, "solid"))
    if max_pain is not None:
        specs.append(("MAX PAIN", max_pain, MAXPAIN, "dotted"))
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
        label_level = min(max(level, low + (high - low) * 0.015), high - (high - low) * 0.015)
        used_label_levels.append(label_level)
        dashed = style in {"dashed"} or label in {"FLIP", "C-WALL", "P-WALL", "WALL"}
        ax.axhline(
            level,
            color=color,
            linewidth=1.35 if label in {"FLIP", "WALL", "C-WALL", "P-WALL"} else 1.05,
            linestyle=(0, (5, 4)) if dashed else (":" if style == "dotted" else "-"),
            alpha=0.92,
            zorder=6 if label != "LIVE" else 8,
        )
        _gutter_pill(ax, label_level, f"{_PILL_NAMES.get(label, label)} {level:.1f}", color)


def _chart_snapshot_id(parsed: dict[str, Any], snapshot: dict[str, Any], observed: str) -> str:
    """Delivery snapshot id, or a repeatable chart id so an image is always traceable."""
    if snapshot.get("snapshot_id"):
        return str(snapshot["snapshot_id"])[:10]
    identity = f"{parsed.get('contract')}|{parsed.get('future_price')}|{observed}"
    return "C-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8]


def _draw_header(fig: Any, parsed: dict[str, Any], timeframe: str, title: str = "GOLD MARKET", *, current_price: float | None = None, last_bar_time: Any = None, live_bar: bool = False) -> None:
    snapshot = _delivery_snapshot(parsed)
    spot_reference = _spot_reference_price(parsed)
    cfd_equivalent = _n(parsed.get("cfd_price"))
    current = current_price if current_price is not None else (spot_reference if live_bar else cfd_equivalent)
    future = _n(parsed.get("future_price"))
    basis = future - current if live_bar and spot_reference is not None and future is not None else _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol"))
    dte = _n(parsed.get("dte"))
    observed = str(
        snapshot.get("market_timestamp")
        if live_bar and spot_reference is not None and snapshot.get("market_timestamp")
        else last_bar_time or ""
    )
    try:
        # Provider bar stamps are naive UTC; never read them as the host's local time.
        dt = parse_market_timestamp(observed).astimezone(ICT)
        time_label = dt.strftime("%H:%M")
        date_label = dt.strftime("%d %b %Y")
    except (AttributeError, TypeError, ValueError):
        time_label, date_label = "--:--", "--"

    fig.text(
        0.015,
        0.982,
        f"{title} — {time_label} ICT",
        color=TEXT,
        fontsize=16.5,
        fontweight="bold",
        va="top",
    )
    sd = implied_sd(current, iv, dte)
    down_1sd, up_1sd = _oi_1sd_bounds(parsed, current, sd)
    oi_label = f"OI 1SD {_fmt(down_1sd, 1)} / {_fmt(up_1sd, 1)}" if down_1sd is not None and up_1sd is not None else f"OI 1SD {_fmt(sd)}"
    if down_1sd is not None and up_1sd is not None and current is not None:
        anchor = (down_1sd + up_1sd) / 2.0
        if abs(anchor - current) > 0.5:
            oi_label += f" @ {_fmt(anchor, 1)}"
    if live_bar and spot_reference is not None:
        price_line = (
            f"XAU/USD SPOT REF {_fmt(spot_reference)}  ·  CFD-EQUIV {_fmt(cfd_equivalent)}"
            f"  ·  FUT {_fmt(future)}  ·  FUT-SPOT BASIS {_fmt(basis)}"
            f"  ·  {oi_label}  ·  IV {_fmt(iv)}%  ·  DTE {_fmt(dte)}"
        )
        source = str(snapshot.get("source") or "unknown").upper()
        endpoint = str(snapshot.get("source_endpoint") or "").upper()
        snapshot_id = _chart_snapshot_id(parsed, snapshot, observed)
        reference_meta = (
            f"SPOT REF SOURCE {source}/{endpoint}  ·  "
            f"SNAPSHOT {snapshot_id}  ·  FRESH  ·  NOT BROKER EXECUTION QUOTE"
        )
        meta_color = MUTED
    else:
        price_line = (
            f"LAST AVAILABLE OHLC {_fmt(current)}  ·  CFD-EQUIV {_fmt(cfd_equivalent)}"
            f"  ·  FUT {_fmt(future)}  ·  BASIS {_fmt(basis)}"
            f"  ·  {oi_label}  ·  IV {_fmt(iv)}%  ·  DTE {_fmt(dte)}"
        )
        quality = str(snapshot.get("quality_status") or "UNAVAILABLE").upper()
        snapshot_id = _chart_snapshot_id(parsed, snapshot, observed)
        reference_meta = f"LAST AVAILABLE BAR  ·  SPOT REF {quality}  ·  SNAPSHOT {snapshot_id}  ·  NO LIVE PRICE OVERLAY"
        meta_color = GOLD

    fig.text(
        0.015, 0.948, price_line,
        color="#eef2f7", fontsize=11.2, fontweight="bold", va="top",
    )
    fig.text(
        0.015, 0.918, reference_meta,
        color=meta_color, fontsize=7.8, fontweight="bold", va="top",
    )
    fig.text(0.985, 0.982, f"{date_label}  ·  {TF_LABEL[timeframe]}", color=MUTED, fontsize=8.0, fontweight="bold", ha="right", va="top")



# ----------------------------------------------------------------------------- reference-style chrome
MAXPAIN = "#c4b5fd"


def _max_pain_cfd(state: dict[str, Any], basis: float | None) -> float | None:
    """Max pain is published on futures strikes; show it on the CFD scale used by the chart."""
    for path in (("quant_metrics", "options_surface"), ("quant", "options_surface")):
        node = state
        for key in path:
            node = (node or {}).get(key) if isinstance(node, dict) else None
        strike = _n(((node or {}).get("max_pain") or {}).get("strike")) if isinstance(node, dict) else None
        if strike is not None:
            return strike - (basis or 0.0)
    return None


def _regime(state: dict[str, Any], current: float | None) -> tuple[str, str, float | None]:
    """('+GEX ZONE'|'-GEX ZONE', colour, flip). Above the flip dealers dampen moves; below they chase them."""
    gamma = state.get("gamma") or {}
    flip = _n(gamma.get("gamma_flip"))
    net = _n(gamma.get("net_gex"))
    if flip is not None and current is not None:
        return ("+GEX ZONE", GAMMA_POS_SOFT, flip) if current >= flip else ("-GEX ZONE", GAMMA_NEG_SOFT, flip)
    if net is not None:
        return ("+GEX ZONE", GAMMA_POS_SOFT, None) if net >= 0 else ("-GEX ZONE", GAMMA_NEG_SOFT, None)
    return ("GEX n/a", MUTED, None)


def _draw_regime_zones(ax: Any, state: dict[str, Any], low: float, high: float, current: float | None) -> None:
    """Faint green above / red below the gamma flip, with ZONE pills at the left edge (like the reference)."""
    label, colour, flip = _regime(state, current)
    if flip is not None and low < flip < high:
        ax.axhspan(flip, high, color=GAMMA_POS_FILL, alpha=0.025, zorder=0)
        ax.axhspan(low, flip, color=GAMMA_NEG_FILL, alpha=0.030, zorder=0)
        for text, y, col, va in (("+GEX ZONE", high, GAMMA_POS_SOFT, "top"), ("-GEX ZONE", low, GAMMA_NEG_SOFT, "bottom")):
            ax.annotate(text, (0.015, y), xytext=(0, -6 if va == "top" else 6), textcoords="offset points",
                        xycoords=ax.get_yaxis_transform(), color=col, fontsize=9.4, fontweight="bold", ha="left", va=va,
                        bbox=dict(boxstyle="round,pad=0.28", facecolor=BG, edgecolor=col, linewidth=1.0, alpha=0.95), zorder=16)
    elif colour != MUTED:
        tint = GAMMA_POS_FILL if colour == GAMMA_POS_SOFT else GAMMA_NEG_FILL
        ax.axhspan(low, high, color=tint, alpha=0.022, zorder=0)
        ax.annotate(label, (0.015, high), xytext=(0, -6), textcoords="offset points", xycoords=ax.get_yaxis_transform(),
                    color=colour, fontsize=9.0, fontweight="bold", ha="left", va="top",
                    bbox=dict(boxstyle="round,pad=0.28", facecolor=BG, edgecolor=tint, linewidth=1.0, alpha=0.95), zorder=16)


def _draw_kpi_strip(fig: Any, parsed: dict[str, Any], state: dict[str, Any], current: float | None, basis: float | None) -> None:
    """Five tiles: regime, flip, max pain, put/call wall, net GEX - the 'what is the market doing' strip."""
    from matplotlib.patches import FancyBboxPatch

    gamma = state.get("gamma") or {}
    label, colour, flip = _regime(state, current)
    mp = _max_pain_cfd(state, basis)
    cw, pw = _n(gamma.get("call_wall")), _n(gamma.get("put_wall"))
    net = _n(gamma.get("net_gex"))

    def dist(v):
        return "" if v is None or current is None else f"({v - current:+.1f})"

    tiles = [
        ("GEX REGIME", label, colour, ""),
        ("GEX FLIP LINE", _fmt(flip, 1) if flip is not None else ("NO CROSS" if net is not None else "NO DATA"), ORANGE, dist(flip)),
        ("MAX PAIN", _fmt(mp, 1) if mp is not None else "n/a", MAXPAIN, dist(mp)),
        ("PUT / CALL WALL", f"{_fmt(pw, 0)} / {_fmt(cw, 0)}" if pw is not None and cw is not None else "n/a", TEXT, ""),
        ("NET GEX (M)", f"{net / 1e6:+.1f}M" if net is not None else "n/a", (UP if (net or 0) >= 0 else DOWN) if net is not None else MUTED, ""),
    ]
    x0, y0, w, h, gap = 0.012, 0.832, 0.1855, 0.058, 0.0075
    for i, (title, value, col, sub) in enumerate(tiles):
        x = x0 + i * (w + gap)
        fig.add_artist(FancyBboxPatch((x, y0), w, h, boxstyle="round,pad=0.0,rounding_size=0.006", transform=fig.transFigure,
                                      facecolor="#151b25", edgecolor="#2b3646", linewidth=1.0, zorder=1))
        fig.text(x + 0.010, y0 + h - 0.011, title, color=MUTED, fontsize=8.6, fontweight="bold", va="top")
        fig.text(x + 0.010, y0 + 0.010, value, color=col, fontsize=15.5, fontweight="bold", va="bottom")
        if sub:
            fig.text(x + w - 0.010, y0 + 0.012, sub, color=MUTED, fontsize=9.6, fontweight="bold", va="bottom", ha="right")


_LEVEL_HELP = {
    "FLIP": ("GEX FLIP LINE", "Boundary between stabilising (+GEX) and accelerating (-GEX) dealer hedging.",
             "Above it moves tend to fade; below it moves can run fast and reverse sharply."),
    "MAX PAIN": ("MAX PAIN", "Strike where total option payout at expiry is smallest.",
                 "Price is often drawn toward it into expiry; it is a magnet, not a guarantee."),
    "C-WALL": ("CALL WALL", "Strike with the heaviest call open interest.",
               "Often acts as resistance; a clean {tf} close above it removes that cap."),
    "P-WALL": ("PUT WALL", "Strike with the heaviest put open interest.",
               "Often acts as support; a clean {tf} close below it opens air below."),
    "WALL": ("CALL/PUT WALL", "Call and put OI peak at the same strike.",
             "A pin zone: expect chop around it until a decisive close either side."),
}


def _draw_level_card(ax: Any, state: dict[str, Any], current: float | None, basis: float | None, low: float, high: float, candles: list[dict[str, Any]] | None = None, *, timeframe: str = "m15") -> None:
    """Small explainer for the nearest key level, placed on the emptier side of the chart (cf. the reference tooltip)."""
    if current is None:
        return
    gamma = state.get("gamma") or {}
    cands = {"FLIP": _n(gamma.get("gamma_flip")), "MAX PAIN": _max_pain_cfd(state, basis),
             "C-WALL": _n(gamma.get("call_wall")), "P-WALL": _n(gamma.get("put_wall"))}
    cw, pw = cands["C-WALL"], cands["P-WALL"]
    if cw is not None and pw is not None and abs(cw - pw) <= 0.25:
        cands = {"WALL": cw, "FLIP": cands["FLIP"], "MAX PAIN": cands["MAX PAIN"]}
    cands = {k: v for k, v in cands.items() if v is not None}
    if not cands:
        return
    key = min(cands, key=lambda k: abs(cands[k] - current))
    title, what, behave = _LEVEL_HELP[key]
    val = cands[key]
    import textwrap
    body = ["WHAT   " + what, "WATCH  " + behave.format(tf=timeframe.upper())]
    wrapped = []
    for line in body:
        wrapped += textwrap.wrap(line, 52, subsequent_indent="       ")
    # Put the card where it hides the fewest candles (box spans ~40% of width, ~22% of height).
    x0, x1 = ax.get_xlim()
    def _overlap(y_lo: float, y_hi: float) -> int:
        lo_x, hi_x = x0 + (x1 - x0) * 0.27, x0 + (x1 - x0) * 0.69
        return sum(1 for i, c in enumerate(candles or []) if lo_x <= i <= hi_x and c["low"] <= y_hi and c["high"] >= y_lo)
    band = (high - low) * 0.26
    top_hits, bottom_hits = _overlap(high - band, high), _overlap(low, low + band)
    at_bottom = bottom_hits < top_hits or (bottom_hits == top_hits and current > (low + high) / 2.0)
    y_anchor = 0.03 if at_bottom else 0.97
    va = "bottom" if at_bottom else "top"
    ax.text(0.27, y_anchor, f"{title} ({_fmt(val)})   {val - current:+.1f} pts from price\n" + "\n".join(wrapped),
            transform=ax.transAxes, color=TEXT, fontsize=9.2, fontweight="bold", va=va, ha="left", linespacing=1.55, zorder=18,
            bbox=dict(boxstyle="round,pad=0.7", facecolor="#0b1017", edgecolor="#394352", linewidth=1.0, alpha=0.93))


def _draw_watch_levels(ax, parsed: dict[str, Any], ai_result: dict[str, Any] | None, low: float, high: float) -> None:
    """Draw the same watch levels the Telegram note names, in the left gutter."""
    try:
        from src.decision_object import build_decision_object

        decision = build_decision_object(parsed, ai_result or {})
        read = (decision.voice or {}).get("read") or {}
        if str(decision.data_truth).upper() in {"STALE", "INVALID"}:
            return
    except Exception as exc:  # the chart must still ship without the overlay
        print(f"watch levels unavailable on chart: {type(exc).__name__}", file=sys.stderr)
        return
    for key, prefix, color in (("resistance", "R", "#fb923c"), ("support", "S", "#38bdf8")):
        for rank, level in enumerate(read.get(key) or [], 1):
            price = level["price"]
            if not low < price < high:
                continue
            ax.axhline(price, color=color, linewidth=0.9, linestyle=(0, (1, 3)), alpha=0.75, zorder=2)
            ax.text(
                -LEFT_MARGIN + 0.4, price, f"WATCH {prefix}{rank}  {price:,.2f}",
                color=color, fontsize=8.6, fontweight="bold", va="bottom", ha="left", zorder=6,
            )


def _render_tv_chart(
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
    live_bar = _has_live_chart_quote(parsed, timeframe, candles)
    current = (
        spot_reference
        if live_bar and spot_reference is not None
        else _n(candles[-1]["close"])
    )
    if live_bar:
        _sync_live_candle(candles, current)
    futures = _n(parsed.get("future_price"))
    basis = futures - current if live_bar and spot_reference is not None and futures is not None else _n((parsed.get("price_conversion") or {}).get("used_diff"))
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

    fig = plt.figure(figsize=(18.0, 11.9), dpi=CHART_DPI, facecolor=BG)
    # One panel: candles, OI profile and the price scale share a single axes.
    ax = fig.add_axes([0.012, 0.085, 0.947, 0.735], facecolor=BG)

    for axis in (ax,):
        for spine in axis.spines.values():
            spine.set_visible(False)
        axis.set_axisbelow(True)
        axis.grid(axis="y", color=GRID, linewidth=0.48, alpha=0.52)

    _draw_header(
        fig, parsed, timeframe,
        current_price=current,
        last_bar_time=candles[-1].get('datetime') or candles[-1].get('time'),
        live_bar=live_bar,
    )

    count = len(candles)
    # Reserve a dedicated future lane for the execution plan. Historical candles
    # always end before this lane begins.
    ax.set_xlim(-LEFT_MARGIN, count + FUTURE_SLOTS)
    ax.set_ylim(low, high)
    ax.tick_params(axis="x", colors=TEXT, labelsize=9.4, length=0, pad=4)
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
    ax.yaxis.set_major_locator(MultipleLocator(_tick_step(high - low, 28, (10.0, 20.0, 25.0, 50.0, 100.0))))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    ax.grid(axis="x", color=GRID, linewidth=0.45, alpha=0.46)

    ax.spines["right"].set_visible(True)
    ax.spines["right"].set_color("#394352")
    ax.spines["right"].set_linewidth(1.0)
    ax.tick_params(
        axis="y", which="major", right=True, labelright=True,
        colors="#e2e8f0", labelsize=9.6, length=3, pad=4,
    )

    _draw_regime_zones(ax, display_state, low, high, current)
    _draw_watch_levels(ax, parsed, ai_result, low, high)
    _draw_flow_guides(ax, candles, timeframe)
    _draw_candles(ax, candles)
    _draw_gamma_blocks(ax, display_state, low, high)
    _draw_structure_lines(ax, display_state, low, high, current, max_pain=_max_pain_cfd(display_state, basis))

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
                (0.27, range_high),
                xytext=(0, 3),
                textcoords="offset points",
                xycoords=ax.get_yaxis_transform(),
                color="#7dd3fc",
                fontsize=8.2,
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
                linewidth=0.85,
                linestyle=(0, (1.2, 2.6)),
                alpha=0.85,
                zorder=1,
            )
            _gutter_pill(ax, value, f"{sign}{k} SD", SD_COLORS[k], column=1, size=9.4)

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
        ax.axhline(current, color="#22c55e", linewidth=1.1, linestyle=(0, (1.5, 2.5)), alpha=1.0, zorder=20)
        # Live tag sits in the axis label column of the same panel (no floating box).
        ax.annotate(
            f" {_fmt(current)} ",
            xy=(1.0, current),
            xycoords=("axes fraction", "data"),
            xytext=(3, 0),
            textcoords="offset points",
            color="#ffffff",
            fontsize=11.5,
            fontweight="bold",
            ha="left",
            va="center",
            annotation_clip=False,
            zorder=24,
            bbox=dict(boxstyle="square,pad=0.22", facecolor="#16a34a", edgecolor="#16a34a", linewidth=0.5),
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

    gamma = display_state.get("gamma") or {}
    if any(_n(gamma.get(k)) is not None for k in ("net_gex", "call_wall", "put_wall")) or _max_pain_cfd(display_state, basis) is not None:
        _draw_kpi_strip(fig, parsed, display_state, current, basis)
    else:
        # Five "n/a" tiles say nothing; give the space to price.
        ax.set_position([0.012, 0.085, 0.947, 0.81])
    _draw_level_card(ax, display_state, current, basis, low, high, candles, timeframe=timeframe)
    # GEX-style OI profile overlaid on the chart (right-anchored, grows left).
    _draw_oi_overlay(ax, profile, low, high, current=current)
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
        fontsize=8.4,
        va="bottom",
    )
    fig.text(
        0.985,
        0.032,
        "OI profile: C = call, P = put · OI = structure / ΔOI = position-change evidence / SD = expected move magnitude",
        color=MUTED,
        fontsize=7.6,
        ha="right",
        va="bottom",
    )

    out = BytesIO()
    fig.savefig(
        out,
        format="png",
        dpi=OUTPUT_DPI,
        facecolor=BG,
        bbox_inches="tight",
        pad_inches=0.035,
        pil_kwargs={"compress_level": 6},
    )
    plt.close(fig)
    return out.getvalue()


def render_tv_chart(
    parsed: dict[str, Any],
    timeframe: str = "m15",
    ai_result: dict[str, Any] | None = None,
) -> bytes:
    """Render with isolated font settings so output is stable across callers."""
    with matplotlib.rc_context({"font.family": ["DejaVu Sans"]}):
        return _render_tv_chart(parsed, timeframe=timeframe, ai_result=ai_result)


__all__ = ["render_tv_chart", "extract_setups", "_normalise_setup"]
