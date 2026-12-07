"""Evidence-first squeeze / continuation playbook for XAUUSD.

A squeeze is not an automatic market-order signal. The engine separates:
1) squeeze evidence,
2) trigger / acceptance,
3) whether chasing is still reasonable,
4) preferred retest zones (FVG -> Order Block -> Fibonacci),
5) invalidation.

No hidden participant identity is inferred.
"""
from __future__ import annotations

from typing import Any


def _n(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _trend(context: dict[str, Any], tf: str) -> str:
    return str((context.get(tf) or {}).get("trend") or "").lower()


def _bos(context: dict[str, Any], tf: str) -> str:
    return str((context.get(tf) or {}).get("bos") or "").lower()


def _score_direction(current: float, call_wall: float | None, put_wall: float | None) -> str:
    if call_wall is not None and current > call_wall:
        return "UP"
    if put_wall is not None and current < put_wall:
        return "DOWN"
    return "UNKNOWN"


def _zone_text(zone: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(zone, dict):
        return None
    low, high = _n(zone.get("low")), _n(zone.get("high"))
    if low is None or high is None:
        return None
    return {
        "low": min(low, high),
        "high": max(low, high),
        "mid": round((low + high) / 2.0, 5),
        "source": str(zone.get("source") or "UNKNOWN"),
        "side": str(zone.get("side") or "UNKNOWN").upper(),
    }


def _candidate_retest_zones(
    current: float,
    direction: str,
    technical: dict[str, Any],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name, zone, priority in (
        ("FVG", technical.get("fvg"), 1),
        ("ORDER_BLOCK", technical.get("order_block"), 2),
    ):
        item = _zone_text(zone)
        if item is None:
            continue
        if direction == "UP" and item["side"] == "BEARISH":
            continue
        if direction == "DOWN" and item["side"] == "BULLISH":
            continue
        if direction == "UP" and item["high"] > current:
            # An upside continuation prefers pullback zones at or below price.
            continue
        if direction == "DOWN" and item["low"] < current:
            continue
        item["type"] = name
        item["priority"] = priority
        out.append(item)

    fib = technical.get("fibonacci") or {}
    if direction == "UP":
        low = _n(fib.get("retracement_62_bullish"))
        high = _n(fib.get("retracement_79_bullish"))
    else:
        low = _n(fib.get("retracement_79_bearish"))
        high = _n(fib.get("retracement_62_bearish"))
    if low is not None and high is not None:
        item = _zone_text({"low": low, "high": high, "source": "FIB_62_79", "side": direction})
        if item:
            item["type"] = "FIB_62_79"
            item["priority"] = 3
            out.append(item)

    return sorted(out, key=lambda x: x["priority"])


class SqueezeEngine:
    """Configurable squeeze decision engine with a backward-compatible function API."""

    def __init__(
        self,
        *,
        gamma_zone_distance: float = 10.0,
        chase_floor: float = 3.0,
        chase_atr_fraction: float = 0.50,
    ) -> None:
        self.gamma_zone_distance = max(0.0, float(gamma_zone_distance))
        self.chase_floor = max(0.0, float(chase_floor))
        self.chase_atr_fraction = max(0.0, float(chase_atr_fraction))

    def build(
        self,
        parsed: dict[str, Any],
        *,
        psychology: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return build_squeeze_playbook(
            parsed,
            psychology=psychology,
            _engine=self,
        )


def build_squeeze_playbook(
    parsed: dict[str, Any],
    *,
    psychology: dict[str, Any] | None = None,
    _engine: SqueezeEngine | None = None,
) -> dict[str, Any]:
    engine = _engine or SqueezeEngine()
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or {}
    volatility = state.get("volatility") or {}
    technical = parsed.get("technical_context") or {}
    m5 = technical.get("m5") or {}
    m15 = technical.get("m15") or {}
    current = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))
    net_gex = _n(gamma.get("net_gex"))
    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    iv_change = _n(volatility.get("iv_change_1h"))

    if current is None:
        return {
            "version": "squeeze-playbook-v1",
            "status": "DATA_INSUFFICIENT",
            "action": "WAIT",
            "reason_codes": ["NO_CURRENT_PRICE"],
        }

    direction = _score_direction(current, call_wall, put_wall)
    positive_zone = _n(gamma.get("positive_zone"))
    negative_zone = _n(gamma.get("negative_zone"))
    in_negative_zone = (
        negative_zone is not None and abs(current - negative_zone) <= engine.gamma_zone_distance
    )
    in_positive_zone = (
        positive_zone is not None and abs(current - positive_zone) <= engine.gamma_zone_distance
    )
    negative_gamma = (net_gex is not None and net_gex < 0) or in_negative_zone
    gamma_regime = "NEGATIVE" if negative_gamma else "POSITIVE" if (net_gex is not None and net_gex > 0) or in_positive_zone else "UNKNOWN"

    m5_range = _n(((psychology or {}).get("price_journey") or {}).get("timeframes", {}).get("m5", {}).get("range_expansion"))
    m15_range = _n(((psychology or {}).get("price_journey") or {}).get("timeframes", {}).get("m15", {}).get("range_expansion"))
    range_expansion = max(m5_range or 0.0, m15_range or 0.0)
    bos = _bos(technical, "m5")
    bos_aligned = (
        direction == "UP" and bos == "bullish_bos"
    ) or (
        direction == "DOWN" and bos == "bearish_bos"
    )

    wall_broken = (
        direction in {"UP", "DOWN"}
        and (
            (direction == "UP" and call_wall is not None and current > call_wall)
            or (direction == "DOWN" and put_wall is not None and current < put_wall)
        )
    )

    acceptance = False
    wall_distance = None
    if direction == "UP" and call_wall is not None:
        wall_distance = abs(current - call_wall)
        acceptance = current > call_wall and bos_aligned
    elif direction == "DOWN" and put_wall is not None:
        wall_distance = abs(current - put_wall)
        acceptance = current < put_wall and bos_aligned

    iv_expanding = iv_change is not None and iv_change > 0.15
    squeeze_reasons = []
    if negative_gamma:
        squeeze_reasons.append("NEGATIVE_GAMMA")
    if wall_broken:
        squeeze_reasons.append("WALL_BREAK")
    if acceptance:
        squeeze_reasons.append("M5_ACCEPTANCE")
    if range_expansion >= 1.25:
        squeeze_reasons.append("RANGE_EXPANSION")
    if iv_expanding:
        squeeze_reasons.append("IV_EXPANSION")

    flow = state.get("flow") or {}
    put_change = _n(flow.get("delta_oi_put"))
    call_change = _n(flow.get("delta_oi_call"))
    liquidity = state.get("liquidity") or {}
    liquidity_gate = str(liquidity.get("gate") or "").upper()
    liquidity_event = str(liquidity.get("preferred_event") or "").upper()

    gamma_squeeze = negative_gamma and wall_broken and acceptance
    liquidity_squeeze = (
        liquidity_gate == "SWEEP_DETECTED"
        and liquidity_event in {"BUY_SIDE_SWEEP", "SELL_SIDE_SWEEP"}
        and range_expansion >= 1.25
        and bos_aligned
    )
    volatility_squeeze = iv_expanding and range_expansion >= 1.25
    positioning_squeeze = (
        wall_broken
        and put_change is not None
        and call_change is not None
        and (put_change > 0 or call_change > 0)
    )
    squeeze_types = {
        "gamma": "TRIGGERED" if gamma_squeeze else "DEVELOPING" if negative_gamma and wall_broken else "NOT_READY",
        "liquidity": "TRIGGERED" if liquidity_squeeze else "DEVELOPING" if liquidity_gate == "SWEEP_DETECTED" else "NOT_READY",
        "volatility": "TRIGGERED" if volatility_squeeze else "DEVELOPING" if iv_expanding else "NOT_READY",
        "positioning": "DEVELOPING" if positioning_squeeze else "NOT_READY",
    }

    evidence_score = sum([
        2 if negative_gamma else 0,
        2 if wall_broken else 0,
        2 if acceptance else 0,
        1 if range_expansion >= 1.25 else 0,
        1 if iv_expanding else 0,
    ])

    prior_status = str(((psychology or {}).get("squeeze") or {}).get("status") or "").upper()
    failed = prior_status == "SQUEEZE_FAILURE"
    if failed:
        status = "FAILED"
    elif direction in {"UP", "DOWN"} and negative_gamma and wall_broken and acceptance and evidence_score >= 5:
        status = "TRIGGERED"
    elif evidence_score >= 3:
        status = "DEVELOPING"
    else:
        status = "NOT_READY"

    # Never tell the user to chase a squeeze just because status is TRIGGERED.
    # Prefer a momentum entry only while the move is still close to the broken wall.
    atr = _n(m5.get("atr14")) or _n(m15.get("atr14"))
    chase_limit = max(engine.chase_floor, (atr or 10.0) * engine.chase_atr_fraction)
    chase_allowed = status == "TRIGGERED" and wall_distance is not None and wall_distance <= chase_limit
    action = "MOMENTUM_ENTRY" if chase_allowed else "WAIT_RETEST"

    zones = _candidate_retest_zones(current, direction, m5)
    retest_zone = zones[0] if zones else None

    if retest_zone is None and direction in {"UP", "DOWN"}:
        if direction == "UP" and call_wall is not None:
            retest_zone = {
                "type": "BROKEN_WALL",
                "low": call_wall - max(1.0, (atr or 8.0) * 0.15),
                "high": call_wall + max(1.0, (atr or 8.0) * 0.15),
                "mid": call_wall,
                "source": "CALL_WALL",
                "side": "UP",
            }
        elif direction == "DOWN" and put_wall is not None:
            retest_zone = {
                "type": "BROKEN_WALL",
                "low": put_wall - max(1.0, (atr or 8.0) * 0.15),
                "high": put_wall + max(1.0, (atr or 8.0) * 0.15),
                "mid": put_wall,
                "source": "PUT_WALL",
                "side": "DOWN",
            }

    invalidation = None
    if direction == "UP" and call_wall is not None:
        invalidation = call_wall - max(1.0, (atr or 8.0) * 0.25)
    elif direction == "DOWN" and put_wall is not None:
        invalidation = put_wall + max(1.0, (atr or 8.0) * 0.25)

    return {
        "version": "squeeze-playbook-v1",
        "status": status,
        "direction": direction,
        "evidence_score": evidence_score,
        "reason_codes": squeeze_reasons,
        "types": squeeze_types,
        "negative_gamma": negative_gamma,
        "gamma_regime": gamma_regime,
        "in_negative_gamma_zone": in_negative_zone,
        "in_positive_gamma_zone": in_positive_zone,
        "wall_broken": wall_broken,
        "acceptance": acceptance,
        "range_expansion": range_expansion,
        "iv": iv,
        "iv_change": iv_change,
        "iv_expanding": iv_expanding,
        "m5_bos": bos,
        "m5_trend": _trend(technical, "m5"),
        "m15_trend": _trend(technical, "m15"),
        "action": action,
        "chase_allowed": chase_allowed,
        "chase_limit": round(chase_limit, 5),
        "retest_zone": retest_zone,
        "alternative_zones": zones[:3],
        "invalidation": round(invalidation, 5) if invalidation is not None else None,
        "rules": [
            "Do not chase a squeeze solely because gamma is negative.",
            "Prefer wall break + M5 acceptance before momentum entry.",
            "If extended beyond the chase limit, wait for FVG / Order Block / FIB 62-79 or the broken wall retest.",
            "If price re-enters the old range and loses the broken wall, treat the squeeze as failed.",
        ],
    }


__all__ = ["SqueezeEngine", "build_squeeze_playbook"]
