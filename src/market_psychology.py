"""Deterministic market-psychology hypotheses from observable price and options data.

This module never claims to observe dealer/customer identity. It labels hypotheses
from OI migration, gamma regime, wall interaction, and M5/M15 price behavior.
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
    return [row for row in rows if isinstance(row, dict) and _n(row.get("strike")) is not None]


def _price_journey(
    bars: list[dict[str, Any]],
    current: float | None,
    put_wall: float | None,
    call_wall: float | None,
    net_gex: float | None,
) -> dict[str, Any]:
    valid = [
        row
        for row in bars
        if all(_n(row.get(k)) is not None for k in ("open", "high", "low", "close"))
    ]
    if len(valid) < 3:
        return {"status": "UNKNOWN", "reason": "INSUFFICIENT_OHLC"}

    start = _n(valid[0]["open"])
    end = _n(valid[-1]["close"])
    if start is None or end is None:
        return {"status": "UNKNOWN", "reason": "MISSING_PRICE"}

    direction = "UP" if end > start else "DOWN" if end < start else "FLAT"
    if direction == "UP":
        origin = min(valid, key=lambda row: _n(row["low"]) or float("inf"))
        origin_price = _n(origin["low"])
    else:
        origin = max(valid, key=lambda row: _n(row["high"]) or float("-inf"))
        origin_price = _n(origin["high"])

    highs = [_n(row["high"]) for row in valid]
    lows = [_n(row["low"]) for row in valid]
    path_range = max(x for x in highs if x is not None) - min(
        x for x in lows if x is not None
    )
    net_change = end - start
    travel = sum(
        abs((_n(row["close"]) or 0.0) - (_n(row["open"]) or 0.0))
        for row in valid
    )
    efficiency = abs(net_change) / travel if travel > 0 else None

    wall_events: list[dict[str, Any]] = []
    for name, wall in (("PUT_WALL", put_wall), ("CALL_WALL", call_wall)):
        if wall is None:
            continue
        touched = any(
            (_n(row["low"]) or wall) <= wall <= (_n(row["high"]) or wall)
            for row in valid
        )
        if not touched:
            continue
        if name == "CALL_WALL":
            reaction = "ACCEPTED_ABOVE" if end > wall else "REJECTED_BELOW"
        else:
            reaction = "ACCEPTED_BELOW" if end < wall else "HELD_ABOVE"
        wall_events.append({"wall": name, "level": wall, "reaction": reaction})

    recent_ranges = [
        (_n(row["high"]) or 0.0) - (_n(row["low"]) or 0.0) for row in valid[-10:]
    ]
    baseline_ranges = [
        (_n(row["high"]) or 0.0) - (_n(row["low"]) or 0.0) for row in valid[:-10]
    ]
    recent_range = mean(recent_ranges) if recent_ranges else None
    baseline_range = mean(baseline_ranges) if baseline_ranges else None
    expansion = (
        recent_range / baseline_range
        if recent_range is not None and baseline_range and baseline_range > 0
        else None
    )

    break_side = None
    if call_wall is not None and end > call_wall:
        break_side = "UP"
    elif put_wall is not None and end < put_wall:
        break_side = "DOWN"

    squeeze = "UNKNOWN"
    if net_gex is not None and break_side is not None and expansion is not None:
        if net_gex < 0 and expansion >= 1.35:
            squeeze = "ACTIVE_CANDIDATE"
        elif net_gex < 0:
            squeeze = "AMPLIFICATION_RISK"
        else:
            squeeze = "DAMPED_BREAK"

    return {
        "status": "VALID",
        "timeframe": "M5",
        "origin": {"price": origin_price, "time": origin.get("datetime")},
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

    for row in rows:
        strike = _n(row.get("strike"))
        if strike is None:
            continue
        prev = previous.get(strike, {})
        for side, field, change_field in (
            ("CALL", "oiCall", "oiCallChange"),
            ("PUT", "oiPut", "oiPutChange"),
        ):
            explicit = _n(row.get(change_field))
            now = _n(row.get(field))
            old = _n(prev.get(field))
            delta = explicit if explicit is not None else (
                now - old if now is not None and old is not None else None
            )
            if delta is None or delta == 0:
                continue
            distance = (strike - current) if current is not None else None
            changes.append({
                "strike": strike,
                "side": side,
                "oi_delta": delta,
                "distance_from_price": distance,
                "zone": (
                    "ABOVE_PRICE" if distance is not None and distance > 0
                    else "BELOW_PRICE" if distance is not None and distance < 0
                    else "AT_PRICE"
                ),
            })

    changes.sort(key=lambda row: abs(row["oi_delta"]), reverse=True)
    hypotheses: list[dict[str, Any]] = []
    for row in changes[:12]:
        side = row["side"]
        delta = row["oi_delta"]
        zone = row["zone"]
        if delta > 0 and side == "CALL" and zone == "ABOVE_PRICE":
            read = "upside_interest_above_price"
            player = "players may be positioning for upside or trading upside convexity"
            hedge = "if dealer gamma is short, hedging demand can add fuel as price approaches the strike"
        elif delta > 0 and side == "PUT" and zone == "BELOW_PRICE":
            read = "downside_interest_below_price"
            player = "players may be paying for downside protection or expressing a downside view"
            hedge = "the strike may behave as a liquidity/support reference until price accepts below it"
        elif delta > 0 and side == "CALL" and zone == "BELOW_PRICE":
            read = "call_interest_below_price"
            player = "existing upside exposure may be concentrated below spot; this is not proof of bullish intent"
            hedge = "crossing back below the strike can change the hedge response if gamma is concentrated there"
        elif delta > 0 and side == "PUT" and zone == "ABOVE_PRICE":
            read = "put_interest_above_price"
            player = "downside protection is sitting above spot; this can indicate a volatility/hedge structure rather than a directional bet"
            hedge = "dealer hedge response depends on gamma sign and whether price accepts through the strike"
        else:
            read = f"{side.lower()}_oi_reduction"
            player = "position reduction/roll hypothesis; aggressor side is not observable from OI alone"
            hedge = "do not infer dealer inventory from the OI change alone"

        hypotheses.append({
            "strike": row["strike"],
            "side": side,
            "oi_delta": delta,
            "zone": zone,
            "read": read,
            "player_hypothesis": player,
            "dealer_hedge_hypothesis": hedge,
        })

    call_add_above = sum(
        x["oi_delta"]
        for x in changes
        if x["side"] == "CALL" and x["zone"] == "ABOVE_PRICE" and x["oi_delta"] > 0
    )
    put_add_below = sum(
        x["oi_delta"]
        for x in changes
        if x["side"] == "PUT" and x["zone"] == "BELOW_PRICE" and x["oi_delta"] > 0
    )

    return {
        "status": "AVAILABLE" if changes else "UNKNOWN",
        "top_changes": changes[:12],
        "hypotheses": hypotheses,
        "aggregate": {
            "call_add_above": call_add_above or None,
            "put_add_below": put_add_below or None,
        },
        "limitations": [
            "Open interest change is not an observed buyer/seller label.",
            "Dealer inventory is not directly observable from public OI.",
            "Intraday intent is stronger when repeated snapshots, option prices, volume and IV are aligned.",
        ],
    }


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

    journey = _price_journey(
        _bars(parsed, "m5"),
        current,
        put_wall,
        call_wall,
        net_gex,
    )
    previous_raw = (previous or {}).get("raw_series") or {}
    positioning = _positioning_hypotheses(
        _rows(raw),
        _rows(previous_raw),
        current,
    )

    cme = raw.get("cme_gold") or {}
    cme_voi = raw.get("cme_gold_volume_oi") or {}
    cvol = _n(cme.get("cvol"))
    cvol_change = _n(cme.get("cvol_change"))
    dominant_change = _n((cme.get("dominant_contract") or {}).get("change"))
    oi_change = _n(cme_voi.get("total_open_interest_change"))
    cme_regime = (
        "PRICE_UP_VOL_UP"
        if dominant_change is not None and dominant_change > 0 and cvol_change is not None and cvol_change > 0
        else "PRICE_DOWN_VOL_UP"
        if dominant_change is not None and dominant_change < 0 and cvol_change is not None and cvol_change > 0
        else "PRICE_UP_VOL_DOWN"
        if dominant_change is not None and dominant_change > 0 and cvol_change is not None and cvol_change < 0
        else "PRICE_DOWN_VOL_DOWN"
        if dominant_change is not None and dominant_change < 0 and cvol_change is not None and cvol_change < 0
        else "UNKNOWN"
    )

    mechanisms = []
    if journey.get("squeeze_state") == "ACTIVE_CANDIDATE":
        mechanisms.append("negative-gamma-break-with-range-expansion")
    if positioning.get("aggregate", {}).get("call_add_above"):
        mechanisms.append("call-interest-above-spot")
    if positioning.get("aggregate", {}).get("put_add_below"):
        mechanisms.append("put-interest-below-spot")
    if oi_change is not None:
        mechanisms.append("cme-open-interest-change-context")

    return {
        "version": "market-psychology-v1",
        "status": "VALID" if journey.get("status") == "VALID" or positioning.get("status") == "AVAILABLE" else "UNKNOWN",
        "price_journey": journey,
        "positioning": positioning,
        "cme_context": {
            "regime": cme_regime,
            "cvol": cvol,
            "cvol_change": cvol_change,
            "dominant_contract_change": dominant_change,
            "total_oi_change": oi_change,
        },
        "mechanisms": mechanisms,
        "interpretation": (
            "Psychology is represented as competing positioning/hedging hypotheses. "
            "It does not identify hidden players or guarantee that a wall will hold."
        ),
    }


__all__ = ["build_market_psychology"]
