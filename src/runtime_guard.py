"""Runtime/data-quality guard for the live GOLD OI pipeline.

The guard is deterministic. It does not decide market direction; it decides
whether the current observation is fresh and complete enough to be shown.
"""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any

from .market_calendar import market_status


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

def audit_runtime_payload(
    parsed: dict[str, Any],
    *,
    now: datetime | None = None,
    max_age_minutes: float = 45.0,
    max_price_age_seconds: float = 180.0,
    max_entry_price_age_seconds: float = 120.0,
) -> dict[str, Any]:
    """Gate report freshness separately from the stricter new-entry price age."""
    reference_now = now or datetime.now(timezone.utc)
    if reference_now.tzinfo is None:
        reference_now = reference_now.replace(tzinfo=timezone.utc)
    reference_now = reference_now.astimezone(timezone.utc)

    snapshot = parsed.get("delivery_price_snapshot") or (parsed.get("raw_series") or {}).get("delivery_price_snapshot") or {}
    source_status = parsed.get("price_source_status") or {}
    price = _num(snapshot.get("price"))
    if price is None:
        price = _num(parsed.get("market_price"))
    if price is None:
        price = _num(parsed.get("spot_price"))
    source = str(snapshot.get("source") or parsed.get("price_source") or source_status.get("source") or "").strip().lower()
    price_timestamp = _ts(
        snapshot.get("market_timestamp")
        or snapshot.get("timestamp")
        or parsed.get("price_timestamp")
        or source_status.get("timestamp")
    )
    price_age_seconds = (
        max(0.0, (reference_now - price_timestamp).total_seconds())
        if price_timestamp is not None else None
    )
    issues: list[str] = []
    entry_issues: list[str] = []
    warnings: list[str] = []
    try:
        session_status = market_status(reference_now, "EXNESS_XAUUSD")
    except Exception:
        # Calendar uncertainty is never permission to trade.
        session_status = "UNKNOWN"
        warnings.append("MARKET_CALENDAR_UNAVAILABLE")
    market_open = session_status == "OPEN"
    market_closed = session_status in {"CLOSED", "CLOSE_ONLY"}
    if session_status == "UNKNOWN":
        issues.append("MARKET_STATUS_UNKNOWN")

    if price is None or price <= 0:
        issues.append("TWELVEDATA_PRICE_MISSING")
    if source not in {"twelve_data", "twelvedata"}:
        issues.append("PRICE_SOURCE_NOT_TWELVEDATA")
    provider_status = str(source_status.get("status") or "").upper()
    snapshot_quality = str(snapshot.get("quality_status") or "").upper()
    provider_unavailable = provider_status in {"UNAVAILABLE", "ERROR"} or (
        provider_status == "STALE" and market_open
    )
    if provider_unavailable:
        issues.append("TWELVEDATA_PRICE_UNAVAILABLE")
    if price_timestamp is None:
        issues.append("TWELVEDATA_PRICE_TIMESTAMP_MISSING")
        entry_issues.append("TWELVEDATA_ENTRY_PRICE_TIMESTAMP_MISSING")
    elif price_age_seconds is not None:
        if price_age_seconds > max_price_age_seconds:
            if market_open:
                issues.append("TWELVEDATA_PRICE_STALE")
            elif market_closed:
                warnings.append("TWELVEDATA_PRICE_LAST_KNOWN")
            else:
                issues.append("MARKET_STATUS_UNKNOWN_PRICE_FRESHNESS")
        elif market_open and price_age_seconds > max_entry_price_age_seconds:
            entry_issues.append("TWELVEDATA_PRICE_TOO_OLD_FOR_NEW_ENTRY")
    if snapshot_quality == "STALE":
        if market_open:
            if "TWELVEDATA_PRICE_STALE" not in issues:
                issues.append("TWELVEDATA_PRICE_STALE")
        elif market_closed:
            warnings.append("TWELVEDATA_PRICE_LAST_KNOWN")
        else:
            issues.append("MARKET_STATUS_UNKNOWN_PRICE_FRESHNESS")
    elif snapshot_quality == "MOVED_AFTER_ANALYSIS":
        warnings.append("PRICE_MOVED_AFTER_ANALYSIS")

    observed = _ts(parsed.get("observed_at") or parsed.get("retrieved_at"))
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
    ohlcv = technical.get("ohlcv") or {}
    ohlc_quality = technical.get("data_quality") or {}
    ohlc_state = str(ohlc_quality.get("status") or "").upper()
    if not technical or not ohlcv:
        issues.append("TWELVEDATA_OHLC_UNAVAILABLE")
    elif ohlc_state == "DEGRADED":
        issues.append("TWELVEDATA_OHLC_DEGRADED")
    timeframe_limits = {"m5": 480.0, "m15": 1080.0, "h1": 3780.0, "h4": 14580.0}
    quality_timeframes = ohlc_quality.get("timeframes") or {}
    required_timeframes = ohlc_quality.get("required_timeframes") or quality_timeframes
    ohlc_ages: list[float] = []
    for timeframe, maximum_age in timeframe_limits.items():
        tf = required_timeframes.get(timeframe) or quality_timeframes.get(timeframe) or {}
        if not tf or str(tf.get("status") or "").upper() != "VALID":
            issues.append(f"TWELVEDATA_OHLC_{timeframe.upper()}_DEGRADED")
            continue
        stamp = _ts(tf.get("latest") or tf.get("as_of"))
        if stamp is None:
            bars = ohlcv.get(timeframe) or []
            stamps = [_ts(row.get("datetime") or row.get("bar_time")) for row in bars if isinstance(row, dict)]
            stamp = max((value for value in stamps if value is not None), default=None)
        if stamp is None:
            issues.append(f"TWELVEDATA_OHLC_{timeframe.upper()}_TIMESTAMP_MISSING")
            continue
        age = max(0.0, (reference_now - stamp).total_seconds())
        ohlc_ages.append(age)
        if age > maximum_age:
            if market_open:
                issues.append(f"TWELVEDATA_OHLC_{timeframe.upper()}_STALE")
            elif market_closed:
                warnings.append(f"TWELVEDATA_OHLC_{timeframe.upper()}_LAST_KNOWN")
            else:
                issues.append("MARKET_STATUS_UNKNOWN_OHLC_FRESHNESS")
    ohlc_age_seconds = max(ohlc_ages) if ohlc_ages else None

    # Options freshness is tracked independently from spot-price freshness.
    options_timestamp = _ts(parsed.get("options_observed_at") or parsed.get("observed_at") or parsed.get("retrieved_at"))
    options_age = max(0.0, (reference_now - options_timestamp).total_seconds()) if options_timestamp else None
    oi_available = bool((raw.get("totals") or {}) or (raw.get("oi") or {}))
    gex_available = bool((raw.get("gex") or {}).get("rows")) or _num(gamma.get("net_gex")) is not None
    if not oi_available:
        warnings.append("QUIKSTRIKE_OI_MISSING")
    if not gex_available:
        warnings.append("QUIKSTRIKE_GEX_MISSING")
    if options_age is not None and options_age > 900:
        warnings.append("QUIKSTRIKE_OPTIONS_STALE")

    news_state = raw.get("news_state") or (raw.get("news_intelligence") or {}).get("news_state") or {}
    if not (parsed.get("news_context") or raw.get("news_intelligence")):
        warnings.append("NEWS_CONTEXT_MISSING")
    elif news_state and not news_state.get("as_of"):
        warnings.append("NEWS_STATE_TIMESTAMP_MISSING")

    status = "BLOCKED" if issues else (
        "CLOSED_LAST_KNOWN" if market_closed else "PASS"
    )
    ohlc_last_known = any(
        warning.startswith("TWELVEDATA_OHLC_") and warning.endswith("_LAST_KNOWN")
        for warning in warnings
    )
    ohlc_freshness = (
        "MISSING" if not ohlcv
        else "LAST_KNOWN" if ohlc_last_known
        else "STALE" if any(issue.startswith("TWELVEDATA_OHLC_") for issue in issues)
        else "FRESH"
    )
    return {
        "version": "runtime-quality-v3",
        "status": status,
        "market_status": session_status,
        "freshness_state": (
            "LIVE" if market_open and not issues
            else "REOPENING_PENDING" if market_open and provider_status == "REOPENING_PENDING"
            else "STALE_MARKET_OPEN" if market_open
            else "CLOSED_LAST_KNOWN" if market_closed and not issues
            else "FEED_UNAVAILABLE"
        ),
        "delivery_allowed": not issues,
        "new_entries_allowed": not issues and not entry_issues and market_open,
        "price_source": source or "UNKNOWN",
        "price_age_seconds": round(price_age_seconds, 1) if price_age_seconds is not None else None,
        "max_price_age_seconds": max_price_age_seconds,
        "max_entry_price_age_seconds": max_entry_price_age_seconds,
        "entry_issues": entry_issues,
        "age_minutes": round(age_minutes, 2) if age_minutes is not None else None,
        "max_age_minutes": max_age_minutes,
        "options_age_seconds": round(options_age, 1) if options_age is not None else None,
        "ohlc_age_seconds": round(ohlc_age_seconds, 1) if ohlc_age_seconds is not None else None,
        "critical_fields": {
            "market_price": price is not None and price > 0,
            "price_source": source in {"twelve_data", "twelvedata"},
            "price_timestamp": price_timestamp is not None and price_age_seconds is not None and price_age_seconds <= max_price_age_seconds,
            "observed_at": observed is not None,
        },
        "source_freshness": {
            "PRICE": "FRESH" if price is not None and source in {"twelve_data", "twelvedata"} and price_age_seconds is not None and price_age_seconds <= max_price_age_seconds else "LAST_KNOWN" if price is not None and market_closed else "STALE" if price is not None else "MISSING",
            "OHLC": ohlc_freshness,
            "OPTIONS_OI": "AVAILABLE" if oi_available else "MISSING",
            "OPTIONS_GEX": "AVAILABLE" if gex_available else "MISSING",
        },
        "issues": issues,
        "warnings": warnings + entry_issues,
    }
