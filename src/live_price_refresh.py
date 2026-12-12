"""Last-mile quote refresh before customer charts and trade-plan delivery."""
from __future__ import annotations

import hashlib
import json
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
    """Keep the analytical roadmap visible while removing execution permission."""
    trade_plan = ai_result.setdefault("trade_plan", {})
    execution = trade_plan.get("execution_plan")
    if not isinstance(execution, dict):
        execution = {}
        trade_plan["execution_plan"] = execution

    note = (
        "ราคาเปลี่ยนหลังวิเคราะห์ — คงแผนเดิมไว้เป็นแนวทาง "
        "แต่ต้องรอประเมิน Entry ใหม่ก่อนเปิดสถานะ"
        if reason == "PRICE_MOVED_AFTER_ANALYSIS"
        else "ราคาอ้างอิงรอบส่งไม่ผ่านการตรวจสอบ — แผนนี้ยังไม่อนุญาตให้เปิดสถานะใหม่"
    )
    execution["status"] = "WAIT"
    execution["state"] = "WAIT"
    execution["trade_permission"] = "WAIT_PRICE_REVALIDATION"
    execution["skip_reason"] = reason
    execution["pending_order_block_reason"] = reason
    execution["price_revalidation_note"] = note

    setups: list[dict[str, Any]] = []
    primary = execution.get("primary_setup")
    if isinstance(primary, dict):
        setups.append(primary)
    for key in ("pending_orders", "routes"):
        for item in execution.get(key) or []:
            if isinstance(item, dict):
                setups.append(item)

    seen: set[int] = set()
    for setup in setups:
        if id(setup) in seen:
            continue
        seen.add(id(setup))
        setup["execution_ready"] = False
        setup["state"] = "WAIT"
        setup["trade_permission"] = "WAIT_PRICE_REVALIDATION"
        setup["price_revalidation_required"] = True
        conditions = list(setup.get("conditions") or [])
        if note not in conditions:
            conditions.append(note)
        setup["conditions"] = conditions

    trade_plan["status"] = "WAIT"
    trade_plan["direction"] = "WAIT"
    trade_plan["skip_reason"] = reason
    trade_plan["price_revalidation_note"] = note


def _build_snapshot(
    quote: dict[str, Any],
    *,
    price: float,
    received_at: str,
    analysis_cfd_price: float | None,
) -> dict[str, Any]:
    source = str(quote.get("source") or "unknown")
    symbol = str(quote.get("symbol") or "XAU/USD")
    timestamp = str(quote["timestamp"])
    identity = {
        "source": source,
        "symbol": symbol,
        "timestamp": timestamp,
        "price": round(price, 6),
    }
    snapshot_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    return {
        "snapshot_id": snapshot_id,
        "instrument": "XAUUSD_SPOT_REFERENCE",
        "symbol": symbol,
        "source": source,
        "source_endpoint": quote.get("source_endpoint"),
        "price": price,
        "analysis_cfd_price": analysis_cfd_price,
        "market_timestamp": timestamp,
        "received_at": received_at,
        "quality_status": "FRESH",
        "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
    }


def refresh_delivery_price(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    *,
    fetcher: Callable[..., dict[str, Any]] | None = None,
    max_age_seconds: int = 120,
    drift_atr_multiple: float = 0.35,
    minimum_drift_points: float = 1.0,
) -> dict[str, Any]:
    """Freeze one timestamped spot-reference snapshot for all delivery renderers.

    Futures OI strikes and their captured basis remain tied to the original
    QuikStrike snapshot. A moved/failed live quote blocks execution but keeps
    the original conditional roadmap visible for context.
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

        received_at = datetime.now(timezone.utc).isoformat()
        snapshot = _build_snapshot(
            quote,
            price=new_price,
            received_at=received_at,
            analysis_cfd_price=old_price,
        )
        move = new_price - old_price if old_price is not None else None
        atr = _m15_atr(parsed)
        tolerance = max((atr or 0.0) * drift_atr_multiple, minimum_drift_points)

        # Keep the CFD-equivalent price and its stabilized basis immutable.
        # The fresh XAU/USD quote is a separate spot reference, not an Exness
        # XAUUSDm execution quote and not a replacement for the basis anchor.
        parsed["spot_price"] = new_price
        parsed["spot_reference_price"] = new_price
        parsed["spot_source"] = snapshot["source"]
        parsed["delivery_price_snapshot"] = snapshot
        conversion = parsed.setdefault("price_conversion", {})
        conversion["delivery_reference"] = {
            "source_timestamp": timestamp,
            "age_seconds": age,
            "max_age_seconds": max_age_seconds,
            "source": snapshot["source"],
            "source_endpoint": quote.get("source_endpoint"),
            "snapshot_id": snapshot["snapshot_id"],
            "instrument": snapshot["instrument"],
            "price_role": snapshot["price_role"],
        }

        status = "REFRESHED"
        reason = None
        if move is not None and abs(move) > tolerance:
            status = "PRICE_MOVED"
            reason = "PRICE_MOVED_AFTER_ANALYSIS"
            snapshot["quality_status"] = "MOVED_AFTER_ANALYSIS"
            _block_new_entries(ai_result, reason)

        result = {
            "version": "delivery-price-v2",
            "status": status,
            "snapshot_id": snapshot["snapshot_id"],
            "old_price": old_price,
            "analysis_cfd_price": old_price,
            "current_price": new_price,
            "spot_reference_price": new_price,
            "move_points": round(move, 3) if move is not None else None,
            "atr14_m15": round(atr, 3) if atr is not None else None,
            "drift_tolerance_points": round(tolerance, 3),
            "source_timestamp": timestamp,
            "received_at": received_at,
            "age_seconds": age,
            "max_age_seconds": max_age_seconds,
            "source": snapshot["source"],
            "symbol": snapshot["symbol"],
            "instrument": snapshot["instrument"],
            "price_role": snapshot["price_role"],
            "reason": reason,
            "new_entries_allowed": reason is None,
        }
    except Exception as exc:
        _block_new_entries(ai_result, "PRICE_REFRESH_UNAVAILABLE")
        previous_snapshot = parsed.get("delivery_price_snapshot")
        if not isinstance(previous_snapshot, dict):
            previous_snapshot = {
                "snapshot_id": None,
                "instrument": "XAUUSD_SPOT_REFERENCE",
                "symbol": "XAU/USD",
                "source": "twelve_data",
                "price": None,
                "analysis_cfd_price": old_price,
                "market_timestamp": None,
                "received_at": datetime.now(timezone.utc).isoformat(),
                "quality_status": "STALE",
                "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
            }
            parsed["delivery_price_snapshot"] = previous_snapshot
        else:
            previous_snapshot["quality_status"] = "STALE"
        parsed["spot_reference_quality"] = "STALE"
        result = {
            "version": "delivery-price-v2",
            "status": "FAILED",
            "snapshot_id": (
                previous_snapshot.get("snapshot_id")
                if isinstance(previous_snapshot, dict)
                else None
            ),
            "old_price": old_price,
            "current_price": old_price,
            "source_timestamp": (parsed.get("price_conversion") or {}).get("source_timestamp"),
            "reason": "PRICE_REFRESH_UNAVAILABLE",
            "error": f"{type(exc).__name__}: {exc}",
            "new_entries_allowed": False,
        }

    parsed.setdefault("raw_series", {})["late_price_refresh"] = result
    parsed["raw_series"]["delivery_price_snapshot"] = parsed.get("delivery_price_snapshot")
    ai_result["price_refresh"] = result
    ai_result["delivery_price_snapshot"] = parsed.get("delivery_price_snapshot")
    return result
