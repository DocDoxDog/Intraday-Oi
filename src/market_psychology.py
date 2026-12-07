"""Deterministic market-psychology and price-journey engine.

The engine does not claim to know hidden dealer/customer intent. It converts
observable OI changes, GEX regime, wall interaction, and M5/M15 OHLC structure
into competing hypotheses with explicit invalidation/counter-game rules.

Evidence hierarchy:
  observed data -> event -> mechanism -> hypothesis -> invalidation.
"""

from __future__ import annotations

from statistics import median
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


def _wall_levels(parsed: dict[str, Any]) -> dict[str, float | None]:
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    gex = raw.get("gex") or {}
    return {
        "call_wall": _n(gamma.get("call_wall") if gamma.get("call_wall") is not None else gex.get("call_wall")),
        "put_wall": _n(gamma.get("put_wall") if gamma.get("put_wall") is not None else gex.get("put_wall")),
        "gamma_flip": _n(
            gamma.get("gamma_flip")
            if gamma.get("gamma_flip") is not None
            else gamma.get("gamma_wall")
            if gamma.get("gamma_wall") is not None
            else gex.get("gamma_flip")
        ),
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
    basis = _n(parsed.get("basis_diff"))
    return raw - basis if basis is not None else raw


def _recent_wall_interactions(
    bars: list[dict[str, Any]],
    walls: dict[str, float | None],
    limit: int = 30,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for row in bars[-limit:]:
        ts = row.get("bar_time") or row.get("datetime")
        high, low, close = _n(row.get("high")), _n(row.get("low")), _n(row.get("close"))
        if None in (high, low, close):
            continue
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
            events.append({
                "event": "WALL_INTERACTION",
                "wall": name.upper(),
                "level": level,
                "reaction": reaction,
                "time": ts,
                "close": close,
                "high": high,
                "low": low,
            })
    return events


def _structure_events(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    technical = parsed.get("technical_context") or {}
    out: list[dict[str, Any]] = []
    for tf in ("m5", "m15", "h1"):
        context = technical.get(tf) or {}
        for key, label in (("sweep", "LIQUIDITY_SWEEP"), ("bos", "BOS"), ("choch", "CHoCH")):
            value = str(context.get(key) or "none")
            if value.lower() != "none":
                out.append({"event": label, "timeframe": tf.upper(), "value": value})
        fvg = context.get("fvg") or {}
        if fvg:
            out.append({"event": "FVG", "timeframe": tf.upper(), "value": fvg})
    return out


def _price_journey(parsed: dict[str, Any]) -> dict[str, Any]:
    m5 = _bars(parsed, "m5")
    m15 = _bars(parsed, "m15")
    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))

    if not current:
        return {"status": "UNKNOWN"}

    journey: dict[str, Any] = {"status": "VALID", "current_price": current, "timeframes": {}}
    for tf, bars in (("m5", m5), ("m15", m15)):
        if len(bars) < 3:
            continue
        closes = _close_series(bars)
        ranges = _range_series(bars)
        if not closes:
            continue
        window = closes[-24:] if len(closes) >= 24 else closes
        origin = window[0]
        prior = window[-2] if len(window) >= 2 else window[0]
        move = current - origin
        direction = "UP" if move > 0 else "DOWN" if move < 0 else "FLAT"
        range_now = ranges[-1] if ranges else None
        baseline = median(ranges[-20:-1]) if len(ranges) >= 6 else None
        journey["timeframes"][tf] = {
            "origin_close": origin,
            "prior_close": prior,
            "current_close": closes[-1],
            "move_from_origin": move,
            "direction": direction,
            "range_now": range_now,
            "range_baseline": baseline,
            "range_expansion": (
                round(range_now / baseline, 3)
                if range_now is not None and baseline not in (None, 0)
                else None
            ),
            "recent_high": max(
                [_n(x.get("high")) for x in bars[-24:] if _n(x.get("high")) is not None],
                default=None,
            ),
            "recent_low": min(
                [_n(x.get("low")) for x in bars[-24:] if _n(x.get("low")) is not None],
                default=None,
            ),
        }
    return journey


def _squeeze_proxy(parsed: dict[str, Any], walls: dict[str, float | None], journey: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    net_gex = _n(gamma.get("net_gex"))
    technical = parsed.get("technical_context") or {}
    m5 = technical.get("m5") or {}
    m15 = technical.get("m15") or {}
    price = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    score = 0
    reasons: list[str] = []

    if net_gex is not None and net_gex < 0:
        score += 1
        reasons.append("NEGATIVE_GEX")
    m5_expand = ((journey.get("timeframes") or {}).get("m5") or {}).get("range_expansion")
    m15_expand = ((journey.get("timeframes") or {}).get("m15") or {}).get("range_expansion")
    if (m5_expand or 0) >= 1.5 or (m15_expand or 0) >= 1.5:
        score += 1
        reasons.append("RANGE_EXPANSION")
    if "bullish_bos" in str(m5.get("bos") or "") or "bearish_bos" in str(m5.get("bos") or ""):
        score += 1
        reasons.append("M5_BOS")
    if "bullish_bos" in str(m15.get("bos") or "") or "bearish_bos" in str(m15.get("bos") or ""):
        score += 1
        reasons.append("M15_BOS")

    strict_break = False
    if price is not None:
        call_wall, put_wall = walls.get("call_wall"), walls.get("put_wall")
        strict_break = (
            call_wall is not None and price > call_wall
        ) or (
            put_wall is not None and price < put_wall
        )
    if strict_break:
        score += 1
        reasons.append("STRICT_WALL_BREAK")

    status = "CONFIRMED_PROXY" if score >= 4 else "DEVELOPING" if score >= 2 else "NOT_CONFIRMED"
    return {
        "status": status,
        "score": score,
        "max_score": 5,
        "already_broke_wall": strict_break,
        "reasons": reasons,
        "limitations": [
            "This is a market-structure squeeze proxy, not a direct squeeze tape measurement.",
            "Aggressor/order-book data is not available in the options chain.",
        ],
    }


def _positioning_events(parsed: dict[str, Any], walls: dict[str, float | None]) -> list[dict[str, Any]]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    price = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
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
    price = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    recent = wall_events[-1] if wall_events else {}
    call_events = [x for x in positioning if x["side"] == "CALL"]
    put_events = [x for x in positioning if x["side"] == "PUT"]

    def side_hypothesis(side_events: list[dict[str, Any]], side: str) -> dict[str, Any]:
        build = [x for x in side_events if x["delta_oi"] > 0]
        unwind = [x for x in side_events if x["delta_oi"] < 0]
        nearest = min(
            side_events,
            key=lambda x: x["distance_from_price"] if x["distance_from_price"] is not None else 1e18,
            default=None,
        )
        wall_name = "CALL WALL" if side == "CALL" else "PUT WALL"
        wall = next(
            (x for x in side_events if x.get("near_wall")),
            None,
        )
        response = recent.get("reaction") or ""
        if side == "CALL":
            if response == "ACCEPT_UP":
                read = "Call-side positioning is being validated by price acceptance above the call-side node."
                counter = "Do not chase the first break; wait for acceptance/retest, then treat the old wall as potential support."
            elif response == "REJECT_UP":
                read = "Call-side positioning remains consistent with overhead supply/hedging pressure at the call-side node."
                counter = "A close below the node after rejection favors rotation back into the range; a clean reclaim invalidates this read."
            else:
                read = "Call-side OI activity marks an upside decision area, but OI alone cannot say whether contracts were bought or written."
                counter = "Use price acceptance/rejection at the wall to resolve the competing call-long vs call-short hypotheses."
        else:
            if response == "ACCEPT_DOWN":
                read = "Put-side positioning is being validated by price acceptance below the put-side node."
                counter = "Do not chase the first breakdown; wait for acceptance/retest, then treat the old wall as potential resistance."
            elif response == "REJECT_DOWN":
                read = "Put-side positioning remains consistent with downside support/hedging pressure at the put-side node."
                counter = "A close back above the node after rejection favors rotation; a clean breakdown invalidates the support read."
            else:
                read = "Put-side OI activity marks a downside decision area, but OI alone cannot identify buyers vs writers."
                counter = "Use price acceptance/rejection at the wall to resolve the competing put-long vs put-short hypotheses."
        return {
            "side": side,
            "largest_build": max(build, key=lambda x: abs(x["delta_oi"]), default=None),
            "largest_unwind": max(unwind, key=lambda x: abs(x["delta_oi"]), default=None),
            "nearest_activity": nearest,
            "read": read,
            "counter_game": counter,
            "limitations": ["OI change alone does not identify aggressor side or dealer/customer identity."],
            "wall_reference": wall or {"wall": wall_name},
        }

    return {
        "call": side_hypothesis(call_events, "CALL"),
        "put": side_hypothesis(put_events, "PUT"),
        "trapped_side": (
            "CALL_SIDE"
            if recent.get("reaction") == "REJECT_UP" and call_events
            else "PUT_SIDE"
            if recent.get("reaction") == "REJECT_DOWN" and put_events
            else "UNKNOWN"
        ),
        "counter_game": (
            "Wait for acceptance/rejection at the nearest wall; do not infer hidden participant intent from OI alone."
        ),
    }


def _dealer_hypothesis(parsed: dict[str, Any], walls: dict[str, float | None], journey: dict[str, Any], squeeze: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    gamma = ((raw.get("market_state") or {}).get("gamma") or {})
    net_gex = _n(gamma.get("net_gex"))
    price = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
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
    else:
        regime = "NEGATIVE_GAMMA"
        mechanism = "Negative gamma is consistent with hedging that amplifies directional moves as price accelerates away from the local zone."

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
    walls = _wall_levels(parsed)
    journey = _price_journey(parsed)
    structure = _structure_events(parsed)
    wall_events = _recent_wall_interactions(_bars(parsed, "m15") + _bars(parsed, "m5"), walls)
    positioning = _positioning_events(parsed, walls)
    squeeze = _squeeze_proxy(parsed, walls, journey)
    dealer = _dealer_hypothesis(parsed, walls, journey, squeeze)
    players = _player_hypotheses(parsed, positioning, wall_events, squeeze)

    last_wall = wall_events[-1] if wall_events else {}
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
        "positioning_events": positioning,
        "dealer": dealer,
        "players": players,
        "squeeze": squeeze,
        "evidence_contract": {
            "observable": [
                "OHLC M5/M15 path",
                "wall levels / gamma regime",
                "per-strike OI change",
                "acceptance/rejection/sweep structure",
            ],
            "not_observable": [
                "actual dealer inventory",
                "customer identity",
                "option aggressor side when quote/trade initiation is absent",
            ],
        },
    }
