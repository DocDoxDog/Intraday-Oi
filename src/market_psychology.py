"""Deterministic market-psychology and price-journey engine.

The engine does not claim to know hidden dealer/customer intent. It converts
observable OI changes, GEX regime, wall interaction, and M5/M15 OHLC structure
into competing hypotheses with explicit invalidation/counter-game rules.

Evidence hierarchy:
  observed data -> event -> mechanism -> hypothesis -> invalidation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any


def _fmt(value: Any) -> str:
    n = _n(value)
    return f"{n:,.2f}" if n is not None else "—"


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bars(parsed: dict[str, Any], timeframe: str) -> list[dict[str, Any]]:
    return list(
        (((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe)) or []
    )


def _close_series(bars: list[dict[str, Any]]) -> list[float]:
    return [_n(row.get("close")) for row in bars if _n(row.get("close")) is not None]


def _range_series(bars: list[dict[str, Any]]) -> list[float]:
    values = []
    for row in bars:
        high, low = _n(row.get("high")), _n(row.get("low"))
        if high is not None and low is not None:
            values.append(max(0.0, high - low))
    return values


def _bars_in_cfd_basis(
    parsed: dict[str, Any],
    timeframe: str,
) -> list[dict[str, Any]]:
    """Project Twelve Data XAU/USD bars into CFD coordinates for wall comparison only.

    Price Journey windows remain in the native OHLC source basis. Wall events
    are withheld unless the run carries a finite, non-outlier spot-to-CFD
    conversion; comparing raw spot candles with CFD option walls is invalid.
    """
    conversion = parsed.get("price_conversion") or {}
    if conversion.get("basis_aligned") is not True:
        return []
    basis_filter = conversion.get("basis_filter") if isinstance(conversion, dict) else {}
    if not isinstance(basis_filter, dict):
        basis_filter = {}
    if basis_filter.get("outlier") is True or basis_filter.get("stale_futures") is True:
        return []

    spot = _n(parsed.get("spot_price"))
    cfd = _n(parsed.get("cfd_price"))
    if spot is None or cfd is None:
        return []
    if spot <= 0 or cfd <= 0:
        return []

    source_age = _n(conversion.get("source_age_seconds"))
    if source_age is None or source_age > 180:
        return []

    shift = cfd - spot
    projected = []
    for row in _confirmed_bars(parsed, timeframe):
        item = dict(row)
        for key in ("open", "high", "low", "close"):
            value = _n(item.get(key))
            if value is None:
                projected = []
                break
            item[key] = round(value + shift, 8)
        if not projected and any(_n(item.get(key)) is None for key in ("open", "high", "low", "close")):
            return []
        item["price_basis"] = "CFD_EQUIVALENT_FROM_XAUUSD_SPOT"
        item["basis_shift"] = round(shift, 8)
        projected.append(item)
    return projected


def _wall_levels(parsed: dict[str, Any]) -> dict[str, float | None]:
    """Return walls in the canonical CFD coordinate."""
    raw = parsed.get("raw_series") or {}
    conversion = parsed.get("price_conversion") or {}
    if conversion.get("basis_aligned") is not True:
        return {"call_wall": None, "put_wall": None, "gamma_flip": None}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    if any(_n(gamma.get(k)) is not None for k in ("call_wall", "put_wall", "gamma_flip")):
        return {
            "call_wall": _n(gamma.get("call_wall")),
            "put_wall": _n(gamma.get("put_wall")),
            "gamma_flip": _n(gamma.get("gamma_flip") if gamma.get("gamma_flip") is not None else gamma.get("gamma_wall")),
        }

    gex = raw.get("gex") or {}
    future = _n(parsed.get("future_price"))
    cfd = _n(parsed.get("cfd_price"))

    def to_cfd(value: Any) -> float | None:
        raw_value = _n(value)
        if raw_value is None:
            return None
        if future is None or cfd is None:
            return raw_value
        return round(raw_value - future + cfd, 5)

    return {
        "call_wall": to_cfd(gex.get("call_wall")),
        "put_wall": to_cfd(gex.get("put_wall")),
        "gamma_flip": to_cfd(gex.get("gamma_flip") if gex.get("gamma_flip") is not None else gex.get("gamma_wall")),
    }

def _oi_delta(row: dict[str, Any], side: str) -> float | None:
    keys = (
        ("oi_delta_call", "oiCallChange", "call_oi_change")
        if side == "call"
        else ("oi_delta_put", "oiPutChange", "put_oi_change")
    )
    for key in keys:
        value = _n(row.get(key))
        if value is not None:
            return value
    return None


def _strike(row: dict[str, Any], parsed: dict[str, Any]) -> float | None:
    value = _n(row.get("strike_cfd"))
    if value is not None:
        return value
    raw = None
    for key in ("strike", "level"):
        raw = _n(row.get(key))
        if raw is not None:
            break
    if raw is None:
        return None
    conversion = parsed.get("price_conversion") or {}
    if conversion.get("basis_aligned") is not True:
        return None
    basis = _n(parsed.get("basis_diff"))
    return raw - basis if basis is not None else None


def _recent_wall_interactions(
    bars: list[dict[str, Any]],
    walls: dict[str, float | None],
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Detect wall interaction events and measure the immediate price response."""
    events: list[dict[str, Any]] = []
    clean_bars = []
    for row in bars:
        ts = row.get("bar_time") or row.get("datetime")
        high, low, close = _n(row.get("high")), _n(row.get("low")), _n(row.get("close"))
        if None in (high, low, close) or ts is None:
            continue
        clean_bars.append((str(ts), row, high, low, close))

    clean_bars.sort(key=lambda x: x[0])

    for idx, (ts, row, high, low, close) in enumerate(clean_bars[-limit:]):
        for name, level in walls.items():
            if level is None:
                continue
            tol = max(abs(level) * 0.00005, 0.05)
            touched = low <= level + tol and high >= level - tol
            if not touched:
                continue

            if name == "call_wall":
                reaction = "ACCEPT_UP" if close >= level + tol else "REJECT_UP"
            elif name == "put_wall":
                reaction = "ACCEPT_DOWN" if close <= level - tol else "REJECT_DOWN"
            else:
                reaction = "CROSS_UP" if close >= level + tol else "CROSS_DOWN"

            future_rows = clean_bars[-limit:][idx + 1:idx + 4]
            future_closes = [x[4] for x in future_rows]
            future_highs = [x[2] for x in future_rows]
            future_lows = [x[3] for x in future_rows]
            response_end = future_closes[-1] if future_closes else close
            if name == "call_wall":
                response_direction = "UP" if response_end > close else "DOWN" if response_end < close else "FLAT"
                excursion = (max(future_highs) - close) if future_highs else 0.0
            elif name == "put_wall":
                response_direction = "DOWN" if response_end < close else "UP" if response_end > close else "FLAT"
                excursion = (close - min(future_lows)) if future_lows else 0.0
            else:
                response_direction = "UP" if response_end > close else "DOWN" if response_end < close else "FLAT"
                excursion = max(
                    (max(future_highs) - close) if future_highs else 0.0,
                    (close - min(future_lows)) if future_lows else 0.0,
                )

            events.append({
                "event": "WALL_INTERACTION",
                "wall": name.upper(),
                "level": level,
                "reaction": reaction,
                "time": ts,
                "close": close,
                "high": high,
                "low": low,
                "response_3bars": response_end,
                "response_direction": response_direction,
                "max_favorable_excursion": round(max(0.0, excursion), 5),
                "follow_through": response_direction in {"UP", "DOWN"},
            })

    events.sort(key=lambda x: str(x.get("time") or ""))
    # Collapse duplicate wall hits on the same timestamp/level.
    deduped = []
    seen = set()
    for event in events:
        key = (event.get("time"), event.get("wall"), event.get("level"), event.get("reaction"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(event)
    return deduped



def _annotate_wall_event_freshness(
    wall_events: list[dict[str, Any]],
    m15_bars: list[dict[str, Any]],
    *,
    as_of: datetime | None = None,
    max_age_bars: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Use wall events only when their actual timestamp is within the last 3 M15 bars.

    Missing as-of time is deliberately not fresh: an event cannot be called
    current merely because it is the newest row in an old cached OHLC array.
    """
    annotated: list[dict[str, Any]] = []
    fresh: list[dict[str, Any]] = []
    horizon_seconds = max_age_bars * 15 * 60
    for event in wall_events:
        item = dict(event)
        event_time = _timestamp(item.get("time"))
        age_seconds = (as_of - event_time).total_seconds() if as_of is not None and event_time is not None else None
        age_bars = int(age_seconds // 900) if age_seconds is not None and age_seconds >= 0 else None
        item["age_m15_bars"] = age_bars
        item["age_seconds"] = round(age_seconds, 1) if age_seconds is not None else None
        item["fresh_for_intraday"] = (
            age_seconds is not None and 0 <= age_seconds <= horizon_seconds
        )
        annotated.append(item)
        if item["fresh_for_intraday"]:
            fresh.append(item)
    return annotated, fresh


def _structure_events(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    technical = parsed.get("technical_context") or {}
    out: list[dict[str, Any]] = []
    for tf in ("m5", "m15", "h1"):
        context = technical.get(tf) or {}
        for key, label in (("sweep", "LIQUIDITY_SWEEP"), ("bos", "BOS"), ("choch", "CHoCH")):
            value = str(context.get(key) or "none")
            if value.lower() != "none":
                out.append({
                    "event": label,
                    "timeframe": tf.upper(),
                    "value": value,
                    "level": _n(context.get("level") or context.get("price")),
                    "time": context.get("event_time") or context.get("bar_time"),
                })
        fvg = context.get("fvg") or {}
        if fvg:
            out.append({
                "event": "FVG",
                "timeframe": tf.upper(),
                "value": fvg,
                "level": _n(fvg.get("mid") or fvg.get("low") or fvg.get("high")),
                "time": context.get("event_time") or context.get("bar_time"),
            })
    out.sort(key=lambda x: str(x.get("time") or ""))
    return out


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        stamp = value
    elif value:
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    else:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def _confirmed_bars(parsed: dict[str, Any], timeframe: str) -> list[dict[str, Any]]:
    """Return sorted, deduplicated closed bars only; open candles never confirm an event."""
    minutes = {"m1": 1, "m5": 5, "m15": 15, "h1": 60, "h4": 240}.get(timeframe)
    if minutes is None:
        return []
    as_of = _timestamp(parsed.get("observed_at") or parsed.get("retrieved_at"))
    rows: dict[datetime, dict[str, Any]] = {}
    for source in _bars(parsed, timeframe):
        stamp = _timestamp(source.get("bar_time") or source.get("datetime"))
        if stamp is None or (as_of is not None and stamp > as_of):
            continue
        if source.get("is_final") is False:
            continue
        if as_of is not None and stamp + timedelta(minutes=minutes) > as_of:
            continue
        if any(_n(source.get(key)) is None for key in ("open", "high", "low", "close")):
            continue
        row = dict(source)
        row["_event_time"] = stamp
        rows[stamp] = row
    return [rows[key] for key in sorted(rows)]


def _window_from_m1(
    bars: list[dict[str, Any]],
    minutes: int,
    *,
    as_of: datetime | None,
) -> dict[str, Any]:
    """Measure an exact clock window; a sparse 60-row sample is not a 60-minute path."""
    expected = minutes
    if as_of is None:
        return {
            "status": "UNKNOWN",
            "minutes": minutes,
            "bars": 0,
            "expected_bars": expected,
            "coverage_pct": 0.0,
            "reason": "AS_OF_TIME_MISSING",
        }

    window_end = as_of.replace(second=0, microsecond=0) - timedelta(minutes=1)
    window_start = window_end - timedelta(minutes=minutes - 1)
    by_time = {
        row.get("_event_time"): row
        for row in bars
        if isinstance(row.get("_event_time"), datetime)
        and window_start <= row["_event_time"] <= window_end
    }
    expected_times = [
        window_start + timedelta(minutes=index)
        for index in range(expected)
    ]
    selected = [by_time[stamp] for stamp in expected_times if stamp in by_time]
    count = len(selected)
    coverage = round(100.0 * count / expected, 1)
    missing = [stamp for stamp in expected_times if stamp not in by_time]
    latest = selected[-1] if selected else None
    latest_time = latest.get("_event_time") if latest else None
    age = (
        max(0.0, (as_of - (latest_time + timedelta(minutes=1))).total_seconds())
        if latest_time is not None else None
    )
    starts = [row for row in selected if _n(row.get("open")) is not None]
    closes = [row for row in selected if _n(row.get("close")) is not None]
    highs = [_n(row.get("high")) for row in selected if _n(row.get("high")) is not None]
    lows = [_n(row.get("low")) for row in selected if _n(row.get("low")) is not None]
    start = _n(starts[0].get("open")) if starts else None
    end = _n(closes[-1].get("close")) if closes else None
    move = end - start if start is not None and end is not None else None

    prior_bars = [
        row for row in bars
        if isinstance(row.get("_event_time"), datetime) and row["_event_time"] < window_start
    ][-20:]
    prior_ranges = [
        float(_n(row.get("high")) - _n(row.get("low")))
        for row in prior_bars
        if _n(row.get("high")) is not None and _n(row.get("low")) is not None
    ]
    baseline = median(prior_ranges) if len(prior_ranges) >= 10 else None
    latest_range = (
        float(_n(latest.get("high")) - _n(latest.get("low")))
        if latest is not None else None
    )

    status = "VALID"
    reason = "CONTIGUOUS_CLOSED_BARS"
    if count == 0:
        latest_any = max(
            (row["_event_time"] for row in bars if isinstance(row.get("_event_time"), datetime)),
            default=None,
        )
        latest_any_age = (
            max(0.0, (as_of - (latest_any + timedelta(minutes=1))).total_seconds())
            if latest_any is not None else None
        )
        if latest_any is None:
            status, reason = "NO_DATA", "NO_BARS_IN_WINDOW"
        elif latest_any_age is not None and latest_any_age > 180:
            status, reason = "STALE", "LATEST_CLOSED_M1_BAR_TOO_OLD"
            age = latest_any_age
            latest_time = latest_any
        else:
            status, reason = "NO_DATA", "NO_BARS_IN_WINDOW"
    elif count != expected:
        status, reason = "PARTIAL", "MISSING_OR_GAPPED_M1_BARS"
    elif age is None or age > 180:
        status, reason = "STALE", "LATEST_CLOSED_M1_BAR_TOO_OLD"

    return {
        "status": status,
        "reason": reason,
        "minutes": minutes,
        "bars": count,
        "expected_bars": expected,
        "missing_bars": len(missing),
        "coverage_pct": coverage,
        "start_price": start,
        "end_price": end,
        "move": round(move, 5) if move is not None else None,
        "move_pct": round(move / start * 100.0, 5) if move is not None and start not in (None, 0) else None,
        "direction": "UP" if move is not None and move > 0 else "DOWN" if move is not None and move < 0 else "FLAT" if move is not None else "UNKNOWN",
        "high": max(highs) if highs else None,
        "low": min(lows) if lows else None,
        "range": round(max(highs) - min(lows), 5) if highs and lows else None,
        "latest_bar_time": latest_time.isoformat() if latest_time is not None else None,
        "data_age_seconds": round(age, 1) if age is not None else None,
        "latest_bar_range": latest_range,
        "range_baseline": round(baseline, 5) if baseline is not None else None,
        "range_expansion": round(latest_range / baseline, 3) if latest_range is not None and baseline not in (None, 0) else None,
    }


def _price_journey(parsed: dict[str, Any]) -> dict[str, Any]:
    """Build a point-in-time OHLC path from closed M1 bars plus M5/M15/H1 context.

    The M1 series stays in its own XAU/USD source basis; it is not silently
    mixed with the current CFD quote or futures basis.
    """
    current = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))
    if current is None:
        return {"status": "UNKNOWN", "windows": {}, "timeframes": {}}

    as_of = _timestamp(parsed.get("observed_at") or parsed.get("retrieved_at"))
    m1 = _confirmed_bars(parsed, "m1")
    windows = {
        label: _window_from_m1(m1, minutes, as_of=as_of)
        for label, minutes in (("1m", 1), ("5m", 5), ("15m", 15), ("1h", 60))
    }
    journey: dict[str, Any] = {
        "status": "VALID" if any(x["status"] == "VALID" for x in windows.values()) else "PARTIAL",
        "current_price": current,
        "current_price_reference": "Twelve Data XAU/USD",
        "ohlc_price_reference": str((parsed.get("technical_context") or {}).get("symbol") or "XAU/USD"),
        "as_of": as_of.isoformat() if as_of is not None else None,
        "windows": windows,
        "timeframes": {},
    }
    for tf in ("m5", "m15", "h1"):
        bars = _confirmed_bars(parsed, tf)
        if len(bars) < 2:
            continue
        closes = _close_series(bars)
        ranges = _range_series(bars)
        window = bars[-24:]
        origin = _n(window[0].get("open")) or closes[0]
        prior = closes[-2] if len(closes) >= 2 else closes[-1]
        end = closes[-1]
        move = end - origin if origin is not None else None
        range_now = ranges[-1] if ranges else None
        baseline = median(ranges[-20:-1]) if len(ranges) >= 6 else None
        journey["timeframes"][tf] = {
            "origin_close": origin,
            "prior_close": prior,
            "current_close": end,
            "move_from_origin": move,
            "direction": "UP" if move is not None and move > 0 else "DOWN" if move is not None and move < 0 else "FLAT" if move is not None else "UNKNOWN",
            "range_now": range_now,
            "range_baseline": baseline,
            "range_expansion": round(range_now / baseline, 3) if range_now is not None and baseline not in (None, 0) else None,
            "recent_high": max((_n(x.get("high")) for x in window if _n(x.get("high")) is not None), default=None),
            "recent_low": min((_n(x.get("low")) for x in window if _n(x.get("low")) is not None), default=None),
            "bars": len(bars),
            "latest_bar_time": bars[-1]["_event_time"].isoformat(),
        }
    return journey


def _squeeze_proxy(parsed: dict[str, Any], walls: dict[str, float | None], journey: dict[str, Any]) -> dict[str, Any]:
    """Estimate squeeze conditions without pretending to observe a tape."""
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    net_gex = _n(gamma.get("net_gex"))
    technical = parsed.get("technical_context") or {}
    m5 = technical.get("m5") or {}
    m15 = technical.get("m15") or {}
    price = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))

    score = 0
    reasons: list[str] = []
    direction_votes: list[str] = []

    if net_gex is not None and net_gex < 0:
        score += 1
        reasons.append("NEGATIVE_GEX")

    m5_expand = ((journey.get("timeframes") or {}).get("m5") or {}).get("range_expansion")
    m15_expand = ((journey.get("timeframes") or {}).get("m15") or {}).get("range_expansion")
    if (m5_expand or 0) >= 1.5 or (m15_expand or 0) >= 1.5:
        score += 1
        reasons.append("RANGE_EXPANSION")

    m5_bos = str(m5.get("bos") or "").lower()
    m15_bos = str(m15.get("bos") or "").lower()
    if "bullish_bos" in m5_bos or "bearish_bos" in m5_bos:
        score += 1
        reasons.append("M5_BOS")
        direction_votes.append("UP" if "bullish" in m5_bos else "DOWN")
    if "bullish_bos" in m15_bos or "bearish_bos" in m15_bos:
        score += 1
        reasons.append("M15_BOS")
        direction_votes.append("UP" if "bullish" in m15_bos else "DOWN")

    strict_break = False
    break_direction = "UNKNOWN"
    if price is not None:
        call_wall, put_wall = walls.get("call_wall"), walls.get("put_wall")
        if call_wall is not None and price > call_wall:
            strict_break = True
            break_direction = "UP"
        elif put_wall is not None and price < put_wall:
            strict_break = True
            break_direction = "DOWN"
    if strict_break:
        score += 1
        reasons.append("STRICT_WALL_BREAK")
        direction_votes.append(break_direction)

    direction = (
        "UP" if direction_votes.count("UP") > direction_votes.count("DOWN")
        else "DOWN" if direction_votes.count("DOWN") > direction_votes.count("UP")
        else "MIXED"
    )
    status = "CONFIRMED_PROXY" if score >= 4 else "DEVELOPING" if score >= 2 else "NOT_CONFIRMED"

    # A squeeze can fail after a prior excursion through the wall even when
    # the live price has already returned inside the level. Use recent OHLC
    # excursion as the observable failure proxy.
    squeeze_failure = False
    m5_journey = (journey.get("timeframes") or {}).get("m5") or {}
    recent_high = _n(m5_journey.get("recent_high"))
    recent_low = _n(m5_journey.get("recent_low"))
    call_wall = walls.get("call_wall")
    put_wall = walls.get("put_wall")
    if direction == "UP" and call_wall is not None and price is not None:
        if recent_high is not None and recent_high > call_wall and price < call_wall:
            squeeze_failure = True
    elif direction == "DOWN" and put_wall is not None and price is not None:
        if recent_low is not None and recent_low < put_wall and price > put_wall:
            squeeze_failure = True

    return {
        "status": "SQUEEZE_FAILURE" if squeeze_failure else status,
        "score": score,
        "max_score": 5,
        "direction": direction,
        "already_broke_wall": strict_break,
        "failure": squeeze_failure,
        "reasons": reasons,
        "limitations": [
            "This is a market-structure squeeze proxy, not a direct squeeze tape measurement.",
            "Aggressor/order-book data is not available in the options chain.",
        ],
    }


def _positioning_events(parsed: dict[str, Any], walls: dict[str, float | None]) -> list[dict[str, Any]]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    price = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))
    events: list[dict[str, Any]] = []

    distances = []
    for row in rows:
        strike = _strike(row, parsed)
        if strike is not None:
            distances.append(strike)
    gaps = sorted(
        set(
            round(abs(b - a), 6)
            for a, b in zip(sorted(distances), sorted(distances)[1:])
            if abs(b - a) > 0
        )
    )
    strike_step = median(gaps) if gaps else 5.0
    proximity = max(strike_step * 1.5, 3.0)

    for row in rows:
        strike = _strike(row, parsed)
        if strike is None:
            continue
        for side in ("call", "put"):
            delta = _oi_delta(row, side)
            if delta is None or delta == 0:
                continue
            wall_name = "call_wall" if side == "call" else "put_wall"
            wall = walls.get(wall_name)
            near_wall = wall is not None and abs(strike - wall) <= proximity
            event_type = f"{'OI_BUILD' if delta > 0 else 'OI_UNWIND'}_{side.upper()}"
            events.append({
                "event": event_type,
                "side": side.upper(),
                "strike": strike,
                "delta_oi": delta,
                "near_wall": near_wall,
                "wall": wall_name.upper() if near_wall else None,
                "distance_from_price": abs(strike - price) if price is not None else None,
            })

    events.sort(key=lambda x: abs(x.get("delta_oi") or 0), reverse=True)
    return events[:24]


def _player_hypotheses(
    parsed: dict[str, Any],
    positioning: list[dict[str, Any]],
    wall_events: list[dict[str, Any]],
    squeeze: dict[str, Any],
) -> dict[str, Any]:
    """Convert positioning into competing hypotheses without fake participant IDs."""
    call_events = [x for x in positioning if x["side"] == "CALL"]
    put_events = [x for x in positioning if x["side"] == "PUT"]

    def latest_for_wall(name: str) -> dict[str, Any]:
        return next((x for x in reversed(wall_events) if x.get("wall") == name), {})

    def side_hypothesis(side_events: list[dict[str, Any]], side: str) -> dict[str, Any]:
        build = [x for x in side_events if x["delta_oi"] > 0]
        unwind = [x for x in side_events if x["delta_oi"] < 0]
        nearest = min(
            side_events,
            key=lambda x: x["distance_from_price"] if x["distance_from_price"] is not None else 1e18,
            default=None,
        )
        wall_name = "CALL WALL" if side == "CALL" else "PUT WALL"
        wall = next((x for x in side_events if x.get("near_wall")), None)
        response = latest_for_wall(wall_name).get("reaction") or ""

        if side == "CALL":
            if response == "ACCEPT_UP":
                read = "Call-side activity is being validated by observed price acceptance above the call-side node."
                counter = "Do not chase the first break; require acceptance/retest. A failed reclaim weakens the upside thesis."
            elif response == "REJECT_UP":
                read = "Call-side activity sits at an area where price has recently been rejected; this is compatible with overhead supply/hedging pressure."
                counter = "A clean reclaim and acceptance above the node invalidates the rejection read."
            else:
                read = "Call-side OI activity marks an upside decision area, but OI alone cannot identify bought calls versus written calls."
                counter = "Use price acceptance/rejection plus IV/volatility response to resolve the competing hypotheses."
        else:
            if response == "ACCEPT_DOWN":
                read = "Put-side activity is being validated by observed price acceptance below the put-side node."
                counter = "Do not chase the breakdown; require acceptance/retest. A reclaim weakens the downside thesis."
            elif response == "REJECT_DOWN":
                read = "Put-side activity sits at an area where price has recently rejected lower prices; this is compatible with support/hedging pressure."
                counter = "A clean breakdown and acceptance below the node invalidates the support read."
            else:
                read = "Put-side OI activity marks a downside decision area, but OI alone cannot identify bought puts versus written puts."
                counter = "Use price acceptance/rejection plus IV/volatility response to resolve the competing hypotheses."

        return {
            "side": side,
            "largest_build": max(build, key=lambda x: abs(x["delta_oi"]), default=None),
            "largest_unwind": max(unwind, key=lambda x: abs(x["delta_oi"]), default=None),
            "nearest_activity": nearest,
            "read": read,
            "counter_game": counter,
            "wall_reaction": latest_for_wall(wall_name),
            "limitations": ["OI change alone does not identify aggressor side or dealer/customer identity."],
            "wall_reference": wall or {"wall": wall_name},
        }

    call = side_hypothesis(call_events, "CALL")
    put = side_hypothesis(put_events, "PUT")

    return {
        "call": call,
        "put": put,
        "trapped_side": (
            "POSSIBLE_CALL_TRAP" if call["wall_reaction"].get("reaction") == "REJECT_UP" and call_events
            else "POSSIBLE_PUT_TRAP" if put["wall_reaction"].get("reaction") == "REJECT_DOWN" and put_events
            else "UNKNOWN"
        ),
        "counter_game": "Wait for the market to resolve the wall through acceptance/rejection; do not infer participant identity from OI alone.",
        "squeeze_context": {
            "status": squeeze.get("status"),
            "direction": squeeze.get("direction"),
            "failure": squeeze.get("failure"),
        },
    }


def _positioning_flow_matrix(
    parsed: dict[str, Any],
    history: dict[str, Any] | None,
) -> dict[str, Any]:
    """Describe OI change in context of price/IV movement, without aggressor claims."""
    raw = parsed.get("raw_series") or {}
    totals = raw.get("totals") or {}
    price_now = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))
    iv_now = _n(parsed.get("vol"))
    baseline = history.get("hour_ago") if isinstance(history, dict) else None
    price_old = _n((baseline or {}).get("market_price")) or _n((baseline or {}).get("spot_price")) or _n((baseline or {}).get("cfd_price")) or _n((baseline or {}).get("cfd_price"))
    iv_old = _n((baseline or {}).get("vol"))

    dp = _n(totals.get("oi_delta_put"))
    dc = _n(totals.get("oi_delta_call"))
    price_change = price_now - price_old if price_now is not None and price_old is not None else None
    iv_change = iv_now - iv_old if iv_now is not None and iv_old is not None else None

    if price_change is None:
        quadrant = "UNKNOWN"
    elif price_change > 0 and dc is not None and dc > 0:
        quadrant = "PRICE_UP_CALL_OI_UP"
    elif price_change > 0 and dp is not None and dp > 0:
        quadrant = "PRICE_UP_PUT_OI_UP"
    elif price_change < 0 and dc is not None and dc > 0:
        quadrant = "PRICE_DOWN_CALL_OI_UP"
    elif price_change < 0 and dp is not None and dp > 0:
        quadrant = "PRICE_DOWN_PUT_OI_UP"
    else:
        quadrant = "MIXED_OR_UNRESOLVED"

    return {
        "price_change": price_change,
        "iv_change": iv_change,
        "call_delta_oi": dc,
        "put_delta_oi": dp,
        "quadrant": quadrant,
        "interpretation": (
            "This is a context matrix, not a buy/sell classifier. "
            "Option price/volume or aggressor data would be needed to identify whether OI was bought or written."
        ),
    }


def _positioning_intent_hypotheses(
    parsed: dict[str, Any],
    history: dict[str, Any] | None,
    positioning: list[dict[str, Any]],
    wall_events: list[dict[str, Any]],
    squeeze: dict[str, Any],
    journey: dict[str, Any],
) -> dict[str, Any]:
    """Infer what the current positioning is *compatible with*.

    This is intentionally a hypothesis engine, not a participant classifier.
    OI only tells us that the outstanding position changed; it does not reveal
    whether the new position was bought or written. We therefore combine:
    OI direction + price response + IV response + wall acceptance/rejection +
    gamma regime, then emit a ranked hypothesis, dealer mechanism, and the
    price event that would confirm or invalidate it.
    """
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or {}
    volatility = state.get("volatility") or {}

    current_spot = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))
    price_reference = "TWELVE_DATA_XAU_USD" if current_spot is not None else "UNAVAILABLE"
    price_now = current_spot
    iv_now = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    baseline = history.get("hour_ago") if isinstance(history, dict) else None
    price_old = _n((baseline or {}).get("market_price")) or _n((baseline or {}).get("spot_price"))
    iv_old = _n((baseline or {}).get("vol"))
    price_change = price_now - price_old if price_now is not None and price_old is not None else None
    iv_change = iv_now - iv_old if iv_now is not None and iv_old is not None else None

    net_gex = _n(gamma.get("net_gex"))
    dealer_regime = (
        "POSITIVE_GAMMA" if net_gex is not None and net_gex > 0
        else "NEGATIVE_GAMMA" if net_gex is not None and net_gex < 0
        else "NEAR_ZERO_GAMMA" if net_gex == 0
        else "UNKNOWN"
    )

    latest = {
        "CALL": next((x for x in reversed(wall_events) if x.get("wall") == "CALL_WALL"), {}),
        "PUT": next((x for x in reversed(wall_events) if x.get("wall") == "PUT_WALL"), {}),
    }

    hypotheses: list[dict[str, Any]] = []

    for event in positioning:
        side = str(event.get("side") or "").upper()
        delta = _n(event.get("delta_oi"))
        strike = _n(event.get("strike"))
        if side not in {"CALL", "PUT"} or delta is None:
            continue

        reaction = str((latest.get(side) or {}).get("reaction") or "")
        response_direction = str((latest.get(side) or {}).get("response_direction") or "")
        building = delta > 0
        action = "BUILD" if building else "UNWIND"

        score = 0
        evidence: list[str] = []
        candidates: list[tuple[str, int, str]] = []

        if side == "CALL":
            if price_change is not None and price_change > 0 and building:
                candidates.append((
                    "UPSIDE_DEMAND_OR_HEDGE",
                    2,
                    "ราคาเดินขึ้นพร้อม Call OI เพิ่ม ฝั่งขึ้นจึงมีหลักฐานเพิ่ม แต่ยังแยกไม่ได้ว่าเป็น Call ซื้อหรือ Call เขียน",
                ))
            elif price_change is not None and price_change < 0 and building:
                candidates.append((
                    "CALL_SUPPLY_OR_OVERHEAD_HEDGE",
                    1,
                    "Call OI เพิ่มแต่ราคาไม่เดินตาม ฝั่ง Call จึงอาจทำหน้าที่เป็นโซน supply/hedge มากกว่าจะเป็นแรงพาราคาขึ้น",
                ))
            elif not building:
                candidates.append((
                    "CALL_RISK_REDUCTION",
                    1,
                    "Call OI ลดลง สะท้อนการลดสถานะบางส่วน แต่บอกไม่ได้ว่าเป็นการปิด Call short หรือขายทำกำไรของ Call long",
                ))
        elif side == "PUT":
            if price_change is not None and price_change < 0 and building:
                candidates.append((
                    "DOWNSIDE_DEMAND_OR_HEDGE",
                    2,
                    "ราคาลงพร้อม Put OI เพิ่ม ฝั่งลงจึงมีหลักฐานเพิ่ม แต่ยังแยกไม่ได้ว่าเป็น Put ซื้อหรือ Put เขียน",
                ))
            elif price_change is not None and price_change > 0 and building:
                candidates.append((
                    "PUT_SUPPORT_OR_HEDGE",
                    1,
                    "Put OI เพิ่มแต่ราคายังไม่ลง ฝั่ง Put จึงอาจกำลังทำหน้าที่เป็น support/hedge มากกว่าจะเป็นแรงพาราคาลง",
                ))
            elif not building:
                candidates.append((
                    "PUT_RISK_REDUCTION",
                    1,
                    "Put OI ลดลง สะท้อนการลดสถานะบางส่วน แต่บอกไม่ได้ว่าเป็นการปิด Put short หรือขายทำกำไรของ Put long",
                ))

        if reaction == "ACCEPT_UP" and side == "CALL" and building:
            candidates.append((
                "CALL_POSITIONING_VALIDATED",
                3,
                "Call OI เพิ่มและราคายอมรับเหนือ Call Wall",
            ))
            evidence.append("CALL_WALL_ACCEPTED")
        elif reaction == "REJECT_UP" and side == "CALL" and building:
            candidates.append((
                "CALL_BREAKOUT_TRAP_OR_SUPPLY",
                3,
                "Call OI เพิ่มแต่ราคาถูกปฏิเสธเหนือ Call Wall",
            ))
            evidence.append("CALL_WALL_REJECTED")

        if reaction == "ACCEPT_DOWN" and side == "PUT" and building:
            candidates.append((
                "PUT_POSITIONING_VALIDATED",
                3,
                "Put OI เพิ่มและราคายอมรับใต้ Put Wall",
            ))
            evidence.append("PUT_WALL_ACCEPTED")
        elif reaction == "REJECT_DOWN" and side == "PUT" and building:
            candidates.append((
                "PUT_BREAKDOWN_TRAP_OR_SUPPORT",
                3,
                "Put OI เพิ่มแต่ราคาถูกปฏิเสธใต้ Put Wall",
            ))
            evidence.append("PUT_WALL_REJECTED")

        if iv_change is not None:
            if iv_change > 0:
                evidence.append("IV_RISING")
                score += 1
            elif iv_change < 0:
                evidence.append("IV_FALLING")

        if event.get("near_wall"):
            evidence.append("NEAR_WALL")
            score += 1

        if response_direction in {"UP", "DOWN"}:
            evidence.append(f"WALL_RESPONSE_{response_direction}")

        if not candidates:
            candidates.append((
                "POSITIONING_UNRESOLVED",
                0,
                "OI เปลี่ยนแล้ว แต่ราคา/IV/wall response ยังไม่พอแยกว่าตลาดกำลังเร่งหรือรับ premium อยู่",
            ))

        candidates.sort(key=lambda x: x[1], reverse=True)
        label, base_score, read = candidates[0]
        score += base_score

        if squeeze.get("status") in {"CONFIRMED_PROXY", "DEVELOPING"} and building:
            if (side == "CALL" and squeeze.get("direction") == "UP") or (
                side == "PUT" and squeeze.get("direction") == "DOWN"
            ):
                evidence.append("SQUEEZE_DIRECTION_ALIGNS")
                score += 1

        if dealer_regime == "NEGATIVE_GAMMA":
            dealer_mechanism = (
                "ถ้าราคายืนยันทางเดียวกันต่อ การ hedge มีโอกาสช่วยขยาย move; "
                "ถ้ากลับเข้ากรอบเร็ว ภาพ squeeze จะอ่อนลง"
            )
        elif dealer_regime == "POSITIVE_GAMMA":
            dealer_mechanism = (
                "การ hedge มีแนวโน้มต้านการเร่งของราคา จึงต้องการ acceptance ที่ชัดกว่าปกติก่อนเรียกว่า trend ใหม่"
            )
        elif dealer_regime == "NEAR_ZERO_GAMMA":
            dealer_mechanism = "Net GEX ใกล้ศูนย์ จึงยังระบุทิศทางแรง hedge ของ dealer ไม่ได้"
        else:
            dealer_mechanism = "ยังระบุกลไก hedge จาก Net GEX ไม่ได้"

        if label in {"CALL_POSITIONING_VALIDATED", "UPSIDE_DEMAND_OR_HEDGE"}:
            confirm = f"ให้ราคาอยู่เหนือ {_fmt(strike)} และรีเทสต์แล้วยังรับได้" if strike is not None else "ให้ราคาเดินขึ้นต่อและยืนเหนือ node เดิม"
            invalidate = f"ถ้ากลับต่ำกว่า {_fmt(strike)}" if strike is not None else "ถ้ากลับเข้าใต้ node"
            our_action = "ไม่ไล่แท่งแรก; รอ acceptance/retest แล้วค่อยตาม"
        elif label in {"CALL_BREAKOUT_TRAP_OR_SUPPLY", "CALL_SUPPLY_OR_OVERHEAD_HEDGE"}:
            confirm = "ให้ราคาผ่าน Call Wall แล้วรับกลับได้"
            invalidate = "ถ้ายังถูกปฏิเสธซ้ำและ IV ไม่ขยาย"
            our_action = "มองเป็นจุดตัดสินใจ ไม่ chase; ถ้า failed breakout ให้ระวังแรงกลับลง"
        elif label in {"PUT_POSITIONING_VALIDATED", "DOWNSIDE_DEMAND_OR_HEDGE"}:
            confirm = f"ให้ราคาต่ำกว่า {_fmt(strike)} และรีเทสต์แล้วยังไม่ผ่าน" if strike is not None else "ให้ราคาเดินลงต่อและยืนใต้ node"
            invalidate = f"ถ้ากลับเหนือ {_fmt(strike)}" if strike is not None else "ถ้ากลับเข้าเหนือ node"
            our_action = "ไม่ไล่แท่งแรก; รอ acceptance/retest แล้วค่อยตาม"
        elif label in {"PUT_BREAKDOWN_TRAP_OR_SUPPORT", "PUT_SUPPORT_OR_HEDGE"}:
            confirm = "ให้ราคาหลุด Put Wall แล้วรับด้านล่างได้"
            invalidate = "ถ้ายังถูกปฏิเสธลงและราคากลับเหนือ node"
            our_action = "อย่า short เพียงเพราะ Put OI เพิ่ม; รอ breakdown + acceptance"
        elif label.endswith("RISK_REDUCTION"):
            confirm = "ต้องเห็นราคายืนยันหลังการลด OI ว่าการคลายสถานะกำลังช่วยให้ trend ไปต่อหรือจบ"
            invalidate = "ราคากลับเข้าสู่ node เดิมอย่างรวดเร็ว"
            our_action = "ใช้เป็นสัญญาณว่ากระสุนของฝั่งเดิมอาจลดลง ไม่ใช่สัญญาณกลับตัวทันที"
        else:
            confirm = "ต้องให้ราคา + IV + wall response ไปทางเดียวกัน"
            invalidate = "ข้อมูลสามตัวไม่ไปในทางเดียวกัน"
            our_action = "รอดูหลักฐานเพิ่ม ยังไม่เลือกฝั่ง"

        hypotheses.append({
            "side": side,
            "strike": strike,
            "delta_oi": delta,
            "action": action,
            "hypothesis": label,
            "confidence_score": min(score, 6),
            "evidence": evidence,
            "read": read,
            "dealer_regime": dealer_regime,
            "dealer_mechanism": dealer_mechanism,
            "player_intent": "UNKNOWN",
            "player_intent_hypothesis": label,
            "confirm_with": confirm,
            "invalidate_with": invalidate,
            "our_action": our_action,
            "limitations": [
                "OI alone does not reveal buyer vs writer.",
                "Dealer/customer identity is not directly observed.",
            ],
        })

    hypotheses.sort(key=lambda x: x.get("confidence_score", 0), reverse=True)

    builds_call = [x for x in positioning if x.get("side") == "CALL" and (_n(x.get("delta_oi")) or 0) > 0]
    builds_put = [x for x in positioning if x.get("side") == "PUT" and (_n(x.get("delta_oi")) or 0) > 0]
    unwinds_call = [x for x in positioning if x.get("side") == "CALL" and (_n(x.get("delta_oi")) or 0) < 0]
    unwinds_put = [x for x in positioning if x.get("side") == "PUT" and (_n(x.get("delta_oi")) or 0) < 0]

    range_expansion = any(
        ((_n(((journey.get("timeframes") or {}).get(tf) or {}).get("range_expansion")) or 0.0) >= 1.5)
        for tf in ("m5", "m15")
    )

    if builds_call and builds_put:
        if iv_change is not None and iv_change > 0 and (range_expansion or squeeze.get("status") in {"DEVELOPING", "CONFIRMED_PROXY"}):
            game_label = "TWO_SIDED_VOLATILITY_DEMAND"
            game_read = "Call และ Put เพิ่มพร้อมกัน ขณะที่ IV/ช่วงราคาเร่งขึ้น ภาพนี้เข้ากับการเพิ่มความเสี่ยงต่อ volatility หรือ event มากกว่าการเลือกทิศทางข้างเดียว"
            game_action = "รอให้ราคาเลือกทางผ่าน Wall แล้วดู IV ว่าขยายต่อหรือยุบ; อย่าแปล OI สองฝั่งเป็น bullish/bearish ตรง ๆ"
        elif iv_change is not None and iv_change < 0 and not range_expansion:
            game_label = "TWO_SIDED_PREMIUM_SUPPLY_OR_PIN"
            game_read = "Call และ Put เพิ่มพร้อมกัน แต่ IV ลดและราคาไม่เร่ง ภาพนี้เข้ากับการวาง premium สองฝั่ง/ตลาดที่มีแรงกดให้อยู่ในกรอบมากกว่า"
            game_action = "เล่นขอบกรอบมากกว่ากลางกรอบ และรอการหลุดที่มี IV รองรับ"
        else:
            game_label = "TWO_SIDED_POSITIONING_UNRESOLVED"
            game_read = "Call และ Put เพิ่มพร้อมกัน จึงรู้ว่าความสนใจเพิ่มทั้งสองด้าน แต่ยังไม่รู้ว่าฝั่งไหนกำลังได้เปรียบ"
            game_action = "ใช้ราคา + IV + Wall response เป็นตัวตัดสิน"
    elif builds_call and unwinds_put and price_change is not None and price_change > 0:
        game_label = "DIRECTIONAL_UPSHIFT"
        game_read = "Call เพิ่มพร้อม Put ลดพร้อมกับราคาที่ขึ้น ภาพนี้ให้น้ำหนักกับการลดแรงฝั่ง Put และการเพิ่มความสนใจฝั่งขึ้น"
        game_action = "ต้องเห็น Call Wall ถูกยอมรับและ Put support ไม่ถูก reclaim กลับลงมา"
    elif builds_put and unwinds_call and price_change is not None and price_change < 0:
        game_label = "DIRECTIONAL_DOWNSHIFT"
        game_read = "Put เพิ่มพร้อม Call ลดพร้อมกับราคาที่ลง ภาพนี้ให้น้ำหนักกับการลดแรงฝั่ง Call และการเพิ่มความสนใจฝั่งลง"
        game_action = "ต้องเห็น Put Wall ถูกยอมรับด้านล่างและ Call node กลายเป็น resistance"
    else:
        game_label = "SINGLE_SIDED_OR_MIXED_POSITIONING"
        game_read = "การเปลี่ยน OI ยังไม่ให้ภาพ directional ที่ชัดพอ ต้องรอ price/IV/wall response เป็นตัวเฉลย"
        game_action = "ไม่เลือกฝั่งจาก OI เพียงตัวเดียว"

    if dealer_regime == "POSITIVE_GAMMA":
        dealer_read = "Dealer hedge มีแนวโน้มต้านการเร่งของราคา จึงต้องการ acceptance ที่ชัดเพื่อให้ move หลุดจากกรอบ"
    elif dealer_regime == "NEGATIVE_GAMMA":
        dealer_read = "Dealer hedge มีแนวโน้มตามการเคลื่อนไหวเมื่อราคาเร่ง จึงต้องระวัง break ที่เปลี่ยนเป็น squeeze ได้เร็ว"
    elif dealer_regime == "NEAR_ZERO_GAMMA":
        dealer_read = "Net GEX ใกล้ศูนย์ จึงยังสรุปกลไก hedge ของ dealer ไม่ได้"
    else:
        dealer_read = "ยังไม่มีข้อมูลพอจะประเมินแรง hedge ของ dealer"

    market_game = {
        "hypothesis": game_label,
        "read": game_read,
        "dealer_mechanism": dealer_read,
        "our_action": game_action,
        "price_change": price_change,
        "iv_change": iv_change,
        "call_build_count": len(builds_call),
        "put_build_count": len(builds_put),
        "call_unwind_count": len(unwinds_call),
        "put_unwind_count": len(unwinds_put),
    }

    return {
        "market_game": market_game,
        "price_reference": price_reference,
        "hypotheses": hypotheses[:12],
        "strongest": hypotheses[0] if hypotheses else None,
        "interpretation_contract": {
            "what_we_can_say": [
                "A positioning change is observable.",
                "A directional hypothesis can be strengthened by price/IV/wall response.",
                "Dealer hedge mechanism can be discussed from gamma regime.",
            ],
            "what_we_cannot_say": [
                "Who bought or wrote the option.",
                "That a dealer intentionally defended or attacked a strike.",
            ],
        },
    }


def _attach_wall_outcomes(parsed: dict[str, Any], wall_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Link observed wall interactions to later OHLC outcomes without look-ahead.

    Each outcome is measured on its own timeframe. M5 means the next 15 minutes
    of M5 bars; M15 means the next 15 minutes of M15 bars. Never mix the two
    bar streams when determining a wall event's response horizon.
    """
    try:
        from src.event_outcome_engine import measure_outcome
    except Exception:
        return wall_events

    series_by_tf = {"m5": _bars_in_cfd_basis(parsed, "m5"), "m15": _bars_in_cfd_basis(parsed, "m15")}
    for event in wall_events:
        reaction = str(event.get("reaction") or "").upper()
        expected_direction = {
            "ACCEPT_UP": "UP",
            "REJECT_UP": "DOWN",
            "ACCEPT_DOWN": "DOWN",
            "REJECT_DOWN": "UP",
            "CROSS_UP": "UP",
            "CROSS_DOWN": "DOWN",
        }
        direction = expected_direction.get(reaction, "UP" if "UP" in reaction else "DOWN")
        payload = {
            "event_time": event.get("time"),
            "level": event.get("level"),
            "direction": direction,
            "evidence": {"current_price": event.get("close")},
        }
        for tf, bars in series_by_tf.items():
            outcome = measure_outcome(payload, bars, horizon_seconds=900)
            if outcome is not None:
                event[f"outcome_{tf}_15m"] = outcome
    return wall_events


def _wall_migration(parsed: dict[str, Any], history: dict[str, Any] | None) -> dict[str, Any]:
    """Compare current canonical walls with the prior snapshot."""
    current = ((parsed.get("raw_series") or {}).get("market_state") or {}).get("gamma") or {}
    previous = (((history or {}).get("hour_ago") or {}).get("raw_series") or {}).get("market_state") or {}
    previous = previous.get("gamma") or {}

    migration = {}
    for side in ("call_wall", "put_wall", "gamma_flip"):
        now = _n(current.get(side))
        old = _n(previous.get(side))
        migration[side] = {
            "current": now,
            "previous": old,
            "change": round(now - old, 5) if now is not None and old is not None else None,
            "status": "MOVED" if now is not None and old is not None and abs(now - old) > 0.01 else "STABLE" if now is not None and old is not None else "UNKNOWN",
        }
    return migration


def _dealer_hypothesis(parsed: dict[str, Any], walls: dict[str, float | None], journey: dict[str, Any], squeeze: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    net_gex = _n(gamma.get("net_gex"))
    price = _n(parsed.get("market_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("cfd_price"))
    near_wall = None
    for name in ("call_wall", "put_wall", "gamma_flip"):
        level = walls.get(name)
        if level is not None and price is not None:
            if near_wall is None or abs(price - level) < abs(price - near_wall["level"]):
                near_wall = {"name": name.upper(), "level": level}

    if net_gex is None:
        regime = "UNKNOWN"
        mechanism = "Dealer hedge regime cannot be estimated without Net GEX."
    elif net_gex > 0:
        regime = "POSITIVE_GAMMA"
        mechanism = "Positive gamma is consistent with hedging that dampens directional moves and can increase pin/mean-reversion pressure."
    elif net_gex < 0:
        regime = "NEGATIVE_GAMMA"
        mechanism = "Negative gamma is consistent with hedging that amplifies directional moves as price accelerates away from the local zone."
    else:
        regime = "NEAR_ZERO_GAMMA"
        mechanism = "Net GEX is near zero; the dealer hedge regime is indeterminate."

    return {
        "regime": regime,
        "net_gex": net_gex,
        "nearest_structure": near_wall,
        "mechanism": mechanism,
        "squeeze_link": squeeze.get("status"),
        "limitations": ["Dealer inventory is not directly observed; Net GEX is a positioning proxy."],
    }


def build_market_psychology(parsed: dict[str, Any], history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the full deterministic psychology evidence packet."""
    raw = parsed.get("raw_series") or {}
    walls = _wall_levels(parsed)
    journey = _price_journey(parsed)
    structure = _structure_events(parsed)
    # Wall events are calculated on M15 only. M5 remains a separate
    # execution/confirmation timeframe and must not be merged into the
    # structural wall-event stream.
    m15_bars = _bars_in_cfd_basis(parsed, "m15")
    wall_events = _recent_wall_interactions(m15_bars, walls)
    wall_events = _attach_wall_outcomes(parsed, wall_events)
    wall_events, fresh_wall_events = _annotate_wall_event_freshness(
        wall_events,
        m15_bars,
        as_of=_timestamp(parsed.get("observed_at") or parsed.get("retrieved_at")),
    )
    positioning = _positioning_events(parsed, walls)
    squeeze = _squeeze_proxy(parsed, walls, journey)
    dealer = _dealer_hypothesis(parsed, walls, journey, squeeze)
    players = _player_hypotheses(parsed, positioning, fresh_wall_events, squeeze)
    positioning_context = _positioning_flow_matrix(parsed, history)
    positioning_intent = _positioning_intent_hypotheses(parsed, history, positioning, fresh_wall_events, squeeze, journey)
    wall_migration = _wall_migration(parsed, history)

    last_wall = fresh_wall_events[-1] if fresh_wall_events else {}
    event = str(last_wall.get("reaction") or "").upper()
    if event == "ACCEPT_UP":
        state = "BREAK_ACCEPT_UP"
    elif event == "REJECT_UP":
        state = "FAILED_BREAKOUT"
    elif event == "ACCEPT_DOWN":
        state = "BREAK_ACCEPT_DOWN"
    elif event == "REJECT_DOWN":
        state = "FAILED_BREAKDOWN"
    elif any(x.get("event") == "LIQUIDITY_SWEEP" for x in structure):
        state = "LIQUIDITY_SWEEP"
    elif squeeze.get("status") in {"CONFIRMED_PROXY", "DEVELOPING"}:
        state = "GAMMA_ACCELERATION"
    else:
        state = "OBSERVE"

    return {
        "version": "market-psychology-v2",
        "status": "VALID" if journey.get("status") == "VALID" else "PARTIAL",
        "state": state,
        "walls": walls,
        "price_journey": journey,
        "structure_events": structure,
        "wall_events": wall_events[-12:],
        "fresh_wall_events": fresh_wall_events[-12:],
        "wall_event_freshness_m15_bars": 3,
        "options_wall_reference": {
            "basis": "OPTIONS_FUTURES_STRIKE",
            "status": "UNALIGNED_TO_TWELVE_DATA_SPOT",
            "call_wall": _n(((raw.get("gex") or {}).get("call_wall"))),
            "put_wall": _n(((raw.get("gex") or {}).get("put_wall"))),
            "gamma_flip": _n(((raw.get("gex") or {}).get("gamma_flip"))),
            "used_for_spot_interaction": False,
        },
        "positioning_events": positioning,
        "dealer": dealer,
        "players": players,
        "squeeze": squeeze,
        "positioning_context": positioning_context,
        "positioning_intent": positioning_intent,
        "wall_migration": wall_migration,
        "evidence_contract": {
            "observable": [
                "OHLC M1/M5/M15/H1 path in native XAU/USD source basis",
                "Wall interactions only after verified XAU/USD-to-CFD basis alignment",
                "wall levels / gamma regime",
                "per-strike OI change",
                "acceptance/rejection/sweep structure",
            ],
            "not_observable": [
                "actual dealer inventory",
            "CFD wall interaction when spot-to-CFD basis reference is unavailable",
                "customer identity",
                "option aggressor side when quote/trade initiation is absent",
            ],
        },
    }
