"""Deterministic news -> market reaction measurement.

This module measures what happened after a news event. It never predicts direction
and never treats a headline bias as an observed market fact.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any

HORIZONS_MINUTES = (5, 30, 60, 240)


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif value:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    else:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(UTC)


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _bars(
    bars: Iterable[dict[str, Any]],
    *,
    as_of: datetime,
    require_final: bool = True,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cutoff = as_of.astimezone(UTC)
    for raw in bars or []:
        timestamp = _dt(
            raw.get("datetime") or raw.get("bar_time") or raw.get("event_time")
        )
        close = _num(raw.get("close"))
        if timestamp is None or close is None or timestamp > cutoff:
            continue
        if require_final and raw.get("is_final") is False:
            continue
        row = dict(raw)
        row["event_time"] = timestamp
        row["close"] = close
        row["high"] = _num(raw.get("high"))
        row["low"] = _num(raw.get("low"))
        out.append(row)
    out.sort(key=lambda row: row["event_time"])
    dedup: dict[datetime, dict[str, Any]] = {}
    for row in out:
        dedup[row["event_time"]] = row
    return list(dedup.values())


def _at_or_before(
    rows: list[dict[str, Any]], timestamp: datetime
) -> dict[str, Any] | None:
    eligible = [row for row in rows if row["event_time"] <= timestamp]
    return eligible[-1] if eligible else None


def _strict_after(
    rows: list[dict[str, Any]], timestamp: datetime
) -> list[dict[str, Any]]:
    return [row for row in rows if row["event_time"] > timestamp]


def _return(base: dict[str, Any] | None, target: dict[str, Any] | None) -> float | None:
    if not base or not target:
        return None
    base_close = _num(base.get("close"))
    target_close = _num(target.get("close"))
    if base_close in (None, 0) or target_close is None:
        return None
    return target_close / base_close - 1.0


def _first_sign(value: float | None) -> int:
    if value is None or abs(value) < 1e-12:
        return 0
    return 1 if value > 0 else -1


def _surprise(event: dict[str, Any]) -> dict[str, Any]:
    actual = _num(event.get("actual"))
    forecast = _num(event.get("forecast"))
    previous = _num(event.get("previous"))
    if actual is None or forecast is None:
        return {
            "status": "UNAVAILABLE",
            "actual": actual,
            "forecast": forecast,
            "previous": previous,
            "delta": None,
            "relative_to_forecast": None,
            "direction": "UNKNOWN",
        }
    delta = round(actual - forecast, 8)
    denominator = max(abs(forecast), abs(previous or 0.0), 1.0)
    return {
        "status": "AVAILABLE",
        "actual": actual,
        "forecast": forecast,
        "previous": previous,
        "delta": delta,
        "relative_to_forecast": round(delta / denominator, 8),
        "direction": "ABOVE_FORECAST"
        if delta > 0
        else "BELOW_FORECAST"
        if delta < 0
        else "AT_FORECAST",
    }


def _hypothesis_direction(gold_bias: Any) -> str | None:
    text = str(gold_bias or "").upper()
    if "SUPPORTIVE" in text:
        return "UP"
    if "NEGATIVE" in text:
        return "DOWN"
    return None


def _wall_state(
    close: float | None,
    high: float | None,
    low: float | None,
    put_wall: Any,
    call_wall: Any,
) -> str:
    price = _num(close)
    high_value = _num(high)
    low_value = _num(low)
    put = _num(put_wall)
    call = _num(call_wall)
    if price is None:
        return "UNKNOWN"
    if call is not None and price >= call:
        return "ABOVE_CALL"
    if put is not None and price <= put:
        return "BELOW_PUT"
    if (
        call is not None
        and high_value is not None
        and high_value >= call
        and price < call
    ):
        return "REJECT_CALL"
    if put is not None and low_value is not None and low_value <= put and price > put:
        return "REJECT_PUT"
    if put is not None and call is not None and put < price < call:
        return "INSIDE_WALLS"
    return "UNKNOWN"


# Wall state uses the target bar; max_up/max_down retain whole-window excursion.
def measure_news_reaction(
    event: dict[str, Any],
    *,
    bars: list[dict[str, Any]],
    as_of: datetime,
    put_wall: Any = None,
    call_wall: Any = None,
    bar_minutes: int = 5,
) -> dict[str, Any]:
    current = as_of.astimezone(UTC)
    event_time = _dt(event.get("event_time") or event.get("published_at"))
    if event_time is None:
        return {
            "status": "INVALID_EVENT_TIME",
            "event_id": event.get("external_id") or event.get("news_id"),
        }
    if event_time > current:
        return {
            "status": "FUTURE_EVENT",
            "event_id": event.get("external_id") or event.get("news_id"),
            "event_time": event_time.isoformat(),
        }

    rows = _bars(bars, as_of=current, require_final=True)
    release_bar = _at_or_before(rows, event_time)
    event_price = _num((event.get("evidence") or {}).get("current_price"))
    if event_price is None and release_bar is not None:
        event_price = _num(release_bar.get("close"))

    if event_price in (None, 0):
        return {
            "status": "NO_BASE_PRICE",
            "event_id": event.get("external_id") or event.get("news_id"),
            "event_time": event_time.isoformat(),
        }

    reaction_rows = _strict_after(rows, event_time)
    results: dict[str, Any] = {}
    reference_bar = release_bar

    for horizon in HORIZONS_MINUTES:
        target_time = event_time + timedelta(minutes=horizon)
        target_bar = _at_or_before(reaction_rows, target_time)
        window = [row for row in reaction_rows if row["event_time"] <= target_time]
        if not window or target_bar is None:
            results[f"t_plus_{horizon}m"] = {
                "status": "NOT_READY",
                "target_time": target_time.isoformat(),
            }
            continue

        closes = [_num(row.get("close")) for row in window]
        highs = [_num(row.get("high")) for row in window]
        lows = [_num(row.get("low")) for row in window]
        closes = [x for x in closes if x is not None]
        highs = [x for x in highs if x is not None]
        lows = [x for x in lows if x is not None]

        forward_return = _return(reference_bar, target_bar)
        price_return = (
            (float(target_bar["close"]) - event_price) / event_price
            if target_bar.get("close") is not None
            else None
        )
        max_up = (max(highs) - event_price) / event_price if highs else None
        max_down = (min(lows) - event_price) / event_price if lows else None
        state = _wall_state(
            target_bar.get("close"),
            target_bar.get("high"),
            target_bar.get("low"),
            put_wall,
            call_wall,
        )
        results[f"t_plus_{horizon}m"] = {
            "status": "READY",
            "target_time": target_time.isoformat(),
            "observed_time": target_bar["event_time"].isoformat(),
            "price": target_bar.get("close"),
            "forward_return": forward_return,
            "price_return_from_release": price_return,
            "max_up": max_up,
            "max_down": max_down,
            "wall_state": state,
            "bars_observed": len(window),
            "coverage_minutes": round(
                (target_bar["event_time"] - event_time).total_seconds() / 60.0,
                2,
            ),
        }

    t5 = results.get("t_plus_5m") or {}
    t30 = results.get("t_plus_30m") or {}
    t60 = results.get("t_plus_60m") or {}
    t240 = results.get("t_plus_240m") or {}
    t5_return = _num(t5.get("price_return_from_release"))
    t30_return = _num(t30.get("price_return_from_release"))

    reversal = (
        t5_return is not None
        and t30_return is not None
        and _first_sign(t5_return) != 0
        and _first_sign(t30_return) != 0
        and _first_sign(t5_return) != _first_sign(t30_return)
    )

    hypothesis_direction = _hypothesis_direction(event.get("gold_bias"))
    hypothesis_edge = None
    if hypothesis_direction == "UP" and t30_return is not None:
        hypothesis_edge = t30_return
    elif hypothesis_direction == "DOWN" and t30_return is not None:
        hypothesis_edge = -t30_return

    ready_horizons = [
        name
        for name, payload in (
            ("5m", t5),
            ("30m", t30),
            ("60m", t60),
            ("240m", t240),
        )
        if payload.get("status") == "READY"
    ]

    return {
        "status": "READY" if ready_horizons else "PENDING",
        "event_id": event.get("external_id") or event.get("news_id"),
        "source": event.get("source"),
        "headline": event.get("headline"),
        "event_type": event.get("event_type"),
        "event_phase": event.get("event_phase"),
        "event_time": event_time.isoformat(),
        "impact_tier": event.get("impact_tier") or event.get("severity"),
        "gold_bias": event.get("gold_bias"),
        "hypothesis_direction": hypothesis_direction,
        "hypothesis_edge_t30": hypothesis_edge,
        "surprise": _surprise(event),
        "base_price": event_price,
        "release_bar_time": release_bar.get("event_time").isoformat()
        if release_bar
        else None,
        "gamma_walls": {
            "put_wall": _num(put_wall),
            "call_wall": _num(call_wall),
        },
        "reversal_5m_to_30m": reversal,
        "ready_horizons": ready_horizons,
        "bars_available": len(rows),
        "as_of": current.isoformat(),
        "horizons": results,
        "quality": {
            "bar_minutes": bar_minutes,
            "lookahead_protected": True,
            "event_bar_excluded_from_reaction": True,
            "has_release_bar": release_bar is not None,
        },
    }


def build_news_reaction_research(
    news_items: list[dict[str, Any]],
    *,
    technical_context: dict[str, Any] | None,
    as_of: datetime,
    put_wall: Any = None,
    call_wall: Any = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Build a chronological news reaction dataset from available OHLC bars."""
    current = as_of.astimezone(UTC)
    technical = technical_context or {}
    ohlcv = technical.get("ohlcv") or {}
    m5 = ohlcv.get("m5") or []
    rows: list[dict[str, Any]] = []

    for item in news_items or []:
        if not isinstance(item, dict):
            continue
        event_time = _dt(item.get("event_time") or item.get("published_at"))
        if event_time is None or event_time > current:
            continue
        measured = measure_news_reaction(
            item,
            bars=m5,
            as_of=current,
            put_wall=put_wall,
            call_wall=call_wall,
        )
        if measured.get("status") in {
            "INVALID_EVENT_TIME",
            "FUTURE_EVENT",
            "NO_BASE_PRICE",
        }:
            continue
        rows.append(measured)

    rows.sort(key=lambda row: row.get("event_time") or "")
    rows = rows[-max(1, int(limit)) :]

    ready = [row for row in rows if row.get("status") == "READY"]
    reversible = [row for row in ready if row.get("reversal_5m_to_30m")]
    return {
        "version": "news-reaction-v1",
        "as_of": current.isoformat(),
        "status": "READY" if rows else "NO_DATA",
        "events": rows,
        "stats": {
            "events": len(rows),
            "ready": len(ready),
            "reversal_5m_to_30m": len(reversible),
            "ready_5m": sum(
                1 for row in ready if "5m" in row.get("ready_horizons", [])
            ),
            "ready_30m": sum(
                1 for row in ready if "30m" in row.get("ready_horizons", [])
            ),
            "ready_4h": sum(
                1 for row in ready if "240m" in row.get("ready_horizons", [])
            ),
        },
        "limitations": [
            "News bias is a hypothesis; reaction metrics are observed outcomes.",
            "The event bar is excluded from post-event windows to avoid look-ahead.",
            (
                "OI/GEX do not imply participant direction unless independent "
                "trade-side evidence exists."
            ),
        ],
    }


__all__ = [
    "HORIZONS_MINUTES",
    "build_news_reaction_research",
    "measure_news_reaction",
]
