"""Deterministic market-psychology hypotheses from observable price and options data.

The module converts the evidence already available to Intraday-Oi into a
mechanism map: price journey, wall reactions, OI migration, squeeze pressure,
and competing player/dealer hypotheses. It never claims to observe hidden
dealer/customer identity.
"""
from __future__ import annotations

from statistics import mean
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bars(parsed: dict[str, Any], timeframe: str) -> list[dict[str, Any]]:
    return list(
        (((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe))
        or []
    )


def _rows(raw: dict[str, Any]) -> list[dict[str, Any]]:
    rows = raw.get("oi_positioning_rows") or raw.get("strike_rows") or []
    return [
        row for row in rows
        if isinstance(row, dict) and _n(row.get("strike")) is not None
    ]


def _range_stats(bars: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    valid = [
        row for row in bars
        if all(_n(row.get(k)) is not None for k in ("high", "low"))
    ]
    if not valid:
        return None, None
    ranges = [(_n(row["high"]) or 0.0) - (_n(row["low"]) or 0.0) for row in valid]
    if not ranges:
        return None, None
    return mean(ranges[-10:]), mean(ranges[:-10]) if len(ranges) > 10 else None


def _wall_reaction(
    bars: list[dict[str, Any]],
    level: float,
    side: str,
) -> dict[str, Any]:
    """Classify the most recent interaction with a real wall."""
    touches: list[dict[str, Any]] = []
    for row in bars:
        high, low, close = _n(row.get("high")), _n(row.get("low")), _n(row.get("close"))
        if None in (high, low, close) or not low <= level <= high:
            continue
        if side == "CALL":
            reaction = "ACCEPTED_ABOVE" if close >= level else "REJECTED_BELOW"
        else:
            reaction = "ACCEPTED_BELOW" if close <= level else "HELD_ABOVE"
        touches.append({
            "time": row.get("bar_time") or row.get("datetime"),
            "close": close,
            "reaction": reaction,
        })
    if not touches:
        return {"status": "NOT_TOUCHED", "touch_count": 0, "last": None}
    return {"status": "TOUCHED", "touch_count": len(touches), "last": touches[-1]}


def _price_journey(
    bars: list[dict[str, Any]],
    current: float | None,
    put_wall: float | None,
    call_wall: float | None,
    net_gex: float | None,
) -> dict[str, Any]:
    valid = [
        row for row in bars
        if all(_n(row.get(k)) is not None for k in ("open", "high", "low", "close"))
    ]
    if len(valid) < 3:
        return {"status": "UNKNOWN", "reason": "INSUFFICIENT_OHLC"}

    start = _n(valid[0]["open"])
    end = _n(valid[-1]["close"])
    if start is None or end is None:
        return {"status": "UNKNOWN", "reason": "MISSING_PRICE"}

    direction = "UP" if end > start else "DOWN" if end < start else "FLAT"
    origin_row = (
        min(valid, key=lambda row: _n(row["low"]) or float("inf"))
        if direction == "UP"
        else max(valid, key=lambda row: _n(row["high"]) or float("-inf"))
    )
    origin_price = _n(origin_row["low"] if direction == "UP" else origin_row["high"])
    highs = [_n(row["high"]) for row in valid if _n(row["high"]) is not None]
    lows = [_n(row["low"]) for row in valid if _n(row["low"]) is not None]
    path_range = max(highs) - min(lows)
    net_change = end - start
    travel = sum(
        abs((_n(row["close"]) or 0.0) - (_n(row["open"]) or 0.0))
        for row in valid
    )
    efficiency = abs(net_change) / travel if travel > 0 else None

    recent_range, baseline_range = _range_stats(valid)
    expansion = (
        recent_range / baseline_range
        if recent_range is not None and baseline_range and baseline_range > 0
        else None
    )

    wall_events: list[dict[str, Any]] = []
    for name, wall, side in (
        ("PUT_WALL", put_wall, "PUT"),
        ("CALL_WALL", call_wall, "CALL"),
    ):
        if wall is None:
            continue
        reaction = _wall_reaction(valid, wall, side)
        if reaction["status"] == "TOUCHED":
            wall_events.append({
                "wall": name,
                "level": wall,
                "reaction": reaction["last"]["reaction"],
                "touch_count": reaction["touch_count"],
                "time": reaction["last"]["time"],
            })
    wall_events.sort(key=lambda item: str(item.get("time") or ""))

    break_side = None
    if call_wall is not None and end > call_wall:
        break_side = "UP"
    elif put_wall is not None and end < put_wall:
        break_side = "DOWN"

    squeeze = "UNKNOWN"
    if net_gex is not None and break_side is not None:
        if net_gex < 0 and expansion is not None and expansion >= 1.35:
            squeeze = "ACTIVE_CANDIDATE"
        elif net_gex < 0:
            squeeze = "AMPLIFICATION_RISK"
        elif expansion is not None and expansion >= 1.35:
            squeeze = "BREAK_WITH_RANGE_EXPANSION"
        else:
            squeeze = "DAMPED_BREAK"

    return {
        "status": "VALID",
        "timeframe": "M5",
        "origin": {"price": origin_price, "time": origin_row.get("bar_time") or origin_row.get("datetime")},
        "start": start,
        "end": end,
        "direction": direction,
        "net_change": net_change,
        "path_range": path_range,
        "efficiency": round(efficiency, 4) if efficiency is not None else None,
        "wall_events": wall_events,
        "range_expansion": round(expansion, 4) if expansion is not None else None,
        "squeeze_state": squeeze,
        "current": current,
    }


def _structure_journey(
    bars: list[dict[str, Any]],
    put_wall: float | None,
    call_wall: float | None,
) -> dict[str, Any]:
    """Summarise where price came from and whether M5/M15 agree."""
    valid = [
        x for x in bars
        if all(_n(x.get(k)) is not None for k in ("high", "low", "close"))
    ]
    if len(valid) < 4:
        return {"status": "UNKNOWN"}
    last = valid[-1]
    prior = valid[-4]
    displacement = (_n(last["close"]) or 0.0) - (_n(prior["close"]) or 0.0)
    direction = "UP" if displacement > 0 else "DOWN" if displacement < 0 else "FLAT"
    return {
        "status": "VALID",
        "direction": direction,
        "from_price": _n(prior["close"]),
        "to_price": _n(last["close"]),
        "displacement": displacement,
        "range": {
            "high": max(_n(x["high"]) for x in valid),
            "low": min(_n(x["low"]) for x in valid),
        },
        "wall_context": {
            "put_wall": put_wall,
            "call_wall": call_wall,
            "above_call": call_wall is not None and (_n(last["close"]) or 0) > call_wall,
            "below_put": put_wall is not None and (_n(last["close"]) or 0) < put_wall,
        },
    }


def _positioning_hypotheses(
    rows: list[dict[str, Any]],
    previous_rows: list[dict[str, Any]],
    current: float | None,
) -> dict[str, Any]:
    previous = {
        _n(row.get("strike")): row
        for row in previous_rows
        if _n(row.get("strike")) is not None
    }
    changes: list[dict[str, Any]] = []

    aliases = {
        "CALL": ("oiCall", "oi_delta_call", "oiCallChange"),
        "PUT": ("oiPut", "oi_delta_put", "oiPutChange"),
    }
    for row in rows:
        strike = _n(row.get("strike"))
        if strike is None:
            continue
        prev = previous.get(strike, {})
        for side, (field, derived_field, explicit_field) in aliases.items():
            explicit = _n(row.get(explicit_field))
            derived = _n(row.get(derived_field))
            now = _n(row.get(field))
            old = _n(prev.get(field))
            delta = explicit if explicit is not None else derived
            if delta is None and now is not None and old is not None:
                delta = now - old
            if delta is None or delta == 0:
                continue
            distance = strike - current if current is not None else None
            zone = (
                "ABOVE_PRICE" if distance is not None and distance > 0
                else "BELOW_PRICE" if distance is not None and distance < 0
                else "AT_PRICE"
            )
            changes.append({
                "strike": strike,
                "side": side,
                "oi_delta": delta,
                "zone": zone,
                "distance_from_price": distance,
                "abs_delta": abs(delta),
            })

    changes.sort(key=lambda row: row["abs_delta"], reverse=True)
    hypotheses: list[dict[str, Any]] = []
    for row in changes[:16]:
        side, delta, zone = row["side"], row["oi_delta"], row["zone"]
        if delta > 0 and side == "CALL" and zone == "ABOVE_PRICE":
            read = "call_add_above"
            player = "upside interest / upside convexity hypothesis"
            dealer = "if dealer gamma is short, a rally toward this strike can require buy-to-hedge"
        elif delta > 0 and side == "PUT" and zone == "BELOW_PRICE":
            read = "put_add_below"
            player = "downside protection / downside-view hypothesis"
            dealer = "if dealer gamma is short, a fall toward this strike can require sell-to-hedge"
        elif delta > 0 and side == "CALL" and zone == "BELOW_PRICE":
            read = "call_add_below"
            player = "upside exposure already below spot; may be support/hedge inventory rather than a fresh directional bet"
            dealer = "crossing back below can change hedge sensitivity around the strike"
        elif delta > 0 and side == "PUT" and zone == "ABOVE_PRICE":
            read = "put_add_above"
            player = "downside hedge/volatility structure above spot; direction is ambiguous"
            dealer = "hedge response depends on gamma sign and acceptance through the strike"
        else:
            read = f"{side.lower()}_oi_reduction"
            player = "position reduction / roll hypothesis; aggressor side is unobservable"
            dealer = "do not infer dealer inventory from OI change alone"

        hypotheses.append({
            **row,
            "read": read,
            "player_hypothesis": player,
            "dealer_hedge_hypothesis": dealer,
        })

    def total(side: str, zone: str, positive: bool = True) -> float:
        return sum(
            x["oi_delta"] for x in changes
            if x["side"] == side and x["zone"] == zone
            and ((x["oi_delta"] > 0) if positive else (x["oi_delta"] < 0))
        )

    return {
        "status": "AVAILABLE" if changes else "UNKNOWN",
        "top_changes": changes[:16],
        "hypotheses": hypotheses,
        "aggregate": {
            "call_add_above": total("CALL", "ABOVE_PRICE") or None,
            "put_add_below": total("PUT", "BELOW_PRICE") or None,
            "call_add_below": total("CALL", "BELOW_PRICE") or None,
            "put_add_above": total("PUT", "ABOVE_PRICE") or None,
            "call_reduce": abs(total("CALL", "ABOVE_PRICE", False) + total("CALL", "BELOW_PRICE", False)) or None,
            "put_reduce": abs(total("PUT", "ABOVE_PRICE", False) + total("PUT", "BELOW_PRICE", False)) or None,
        },
        "limitations": [
            "Open interest change is not an observed buyer/seller label.",
            "Dealer inventory is not directly observable from public OI.",
            "Intraday intent is stronger when repeated snapshots, option prices, volume and IV are aligned.",
        ],
    }


def _wall_dynamics(
    psychology: dict[str, Any],
    current: float | None,
    previous: dict[str, Any] | None,
) -> dict[str, Any]:
    """Detect wall defence, breach, chase, or migration from two maps."""
    now_gamma = ((psychology.get("_raw") or {}).get("market_state") or {}).get("gamma") or {}
    old_gamma = ((((previous or {}).get("raw_series") or {}).get("market_state") or {}).get("gamma") or {})
    out = []
    for key, name, side in (
        ("call_wall", "CALL_WALL", "UP"),
        ("put_wall", "PUT_WALL", "DOWN"),
    ):
        now, old = _n(now_gamma.get(key)), _n(old_gamma.get(key))
        if now is None:
            continue
        if old is None or current is None:
            state = "CURRENT_ONLY"
        elif abs(now - old) < 0.01:
            state = "STABLE"
        elif (now > old and side == "UP") or (now < old and side == "DOWN"):
            state = "WALL_MOVED_TOWARD_PRICE"
        else:
            state = "WALL_MOVED_AWAY_FROM_PRICE"
        out.append({"wall": name, "current": now, "previous": old, "state": state})
    return {"status": "AVAILABLE" if out else "UNKNOWN", "walls": out}


def _squeeze_score(
    journey: dict[str, Any],
    positioning: dict[str, Any],
    net_gex: float | None,
    cvol_change: float | None,
    cme_oi_change: float | None,
) -> dict[str, Any]:
    """Score observed ingredients of a squeeze; never calls it a prediction."""
    score = 0
    evidence: list[str] = []
    if net_gex is not None and net_gex < 0:
        score += 2; evidence.append("negative-gamma")
    if journey.get("range_expansion") is not None and journey["range_expansion"] >= 1.35:
        score += 2; evidence.append("range-expansion")
    if journey.get("efficiency") is not None and journey["efficiency"] >= 0.55:
        score += 1; evidence.append("directional-efficiency")
    if journey.get("break_side"):
        score += 2; evidence.append("wall-break")
    agg = positioning.get("aggregate") or {}
    if (agg.get("call_add_above") or 0) > 0 or (agg.get("put_add_below") or 0) > 0:
        score += 1; evidence.append("fresh-OTM-positioning")
    if cvol_change is not None and cvol_change > 0:
        score += 1; evidence.append("cvol-up")
    if cme_oi_change is not None and cme_oi_change > 0:
        score += 1; evidence.append("cme-oi-up")
    label = (
        "HIGH_PRESSURE" if score >= 7 else
        "ELEVATED" if score >= 4 else
        "LOW"
    )
    return {"score": score, "max_score": 10, "label": label, "evidence": evidence}


def _actor_map(
    positioning: dict[str, Any],
    journey: dict[str, Any],
    squeeze: dict[str, Any],
) -> dict[str, Any]:
    """Translate evidence into competing hypotheses and the opposing response."""
    agg = positioning.get("aggregate") or {}
    call_up = (agg.get("call_add_above") or 0) > 0
    put_down = (agg.get("put_add_below") or 0) > 0
    direction = journey.get("direction")
    pressure = squeeze.get("label")
    player = "NEUTRAL"
    dealer = "NEUTRAL"
    response = "watch whether price accepts the nearest wall"

    if call_up and direction == "UP":
        player = "UPSIDE_POSITIONING_PRESSURE"
        dealer = "hedge-demand-can-rise-if-short-gamma"
        response = "sellers must absorb or price can accelerate into the next call/gamma node"
    elif put_down and direction == "DOWN":
        player = "DOWNSIDE_POSITIONING_PRESSURE"
        dealer = "hedge-demand-can-rise-if-short-gamma"
        response = "buyers must absorb or price can accelerate into the next put/gamma node"
    elif call_up:
        player = "UPSIDE_INTEREST_NOT_YET_CONFIRMED"
        response = "watch call-wall acceptance; rejection weakens the upside thesis"
    elif put_down:
        player = "DOWNSIDE_INTEREST_NOT_YET_CONFIRMED"
        response = "watch put-wall acceptance; rejection weakens the downside thesis"

    return {
        "player_hypothesis": player,
        "dealer_hypothesis": dealer,
        "pressure": pressure,
        "opposing_response": response,
    }


def _reaction_matrix(
    journey: dict[str, Any],
    positioning: dict[str, Any],
    net_gex: float | None,
    cvol_change: float | None,
) -> dict[str, Any]:
    """Compact Price × OI × Gamma × Vol regime classification."""
    direction = journey.get("direction")
    agg = positioning.get("aggregate") or {}
    oi_up = (agg.get("call_add_above") or 0) > 0 or (agg.get("put_add_below") or 0) > 0
    if net_gex is not None and net_gex < 0 and journey.get("range_expansion", 0) >= 1.35:
        regime = "UNSTABLE_EXPANSION"
    elif direction == "UP" and oi_up and (cvol_change or 0) > 0:
        regime = "UPSIDE_VOL_POSITIONING"
    elif direction == "DOWN" and oi_up and (cvol_change or 0) > 0:
        regime = "DOWNSIDE_VOL_POSITIONING"
    elif direction in {"UP", "DOWN"}:
        regime = "CONTROLLED_TREND"
    else:
        regime = "COMPRESSION_OR_RANGE"
    return {"regime": regime, "direction": direction, "positioning_active": oi_up}


def build_market_psychology(
    parsed: dict[str, Any],
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    gamma = (raw.get("market_state") or {}).get("gamma") or {}
    current = _n(parsed.get("cfd_price") or parsed.get("future_price"))
    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    net_gex = _n(gamma.get("net_gex"))

    journey = _price_journey(_bars(parsed, "m5"), current, put_wall, call_wall, net_gex)
    m15 = _structure_journey(_bars(parsed, "m15"), put_wall, call_wall)
    previous_raw = (previous or {}).get("raw_series") or {}
    positioning = _positioning_hypotheses(_rows(raw), _rows(previous_raw), current)

    cme = raw.get("cme_gold") or {}
    cme_voi = raw.get("cme_gold_volume_oi") or {}
    cvol = _n(cme.get("cvol"))
    cvol_change = _n(cme.get("cvol_change"))
    dominant_change = _n((cme.get("dominant_contract") or {}).get("change"))
    oi_change = _n(cme_voi.get("total_open_interest_change"))

    journey["break_side"] = (
        "UP" if call_wall is not None and journey.get("end") is not None and journey["end"] > call_wall
        else "DOWN" if put_wall is not None and journey.get("end") is not None and journey["end"] < put_wall
        else None
    )
    squeeze = _squeeze_score(journey, positioning, net_gex, cvol_change, oi_change)
    actor_map = _actor_map(positioning, journey, squeeze)
    matrix = _reaction_matrix(journey, positioning, net_gex, cvol_change)

    mechanisms: list[str] = []
    if journey.get("break_side"):
        mechanisms.append("wall-break")
    if squeeze["label"] in {"ELEVATED", "HIGH_PRESSURE"}:
        mechanisms.append("squeeze-pressure")
    if m15.get("status") == "VALID" and m15.get("direction") == journey.get("direction"):
        mechanisms.append("m5-m15-alignment")
    if positioning.get("aggregate", {}).get("call_add_above"):
        mechanisms.append("call-interest-above-spot")
    if positioning.get("aggregate", {}).get("put_add_below"):
        mechanisms.append("put-interest-below-spot")
    if oi_change is not None:
        mechanisms.append("cme-open-interest-context")

    # Keep raw references private to the returned object so wall-dynamics can
    # be added later without making them part of the narrative contract.
    result = {
        "version": "market-psychology-v2",
        "status": "VALID" if journey.get("status") == "VALID" or positioning.get("status") == "AVAILABLE" else "UNKNOWN",
        "price_journey": journey,
        "m15_journey": m15,
        "positioning": positioning,
        "actor_map": actor_map,
        "squeeze": squeeze,
        "reaction_matrix": matrix,
        "cme_context": {
            "regime": (
                "PRICE_UP_VOL_UP" if dominant_change is not None and dominant_change > 0 and cvol_change is not None and cvol_change > 0
                else "PRICE_DOWN_VOL_UP" if dominant_change is not None and dominant_change < 0 and cvol_change is not None and cvol_change > 0
                else "PRICE_UP_VOL_DOWN" if dominant_change is not None and dominant_change > 0 and cvol_change is not None and cvol_change < 0
                else "PRICE_DOWN_VOL_DOWN" if dominant_change is not None and dominant_change < 0 and cvol_change is not None and cvol_change < 0
                else "UNKNOWN"
            ),
            "cvol": cvol,
            "cvol_change": cvol_change,
            "dominant_contract_change": dominant_change,
            "total_oi_change": oi_change,
            "volume_oi_ratio": _n((cme_voi.get("derived") or {}).get("volume_oi_ratio")),
            "oi_change_pct": _n((cme_voi.get("derived") or {}).get("oi_change_pct")),
            "rollover_pressure": (cme_voi.get("derived") or {}).get("rollover_pressure"),
        },
        "mechanisms": mechanisms,
        "interpretation": (
            "Psychology is represented as competing positioning and hedging hypotheses. "
            "OI does not reveal buyer/seller identity, and dealer inventory is not directly observed."
        ),
    }
    return result


__all__ = ["build_market_psychology"]
