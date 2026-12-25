"""Runtime/data-quality guard for the live GOLD OI pipeline.

The guard is deterministic. It does not decide market direction; it decides
whether the current observation is fresh and complete enough to be shown.
"""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any

def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None

def _ts(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

def audit_runtime_payload(parsed: dict[str, Any], *, now: datetime | None = None, max_age_minutes: float = 45.0, max_price_age_seconds: float = 180.0) -> dict[str, Any]:
    """Return a customer-delivery gate plus machine-readable evidence."""
    reference_now = now or datetime.now(timezone.utc)
    if reference_now.tzinfo is None:
        reference_now = reference_now.replace(tzinfo=timezone.utc)
    reference_now = reference_now.astimezone(timezone.utc)

    future = _num(parsed.get("future_price"))
    cfd = _num(parsed.get("cfd_price"))
    observed = _ts(parsed.get("observed_at") or parsed.get("retrieved_at"))
    issues: list[str] = []
    warnings: list[str] = []

    if future is None:
        issues.append("FUTURES_PRICE_MISSING")
    if cfd is None:
        # CFD conversion is supplemental to the QuikStrike market read.
        # Entry readiness is checked separately through Basis + last-mile Spot.
        warnings.append("CFD_PRICE_MISSING")

    price_conversion = parsed.get("price_conversion") or {}
    delivery_snapshot = parsed.get("delivery_price_snapshot") or (parsed.get("raw_series") or {}).get("delivery_price_snapshot") or {}
    delivery_reference = price_conversion.get("delivery_reference") or {}
    reference_quality = str(delivery_snapshot.get("quality_status") or "").upper()
    price_timestamp = _ts(
        delivery_snapshot.get("market_timestamp")
        or delivery_reference.get("source_timestamp")
        or price_conversion.get("source_timestamp")
    )
    price_age_seconds: float | None = None
    if price_timestamp is not None:
        price_age_seconds = max(0.0, (reference_now - price_timestamp).total_seconds())
        if price_age_seconds > max_price_age_seconds or reference_quality in {"STALE", "INVALID"}:
            warnings.append("DELIVERY_PRICE_STALE")
        elif reference_quality == "MOVED_AFTER_ANALYSIS":
            warnings.append("PRICE_MOVED_AFTER_ANALYSIS")
    elif parsed.get("cfd_price") is not None:
        warnings.append("DELIVERY_PRICE_SOURCE_TIMESTAMP_MISSING")
    if delivery_snapshot and reference_quality in {"STALE", "INVALID"}:
        warnings.append("SPOT_REFERENCE_NOT_CURRENT")

    age_minutes: float | None = None
    if observed is None:
        issues.append("OBSERVED_AT_MISSING_OR_INVALID")
    else:
        age_minutes = max(0.0, (reference_now - observed).total_seconds() / 60.0)
        if age_minutes > max_age_minutes:
            issues.append("MARKET_STATE_STALE")

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    if not state:
        warnings.append("CANONICAL_MARKET_STATE_MISSING")
    volatility = state.get("volatility") or {}
    if _num(volatility.get("iv")) is None and _num(parsed.get("vol")) is None:
        warnings.append("IV_MISSING")
    gamma = state.get("gamma") or {}
    if _num(gamma.get("net_gex")) is None:
        warnings.append("GEX_MISSING")
    technical = parsed.get("technical_context") or {}
    ohlc_quality = technical.get("data_quality") or {}
    if not technical:
        warnings.append("OHLC_CONTEXT_MISSING")
    elif str(ohlc_quality.get("status") or "").upper() == "DEGRADED":
        warnings.append("OHLC_DATA_QUALITY_DEGRADED")
    for timeframe in ("h4", "h1", "m15", "m5"):
        tf = (ohlc_quality.get("timeframes") or {}).get(timeframe) or {}
        if tf and str(tf.get("status") or "").upper() != "VALID":
            warnings.append(f"OHLC_{timeframe.upper()}_DEGRADED")

    news_state = (raw.get("news_state") or (raw.get("news_intelligence") or {}).get("news_state") or {})
    if not (parsed.get("news_context") or raw.get("news_intelligence")):
        warnings.append("NEWS_CONTEXT_MISSING")
    elif news_state and not news_state.get("as_of"):
        warnings.append("NEWS_STATE_TIMESTAMP_MISSING")

    return {
        "version": "runtime-quality-v1",
        "status": "BLOCKED" if issues else "PASS",
        "delivery_allowed": not issues,
        "age_minutes": round(age_minutes, 2) if age_minutes is not None else None,
        "price_age_seconds": round(price_age_seconds, 1) if price_age_seconds is not None else None,
        "max_price_age_seconds": max_price_age_seconds,
        "max_age_minutes": max_age_minutes,
        "critical_fields": {
            "future_price": future is not None,
            "observed_at": observed is not None,
        },
        "supplemental_fields": {
            "cfd_price": cfd is not None,
            "spot_reference": (
                reference_quality in {"FRESH", "MOVED_AFTER_ANALYSIS"}
                and price_timestamp is not None
                and price_age_seconds is not None
                and price_age_seconds <= max_price_age_seconds
            ) if delivery_snapshot else None,
        },
        "issues": issues,
        "warnings": warnings,
    }