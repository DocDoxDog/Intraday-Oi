"""Deterministic quantitative financial-engineering metrics.

The module consumes already-collected market evidence and computes model
features without claiming hidden dealer intent. Vanna/Charm are exposure
proxies built from published OI/IV inputs; classifications are model regimes,
not aggressor-direction facts.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Iterable


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _normal_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _bs_d1(spot: float, strike: float, vol: float, dte_years: float, rate: float = 0.0) -> float | None:
    if min(spot, strike, vol, dte_years) <= 0:
        return None
    return (
        math.log(spot / strike) + (rate + 0.5 * vol * vol) * dte_years
    ) / (vol * math.sqrt(dte_years))


def _delta(option_type: str, d1: float) -> float:
    return _normal_cdf(d1) if option_type == "CALL" else _normal_cdf(d1) - 1.0


def _vanna(option_type: str, d1: float, d2: float, vol: float) -> float:
    # dDelta/dSigma. For Black-Scholes call/put the derivative is the same
    # because the +/-1 constant in put delta drops out.
    del option_type
    return -_normal_pdf(d1) * d2 / vol


def _charm(option_type: str, d1: float, d2: float, vol: float, t: float, rate: float = 0.0) -> float:
    del option_type
    sqrt_t = math.sqrt(t)
    return -_normal_pdf(d1) * (2.0 * rate * t - d2 * vol * sqrt_t) / (2.0 * t * vol * sqrt_t)


def _iter_option_rows(parsed: dict[str, Any]) -> Iterable[dict[str, Any]]:
    raw = parsed.get("raw_series") or {}
    containers: list[Any] = [
        raw.get("strike_rows"),
        raw.get("options_chain"),
        raw.get("multi_expiry"),
        raw.get("option_chain"),
    ]
    for container in containers:
        if isinstance(container, list):
            for row in container:
                if isinstance(row, dict):
                    yield row
        elif isinstance(container, dict):
            rows = container.get("strike_rows") or container.get("rows") or container.get("data")
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        yield row

    expiries = parsed.get("expiration_snapshots") or raw.get("expiration_snapshots") or []
    if isinstance(expiries, list):
        for expiry in expiries:
            if not isinstance(expiry, dict):
                continue
            dte = _num(expiry.get("dte"))
            for row in expiry.get("raw_series", {}).get("strike_rows", []) or expiry.get("strike_rows", []) or []:
                if isinstance(row, dict):
                    copy = dict(row)
                    if dte is not None:
                        copy.setdefault("dte", dte)
                    copy.setdefault("expiration_code", expiry.get("expiration_code") or expiry.get("code"))
                    yield copy


def _row_iv(row: dict[str, Any], option_type: str) -> float | None:
    keys = (
        ("call_iv", "iv_call", "callIV", "call_implied_volatility")
        if option_type == "CALL"
        else ("put_iv", "iv_put", "putIV", "put_implied_volatility")
    )
    for key in keys:
        value = _num(row.get(key))
        if value is not None:
            return value / 100.0 if value > 1.5 else value
    shared = _num(row.get("iv") or row.get("implied_volatility"))
    if shared is not None:
        return shared / 100.0 if shared > 1.5 else shared
    return None


def _row_oi(row: dict[str, Any], option_type: str) -> float:
    keys = (
        ("oiCall", "call_oi", "call", "open_interest_call")
        if option_type == "CALL"
        else ("oiPut", "put_oi", "put", "open_interest_put")
    )
    for key in keys:
        value = _num(row.get(key))
        if value is not None:
            return max(0.0, value)
    return 0.0


def _row_delta(row: dict[str, Any], option_type: str) -> float | None:
    keys = (
        ("call_delta", "delta_call", "callDelta")
        if option_type == "CALL"
        else ("put_delta", "delta_put", "putDelta")
    )
    for key in keys:
        value = _num(row.get(key))
        if value is not None:
            return value
    return None


def _row_dte(row: dict[str, Any], default: float | None) -> float | None:
    for key in ("dte", "days_to_expiry"):
        value = _num(row.get(key))
        if value is not None:
            return value
    return default


def _expiry_iv(parsed: dict[str, Any]) -> tuple[float | None, float | None]:
    expiries = parsed.get("expiration_snapshots") or (parsed.get("raw_series") or {}).get("expiration_snapshots") or []
    vals: list[tuple[float, float]] = []
    if isinstance(expiries, list):
        for item in expiries:
            if not isinstance(item, dict):
                continue
            dte = _num(item.get("dte"))
            iv = _num(item.get("iv") or item.get("vol") or item.get("implied_volatility"))
            if dte is None or iv is None:
                continue
            vals.append((dte, iv / 100.0 if iv > 1.5 else iv))
    if len(vals) < 2:
        raw = parsed.get("raw_series") or {}
        surface = raw.get("iv_term_structure") or {}
        front = _num(surface.get("front_iv"))
        back = _num(surface.get("back_iv"))
        return (
            front / 100.0 if front and front > 1.5 else front,
            back / 100.0 if back and back > 1.5 else back,
        )
    vals.sort(key=lambda x: x[0])
    return vals[0][1], vals[-1][1]


def _basis_z(parsed: dict[str, Any], basis_history: Iterable[float] | None = None) -> float | None:
    current = _num(parsed.get("basis_diff"))
    if current is None:
        return None
    values = [_num(x) for x in (basis_history or [])]
    values = [x for x in values if x is not None]
    if len(values) < 10:
        raw = parsed.get("raw_series") or {}
        direct = raw.get("basis_history")
        if isinstance(direct, list):
            values.extend(x for x in (_num(v) for v in direct) if x is not None)
        for source in (raw.get("historical_memory"), raw.get("time_series")):
            if isinstance(source, dict):
                seq = source.get("basis") or source.get("basis_diff") or source.get("values")
                if isinstance(seq, list):
                    values.extend(x for x in (_num(v) for v in seq) if x is not None)
    if len(values) < 10:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((x - mean) ** 2 for x in values) / len(values)
    stdev = math.sqrt(variance)
    if stdev <= 1e-9:
        return 0.0
    return (current - mean) / stdev


def build_fe_metrics(
    parsed: dict[str, Any],
    *,
    basis_history: Iterable[float] | None = None,
) -> dict[str, Any]:
    spot = _num(parsed.get("cfd_price") or parsed.get("spot_price"))
    if spot is None or spot <= 0:
        return {"version": "quant-fe-v1", "status": "INSUFFICIENT_DATA"}

    front_iv, back_iv = _expiry_iv(parsed)
    iv_now = _num(parsed.get("vol"))
    if iv_now is not None:
        iv_now = iv_now / 100.0 if iv_now > 1.5 else iv_now

    net_vanna = 0.0
    net_charm = 0.0
    near_vanna = 0.0
    near_charm = 0.0
    option_rows = 0

    for row in _iter_option_rows(parsed):
        strike = _num(row.get("strike") or row.get("strike_price"))
        if strike is None or strike <= 0:
            continue
        dte = _row_dte(row, _num(parsed.get("dte")))
        if dte is None or dte <= 0:
            continue
        t = dte / 365.0
        for option_type in ("CALL", "PUT"):
            oi = _row_oi(row, option_type)
            if oi <= 0:
                continue
            vol = _row_iv(row, option_type) or iv_now
            if vol is None or vol <= 0:
                continue
            d1 = _bs_d1(spot, strike, vol, t)
            if d1 is None:
                continue
            d2 = d1 - vol * math.sqrt(t)
            vanna = _vanna(option_type, d1, d2, vol)
            charm = _charm(option_type, d1, d2, vol, t)
            # Exposure proxy: published OI × Greek × 100 contract multiplier.
            v_exposure = vanna * oi * 100.0
            c_exposure = charm * oi * 100.0
            net_vanna += v_exposure
            net_charm += c_exposure
            if abs(strike - spot) <= max(25.0, spot * 0.0075):
                near_vanna += v_exposure
                near_charm += c_exposure
            option_rows += 1

    term_spread = (front_iv - back_iv) if front_iv is not None and back_iv is not None else None
    term_regime = (
        "BACKWARDATION" if term_spread is not None and term_spread > 0.0025
        else "CONTANGO" if term_spread is not None and term_spread < -0.0025
        else "FLAT"
    )

    # 25-delta risk reversal, using published deltas when available; otherwise
    # infer a rough delta ordering from strikes closest to the 25-delta wings.
    calls: list[tuple[float, float]] = []
    puts: list[tuple[float, float]] = []
    for row in _iter_option_rows(parsed):
        for option_type in ("CALL", "PUT"):
            iv = _row_iv(row, option_type)
            delta = _row_delta(row, option_type)
            strike = _num(row.get("strike") or row.get("strike_price"))
            if iv is None or strike is None:
                continue
            if delta is None:
                continue
            target = abs(abs(delta) - 0.25)
            item = (target, iv)
            (calls if option_type == "CALL" else puts).append(item)
    call25 = min(calls, key=lambda x: x[0])[1] if calls else None
    put25 = min(puts, key=lambda x: x[0])[1] if puts else None
    skew = (call25 - put25) if call25 is not None and put25 is not None else None
    skew_regime = (
        "CALL_SKEW_DEMAND" if skew is not None and skew > 0.005
        else "PUT_SKEW_DEMAND" if skew is not None and skew < -0.005
        else "BALANCED"
    )

    # IV change can be supplied by the parser/snapshot history. Avoid claiming
    # directional dealer flow from OI alone.
    raw = parsed.get("raw_series") or {}
    iv_change = _num(raw.get("iv_change"))
    if iv_change is None:
        iv_change = _num(raw.get("volatility", {}).get("iv_change")) if isinstance(raw.get("volatility"), dict) else None

    if dte := _num(parsed.get("dte")):
        if dte < 0.8 and abs(net_charm) > 0:
            charm_regime = "CHARM_PINNING"
        else:
            charm_regime = "NEUTRAL"
    else:
        charm_regime = "NEUTRAL"

    if iv_change is not None and iv_change < 0 and near_vanna > 0:
        vanna_regime = "VANNA_TAILWIND"
    elif iv_change is not None and iv_change > 0 and near_vanna < 0:
        vanna_regime = "VANNA_HEADWIND"
    else:
        vanna_regime = "NEUTRAL"

    basis_z = _basis_z(parsed, basis_history)
    basis_regime = (
        "FUTURES_LEADS_HIGH" if basis_z is not None and basis_z >= 2.0
        else "FUTURES_LEADS_LOW" if basis_z is not None and basis_z <= -2.0
        else "NORMAL"
    )

    return {
        "version": "quant-fe-v1",
        "status": "OK" if option_rows or term_spread is not None or basis_z is not None else "PARTIAL",
        "greeks": {
            "net_vanna_exposure": round(net_vanna, 4),
            "near_spot_vanna_exposure": round(near_vanna, 4),
            "net_charm_exposure": round(net_charm, 4),
            "near_spot_charm_exposure": round(near_charm, 4),
            "option_rows_used": option_rows,
        },
        "volatility_surface": {
            "front_iv": front_iv,
            "back_iv": back_iv,
            "iv_term_spread": round(term_spread, 6) if term_spread is not None else None,
            "term_regime": term_regime,
            "iv_25d_call": call25,
            "iv_25d_put": put25,
            "risk_reversal_25d": round(skew, 6) if skew is not None else None,
            "skew_regime": skew_regime,
        },
        "basis": {
            "current": _num(parsed.get("basis_diff")),
            "basis_zscore": round(basis_z, 4) if basis_z is not None else None,
            "regime": basis_regime,
        },
        "regimes": {
            "vanna": vanna_regime,
            "charm": charm_regime,
        },
        "notes": [
            "Vanna/Charm are OI-weighted model exposures; they do not identify whether published OI was bought or sold.",
            "A Vanna/Charm regime is contextual evidence and should never override observed price acceptance/rejection.",
        ],
    }


def _clip(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))


def _directional_basis_score(basis_z: float | None, side: str) -> float:
    """20-point directional basis score; zero Z is neutral, not bullish/bearish."""
    if basis_z is None:
        return 10.0
    z = _clip(abs(float(basis_z)) / 3.0)
    if abs(float(basis_z)) < 0.25:
        return 10.0
    aligned = (basis_z > 0 and side == "LONG") or (basis_z < 0 and side == "SHORT")
    return 20.0 * z if aligned else 20.0 * (1.0 - z) * 0.35


def _mtf_scores(parsed: dict[str, Any]) -> tuple[float, float]:
    technical = parsed.get("technical_context") or {}
    timeframes = technical.get("timeframes") or {}
    weights = {"h4": 10.0, "h1": 8.0, "m15": 7.0}
    long_score = short_score = 0.0
    for tf, weight in weights.items():
        trend = str((timeframes.get(tf) or {}).get("trend") or "").upper()
        if trend == "BULLISH":
            long_score += weight
        elif trend == "BEARISH":
            short_score += weight
    return long_score, short_score


def _range_wall_scores(
    parsed: dict[str, Any],
    state: dict[str, Any],
    side: str,
) -> float:
    """25-point proximity score: edge-of-range receives more execution conviction."""
    cfd = _num(parsed.get("cfd_price") or parsed.get("spot_price"))
    levels = state.get("levels") or {}
    range_data = state.get("range") or state.get("price_range") or {}
    low = _num(
        state.get("range_low")
        if state.get("range_low") is not None
        else range_data.get("low")
        if isinstance(range_data, dict)
        else None
    )
    high = _num(
        state.get("range_high")
        if state.get("range_high") is not None
        else range_data.get("high")
        if isinstance(range_data, dict)
        else None
    )
    if low is None:
        low = _num(levels.get("support_current"))
    if high is None:
        high = _num(levels.get("resistance_current"))

    if cfd is not None and low is not None and high is not None and high > low:
        if cfd <= low:
            return 25.0 if side == "LONG" else 8.0
        if cfd >= high:
            return 25.0 if side == "SHORT" else 8.0
        position = _clip((cfd - low) / (high - low))
        return 25.0 * (1.0 - position) if side == "LONG" else 25.0 * position

    gamma = state.get("gamma") or {}
    put_wall = _num(gamma.get("put_wall"))
    call_wall = _num(gamma.get("call_wall"))
    if cfd is not None:
        if side == "LONG" and put_wall is not None:
            distance = abs(cfd - put_wall)
            return 25.0 * _clip(1.0 - distance / max(abs(cfd) * 0.01, 25.0))
        if side == "SHORT" and call_wall is not None:
            distance = abs(call_wall - cfd)
            return 25.0 * _clip(1.0 - distance / max(abs(cfd) * 0.01, 25.0))
    return 12.5


def _greeks_flow_score(
    parsed: dict[str, Any],
    state: dict[str, Any],
    fe: dict[str, Any],
    side: str,
) -> float:
    """30-point coherence score. Greeks are model exposure context, not aggressor attribution."""
    greeks = fe.get("greeks") or {}
    regimes = fe.get("regimes") or {}
    gamma = state.get("gamma") or {}
    net_gex = _num(gamma.get("net_gex"))
    vanna = _num(greeks.get("near_spot_vanna_exposure"))
    charm = _num(greeks.get("near_spot_charm_exposure"))
    vanna_regime = str(regimes.get("vanna") or "").upper()
    charm_regime = str(regimes.get("charm") or "").upper()

    score = 0.0
    # Gamma: positive gamma is a better fit for edge/pinning setups; negative
    # gamma increases conviction only when the chosen side is already escaping.
    raw = fe.get("basis") or {}
    z = _num(raw.get("basis_zscore"))
    current = _num(parsed.get("cfd_price") or parsed.get("spot_price"))
    range_data = state.get("range") or {}
    rlow = _num(range_data.get("low")) if isinstance(range_data, dict) else None
    rhigh = _num(range_data.get("high")) if isinstance(range_data, dict) else None
    outside_up = current is not None and rhigh is not None and current >= rhigh
    outside_down = current is not None and rlow is not None and current <= rlow
    if net_gex is not None:
        if net_gex > 0:
            score += 8.0 if not (side == "LONG" and outside_down) and not (side == "SHORT" and outside_up) else 4.0
        else:
            breakout_aligned = (side == "LONG" and outside_up) or (side == "SHORT" and outside_down)
            score += 10.0 if breakout_aligned else 4.0
    else:
        score += 5.0

    # Vanna: use near-spot exposure sign as the directional component.
    if vanna is not None and abs(vanna) > 1e-9:
        aligned = (vanna > 0 and side == "LONG") or (vanna < 0 and side == "SHORT")
        score += 10.0 if aligned else 2.0
    elif vanna_regime == "VANNA_TAILWIND":
        score += 7.0
    else:
        score += 5.0

    # Charm is primarily a pinning/decay context. It gets full credit only when
    # the chosen route is moving toward the active range midpoint; otherwise neutral.
    if charm_regime == "CHARM_PINNING":
        if current is not None and rlow is not None and rhigh is not None and rhigh > rlow:
            mid = (rlow + rhigh) / 2.0
            toward_mid = (side == "LONG" and current < mid) or (side == "SHORT" and current > mid)
            score += 10.0 if toward_mid else 5.0
        else:
            score += 6.0
    elif charm is not None:
        score += 5.0
    else:
        score += 4.0
    return min(score, 30.0)


def build_conviction(
    parsed: dict[str, Any],
    *,
    fe_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the deterministic 0–100 prop-desk conviction grade.

    Score is conviction in the selected route, not a probability of profit.
    Weights are fixed: MTF 25 / Greeks flow 30 / Basis Z 20 / Wall-range 25.
    """
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    fe = fe_metrics or raw.get("fe_metrics") or {}
    execution = ((raw.get("canonical_execution_plan") or {}) if isinstance(raw, dict) else {})
    route_bias = str(
        execution.get("route_bias")
        or execution.get("bias")
        or (state.get("decision") or {}).get("structural_bias")
        or ""
    ).upper()

    mtf_long, mtf_short = _mtf_scores(parsed)
    basis = fe.get("basis") or {}
    basis_z = _num(basis.get("basis_zscore"))

    scores: dict[str, float] = {}
    for side, mtf_score in (("LONG", mtf_long), ("SHORT", mtf_short)):
        total = (
            mtf_score
            + _greeks_flow_score(parsed, state, fe, side)
            + _directional_basis_score(basis_z, side)
            + _range_wall_scores(parsed, state, side)
        )
        scores[side] = round(min(max(total, 0.0), 100.0), 1)

    # Route bias breaks near-ties so the score does not flip every heartbeat.
    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    direction, score = ordered[0] if ordered else ("NONE", 0.0)
    if len(ordered) == 2 and abs(ordered[0][1] - ordered[1][1]) < 5.0:
        if "BULL" in route_bias:
            direction, score = "LONG", scores["LONG"]
        elif "BEAR" in route_bias:
            direction, score = "SHORT", scores["SHORT"]
        else:
            direction = "NONE"
            score = max(scores.values()) if scores else 0.0

    grade = "A+" if score >= 80.0 else "A" if score >= 65.0 else "B" if score >= 50.0 else "NO-TRADE"
    if grade == "NO-TRADE":
        decision = "NO_TRADE_MIDDLE_RANGE"
        execution_mode = "NO_TRADE"
        direction_label = "NONE"
    elif grade == "B":
        decision = "EDGE_ONLY_LIMIT"
        execution_mode = "LIMIT_ONLY"
        direction_label = direction
    else:
        decision = "HIGH_CONVICTION"
        execution_mode = "DIRECT_OR_LIMIT"
        direction_label = direction

    return {
        "version": "conviction-v1",
        "status": "OK",
        "score": round(float(score), 1),
        "grade": grade,
        "direction": direction_label,
        "decision": decision,
        "execution_mode": execution_mode,
        "scores": {
            "mtf": round(mtf_long if direction == "LONG" else mtf_short, 1) if direction != "NONE" else round(max(mtf_long, mtf_short), 1),
            "greeks_flow": round(_greeks_flow_score(parsed, state, fe, direction if direction != "NONE" else "LONG"), 1),
            "basis_z": round(_directional_basis_score(basis_z, direction if direction != "NONE" else "LONG"), 1),
            "wall_range": round(_range_wall_scores(parsed, state, direction if direction != "NONE" else "LONG"), 1),
        },
        "basis_zscore": basis_z,
        "route_bias": route_bias or "BALANCED",
        "notes": [
            "Conviction is evidence coherence, not a probability-of-profit estimate.",
            "Vanna/Charm are OI-weighted model exposures and do not identify aggressor direction.",
        ],
    }
