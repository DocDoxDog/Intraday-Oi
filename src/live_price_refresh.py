"""Last-mile quote refresh before customer charts and trade-plan delivery."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable


def _number(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _m15_atr(parsed: dict[str, Any], period: int = 14) -> float | None:
    technical = parsed.get("technical_context") or {}
    ohlcv = technical.get("ohlcv") or {}
    rows = ohlcv.get("m15") or ohlcv.get("M15") or []
    if len(rows) < period + 1:
        return None
    ranges = []
    for previous, current in zip(rows[-period - 1:-1], rows[-period:]):
        high, low, close = (_number(current.get(k)) for k in ("high", "low", "close"))
        prev_close = _number(previous.get("close"))
        if None in (high, low, close, prev_close):
            continue
        ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    return sum(ranges) / len(ranges) if len(ranges) == period else None


def _block_new_entries(ai_result: dict[str, Any], reason: str) -> None:
    trade_plan = ai_result.setdefault("trade_plan", {})
    execution = trade_plan.get("execution_plan")
    if not isinstance(execution, dict):
        execution = {}
        trade_plan["execution_plan"] = execution
    execution["pending_orders"] = []
    execution["routes"] = []
    execution["status"] = "WAIT"
    execution["state"] = "WAIT"
    execution["skip_reason"] = reason
    execution["pending_order_block_reason"] = reason
    trade_plan["status"] = "WAIT"
    trade_plan["direction"] = "WAIT"
    trade_plan["skip_reason"] = reason


def refresh_delivery_price(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    *,
    fetcher: Callable[..., dict[str, Any]] | None = None,
    max_age_seconds: int = 120,
    drift_atr_multiple: float = 0.35,
    minimum_drift_points: float = 1.0,
) -> dict[str, Any]:
    """Refresh CFD price after analysis; stale/shifted prices cannot publish new entries.

    This updates the live quote only. Futures OI strikes and their captured
    basis stay fixed to their original QuikStrike snapshot.
    """
    old_price = _number(parsed.get("cfd_price"))
    if fetcher is None:
        from src.twelve_data import fetch_spot
        fetcher = fetch_spot
    try:
        quote = fetcher(max_age_seconds=max_age_seconds)
        new_price = _number(quote.get("spot_price"))
        timestamp = quote.get("timestamp")
        age = _number(quote.get("age_seconds"))
        if new_price is None or not timestamp:
            raise ValueError("QUOTE_PRICE_OR_TIMESTAMP_MISSING")
        if age is None or age > max_age_seconds:
            raise ValueError("QUOTE_SOURCE_STALE")
        if age < 0:
            raise ValueError("QUOTE_TIMESTAMP_INVALID")

        move = new_price - old_price if old_price is not None else None
        atr = _m15_atr(parsed)
        tolerance = max((atr or 0.0) * drift_atr_multiple, minimum_drift_points)
        parsed["cfd_price"] = new_price
        parsed["spot_price"] = new_price
        parsed["spot_source"] = quote.get("source") or "twelve_data"
        conversion = parsed.setdefault("price_conversion", {})
        conversion.update({
            "source_timestamp": timestamp,
            "age_seconds": age,
            "max_age_seconds": max_age_seconds,
            "source": quote.get("source") or "twelve_data",
            "source_endpoint": quote.get("source_endpoint"),
            "refresh_stage": "PRE_DELIVERY",
        })
        status = "REFRESHED"
        reason = None
        if move is not None and abs(move) > tolerance:
            status = "PRICE_MOVED"
            reason = "PRICE_MOVED_AFTER_ANALYSIS"
            _block_new_entries(ai_result, reason)
        result = {
            "version": "delivery-price-v1", "status": status,
            "old_price": old_price, "current_price": new_price,
            "move_points": round(move, 3) if move is not None else None,
            "atr14_m15": round(atr, 3) if atr is not None else None,
            "drift_tolerance_points": round(tolerance, 3),
            "source_timestamp": timestamp, "age_seconds": age,
            "max_age_seconds": max_age_seconds,
            "source": quote.get("source") or "twelve_data",
            "reason": reason, "new_entries_allowed": reason is None,
        }
    except Exception as exc:
        _block_new_entries(ai_result, "PRICE_REFRESH_UNAVAILABLE")
        result = {
            "version": "delivery-price-v1", "status": "FAILED",
            "old_price": old_price, "current_price": old_price,
            "source_timestamp": (parsed.get("price_conversion") or {}).get("source_timestamp"),
            "reason": "PRICE_REFRESH_UNAVAILABLE",
            "error": f"{type(exc).__name__}: {exc}",
            "new_entries_allowed": False,
        }
    parsed.setdefault("raw_series", {})["late_price_refresh"] = result
    ai_result["price_refresh"] = result
    return result
