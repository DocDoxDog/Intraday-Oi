"""Evidence-first SMC structure engine.

Only confirmed pivots and candle-close breaks create structural events.
Internal structure is deliberately kept separate from external structure.
This module produces data; chart rendering must not infer new levels.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _rows(parsed: dict[str, Any], timeframe: str) -> list[dict[str, Any]]:
    technical = parsed.get("technical_context") or {}
    raw = parsed.get("raw_series") or {}
    ohlcv = technical.get("ohlcv") or raw.get("ohlcv") or {}
    source = ohlcv.get(timeframe.lower()) or ohlcv.get(timeframe.upper()) or []
    rows = []
    for row in source:
        if not isinstance(row, dict):
            continue
        values = {key: _num(row.get(key)) for key in ("open", "high", "low", "close")}
        if any(value is None for value in values.values()):
            continue
        if values["high"] < values["low"]:
            continue
        stamp = row.get("datetime") or row.get("time") or row.get("ts_utc")
        candle_range = values["high"] - values["low"]
        if timeframe.lower() == "h1" and candle_range < 0.25:
            continue
        if stamp is not None:
            try:
                bar_time = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                if bar_time.tzinfo is None:
                    bar_time = bar_time.replace(tzinfo=timezone.utc)
                local = bar_time.astimezone(timezone.utc) + timedelta(hours=7)
                minutes = local.hour * 60 + local.minute
                weekday = local.weekday()
                daily_break = 4 * 60 <= minutes < 5 * 60
                weekend = (
                    (weekday == 5 and minutes >= 4 * 60)
                    or weekday == 6
                    or (weekday == 0 and minutes < 5 * 60)
                )
                if (daily_break or weekend) and candle_range < 0.25:
                    continue
            except (TypeError, ValueError):
                pass
        if candle_range == 0 and values["open"] == values["close"]:
            continue
        rows.append({
            **values,
            "volume": _num(row.get("volume")),
            "datetime": str(stamp) if stamp is not None else None,
        })
    return rows


def _atr(rows: list[dict[str, Any]], period: int = 14) -> float | None:
    if len(rows) < period + 1:
        return None
    ranges = []
    for previous, current in zip(rows[-period - 1:-1], rows[-period:]):
        ranges.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"]),
        ))
    return sum(ranges) / len(ranges) if ranges else None


def _confirmed_pivots(
    rows: list[dict[str, Any]], left: int, right: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A pivot is emitted only at its confirmation candle, never at its origin."""
    highs: list[dict[str, Any]] = []
    lows: list[dict[str, Any]] = []
    for confirmed_at in range(left + right, len(rows)):
        index = confirmed_at - right
        window_left = rows[index - left:index]
        pivot = rows[index]
        window_right = rows[index + 1:confirmed_at + 1]
        if not window_left or not window_right:
            continue
        if pivot["high"] > max(x["high"] for x in window_left) and pivot["high"] >= max(x["high"] for x in window_right):
            highs.append({
                "index": index, "confirmed_at": confirmed_at,
                "price": pivot["high"], "datetime": pivot.get("datetime"),
            })
        if pivot["low"] < min(x["low"] for x in window_left) and pivot["low"] <= min(x["low"] for x in window_right):
            lows.append({
                "index": index, "confirmed_at": confirmed_at,
                "price": pivot["low"], "datetime": pivot.get("datetime"),
            })
    return highs, lows


def _structure_events(
    rows: list[dict[str, Any]],
    highs: list[dict[str, Any]],
    lows: list[dict[str, Any]],
    atr: float | None,
) -> tuple[list[dict[str, Any]], str]:
    high_by_confirm = {x["confirmed_at"]: x for x in highs}
    low_by_confirm = {x["confirmed_at"]: x for x in lows}
    active_high = None
    active_low = None
    bias = "NEUTRAL"
    events: list[dict[str, Any]] = []
    for index, candle in enumerate(rows):
        if index in high_by_confirm:
            active_high = {**high_by_confirm[index], "broken": False}
        if index in low_by_confirm:
            active_low = {**low_by_confirm[index], "broken": False}
        up = bool(active_high and not active_high["broken"] and index > active_high["confirmed_at"] and candle["close"] > active_high["price"])
        down = bool(active_low and not active_low["broken"] and index > active_low["confirmed_at"] and candle["close"] < active_low["price"])
        if not up and not down:
            continue
        direction = "BULLISH" if up and (not down or candle["close"] >= candle["open"]) else "BEARISH"
        level = active_high if direction == "BULLISH" else active_low
        label = "CHoCH" if bias not in {"NEUTRAL", direction} else "BOS"
        body = abs(candle["close"] - candle["open"])
        body_atr = body / atr if atr and atr > 0 else None
        events.append({
            "type": label,
            "layer": "EXTERNAL",
            "direction": direction,
            "level": level["price"],
            "pivot_index": level["index"],
            "confirmed_at": level["confirmed_at"],
            "break_index": index,
            "datetime": candle.get("datetime"),
            "body_atr": round(body_atr, 3) if body_atr is not None else None,
            "close_confirmed": True,
        })
        level["broken"] = True
        bias = direction
        if direction == "BULLISH":
            active_high = None
        else:
            active_low = None
    return events, bias


def _fvg_zones(rows: list[dict[str, Any]], atr: float | None, current: float) -> list[dict[str, Any]]:
    zones = []
    minimum_gap = max((atr or 0.0) * 0.08, 0.25)
    for index in range(2, len(rows)):
        first, middle, third = rows[index - 2:index + 1]
        body = abs(middle["close"] - middle["open"])
        displacement = body / atr if atr and atr > 0 else 0.0
        if third["low"] > first["high"]:
            side, lower, upper = "BULLISH", first["high"], third["low"]
        elif third["high"] < first["low"]:
            side, lower, upper = "BEARISH", third["high"], first["low"]
        else:
            continue
        if upper - lower < minimum_gap or displacement < 0.65:
            continue
        later = rows[index + 1:]
        touched = False
        filled = False
        invalidated = False
        for candle in later:
            if side == "BULLISH":
                touched = touched or candle["low"] <= upper
                filled = filled or candle["low"] <= lower
                invalidated = invalidated or candle["close"] < lower
            else:
                touched = touched or candle["high"] >= lower
                filled = filled or candle["high"] >= upper
                invalidated = invalidated or candle["close"] > upper
        status = "INVALIDATED" if invalidated else "FILLED" if filled else "PARTIAL" if touched else "ACTIVE"
        distance = 0.0 if lower <= current <= upper else min(abs(current - lower), abs(current - upper))
        if distance <= max((atr or 0.0) * 4.0, 12.0):
            zones.append({
                "side": side, "low": round(lower, 3), "high": round(upper, 3),
                "index": index, "datetime": third.get("datetime"),
                "status": status, "displacement_atr": round(displacement, 3),
                "distance": round(distance, 3),
            })
    return sorted(
        [z for z in zones if z["status"] in {"ACTIVE", "PARTIAL"}],
        key=lambda z: (z["distance"], -z["index"]),
    )[:2]


def _liquidity_pools(
    rows: list[dict[str, Any]],
    highs: list[dict[str, Any]],
    lows: list[dict[str, Any]],
    atr: float | None,
    current: float,
) -> list[dict[str, Any]]:
    tolerance = max((atr or 0.0) * 0.12, 0.5)
    pools = []
    for side, pivots in (("BSL", highs), ("SSL", lows)):
        ordered = sorted(pivots[-40:], key=lambda x: x["price"])
        clusters: list[list[dict[str, Any]]] = []
        for pivot in ordered:
            if not clusters or pivot["price"] - clusters[-1][-1]["price"] > tolerance:
                clusters.append([pivot])
            else:
                clusters[-1].append(pivot)
        for cluster in clusters:
            if len(cluster) < 2:
                continue
            level = sum(x["price"] for x in cluster) / len(cluster)
            after = rows[max(x["index"] for x in cluster) + 1:]
            if side == "BSL":
                swept = any(c["high"] > level and c["close"] < level for c in after)
            else:
                swept = any(c["low"] < level and c["close"] > level for c in after)
            pools.append({
                "side": side, "level": round(level, 3),
                "touches": len(cluster), "swept": swept,
                "distance": round(abs(current - level), 3),
                "last_pivot_index": max(x["index"] for x in cluster),
            })
    return sorted(pools, key=lambda x: (x["distance"], -x["touches"]))[:4]


def _order_blocks(
    rows: list[dict[str, Any]], events: list[dict[str, Any]], current: float
) -> list[dict[str, Any]]:
    out = []
    for event in reversed(events):
        start = max(0, int(event["break_index"]) - 12)
        candidates = []
        for index in range(start, int(event["break_index"])):
            row = rows[index]
            opposite = row["close"] < row["open"] if event["direction"] == "BULLISH" else row["close"] > row["open"]
            if opposite:
                lower = row["low"] if event["direction"] == "BULLISH" else min(row["open"], row["close"])
                upper = max(row["open"], row["close"]) if event["direction"] == "BULLISH" else row["high"]
                candidates.append((index, lower, upper, row.get("datetime")))
        if not candidates:
            continue
        index, lower, upper, stamp = candidates[-1]
        invalidated = current < lower if event["direction"] == "BULLISH" else current > upper
        if invalidated:
            continue
        distance = 0.0 if lower <= current <= upper else min(abs(current - lower), abs(current - upper))
        out.append({
            "side": event["direction"], "low": round(lower, 3),
            "high": round(upper, 3), "index": index,
            "datetime": stamp, "status": "ACTIVE",
            "distance": round(distance, 3),
        })
        if len(out) == 2:
            break
    return out


def _fresh_live_quote(parsed: dict[str, Any], timeframe: str, rows: list[dict[str, Any]]) -> float | None:
    """Return a Spot quote only when fresh, aligned to recent OHLC, and in-session."""
    snapshot = parsed.get("delivery_price_snapshot")
    if not isinstance(snapshot, dict) or str(snapshot.get("quality_status") or "").upper() != "FRESH":
        return None
    quote = _num(snapshot.get("price"))
    quote_raw = snapshot.get("market_timestamp") or snapshot.get("received_at")
    observed_raw = parsed.get("observed_at") or parsed.get("retrieved_at") or snapshot.get("received_at")
    bar_raw = rows[-1].get("datetime") if rows else None
    if quote is None or not quote_raw or not observed_raw or not bar_raw:
        return None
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
        return None
    lag = (quote_time.astimezone(timezone.utc) - bar_time.astimezone(timezone.utc)).total_seconds()
    max_lag = 45 * 60 if timeframe.lower() == "m15" else 135 * 60
    if lag < -60 or lag > max_lag:
        return None
    local = observed_time.astimezone(timezone.utc) + timedelta(hours=7)
    weekday = local.weekday()
    minutes = local.hour * 60 + local.minute
    daily_break = 4 * 60 <= minutes < 5 * 60
    weekend = (
        (weekday == 5 and minutes >= 4 * 60)
        or weekday == 6
        or (weekday == 0 and minutes < 5 * 60)
    )
    return None if daily_break or weekend else quote


def build_smc_structure(parsed: dict[str, Any], timeframe: str = "m15") -> dict[str, Any]:
    tf = str(timeframe or "m15").lower()
    # Keep structural indices aligned with the 115 candles displayed by the chart.
    rows = _rows(parsed, tf)[-115:]
    if len(rows) < 30:
        return {
            "version": "smc-structure-v2", "status": "INSUFFICIENT_DATA",
            "timeframe": tf.upper(), "candle_count": len(rows),
            "structure_bias": "UNKNOWN", "events": [], "fvg": [],
            "order_blocks": [], "liquidity_pools": [], "dealing_range": None,
        }
    atr = _atr(rows)
    live_quote = _fresh_live_quote(parsed, tf, rows)
    current = live_quote if live_quote is not None else rows[-1]["close"]
    quote_status = "LIVE" if live_quote is not None else "LAST_AVAILABLE_BAR"
    # Historical OHLC remains immutable. A Spot overlay is used only when its
    # quote timestamp is aligned with a recent bar and the market is open.
    external_highs, external_lows = _confirmed_pivots(rows, 4, 3)
    internal_highs, internal_lows = _confirmed_pivots(rows, 2, 2)
    events, bias = _structure_events(rows, external_highs, external_lows, atr)
    internal_events, internal_bias = _structure_events(rows, internal_highs, internal_lows, atr)
    lookback = rows[-80:]
    range_high = max(x["high"] for x in lookback)
    range_low = min(x["low"] for x in lookback)
    equilibrium = (range_high + range_low) / 2.0
    location = "PREMIUM" if current > equilibrium else "DISCOUNT" if current < equilibrium else "EQUILIBRIUM"
    return {
        "version": "smc-structure-v2", "status": "OK",
        "timeframe": tf.upper(), "candle_count": len(rows),
        "last_candle_at": rows[-1].get("datetime"),
        "current_quote": current, "quote_status": quote_status, "atr14": round(atr, 4) if atr is not None else None,
        "structure_bias": bias, "internal_bias": internal_bias,
        "events": events[-4:], "internal_events": internal_events[-3:],
        "fvg": _fvg_zones(rows, atr, current),
        "order_blocks": _order_blocks(rows, events, current),
        "liquidity_pools": _liquidity_pools(rows, external_highs, external_lows, atr, current),
        "dealing_range": {
            "high": round(range_high, 3), "low": round(range_low, 3),
            "equilibrium": round(equilibrium, 3), "location": location,
            "lookback": len(lookback),
        },
        "diagnostics": {
            "confirmed_external_highs": len(external_highs),
            "confirmed_external_lows": len(external_lows),
            "pivot_confirmation": "4-left/3-right",
            "break_rule": "CLOSE_THROUGH_CONFIRMED_SWING",
            "lookahead_bias": False,
        },
    }
