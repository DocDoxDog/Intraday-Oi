"""Deterministic runtime/data-quality gate with market-aware freshness semantics."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any

from src.market_calendar import market_status as get_market_status


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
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


def _crossed_non_open_window(
    start: datetime | None,
    end: datetime,
    *,
    profile: str = "EXNESS_XAUUSD",
    max_days: int = 8,
) -> bool:
    """Detect a close/reopen boundary between a last-known quote and now.

    This is evaluated only for stale observations, so the bounded minute walk
    is not on the normal live-price hot path.
    """
    if start is None or end <= start:
        return False
    if (end - start).total_seconds() > max_days * 86400:
        return True

    cursor = start.replace(second=0, microsecond=0)
    while cursor <= end:
        try:
            if get_market_status(cursor, profile) != "OPEN":
                return True
        except (TypeError, ValueError):
            return False
        cursor += timedelta(minutes=1)
    return False


def audit_runtime_payload(
    parsed: dict[str, Any],
    *,
    now: datetime | None = None,
    max_age_minutes: float = 45.0,
    max_price_age_seconds: float = 180.0,
) -> dict[str, Any]:
    """Audit each data domain independently and authorize new entries fail-closed.

    Twelve Data is the only XAU/USD spot/OHLC authority. QuikStrike freshness is
    assessed separately as options positioning data. A market-closed last-known
    value is report-only and can never authorize a new entry.
    """
    reference_now = now or datetime.now(timezone.utc)
    if reference_now.tzinfo is None:
        reference_now = reference_now.replace(tzinfo=timezone.utc)
    reference_now = reference_now.astimezone(timezone.utc)

    raw = parsed.get("raw_series") or {}
    snapshot = (
        parsed.get("delivery_price_snapshot")
        or raw.get("delivery_price_snapshot")
        or {}
    )
    source_status = parsed.get("price_source_status") or {}
    price = _num(snapshot.get("price"))
    if price is None:
        price = _num(parsed.get("market_price"))
    if price is None:
        price = _num(parsed.get("spot_price"))
    source = str(
        snapshot.get("source")
        or parsed.get("price_source")
        or source_status.get("source")
        or ""
    ).strip().lower()
    price_timestamp = _ts(
        snapshot.get("market_timestamp")
        or snapshot.get("timestamp")
        or parsed.get("price_timestamp")
        or source_status.get("timestamp")
    )
    price_age_seconds = (
        max(0.0, (reference_now - price_timestamp).total_seconds())
        if price_timestamp is not None
        else None
    )

    try:
        spot_market_status = get_market_status(
            reference_now,
            str(parsed.get("spot_market_profile") or "EXNESS_XAUUSD"),
        )
    except (TypeError, ValueError):
        spot_market_status = "UNKNOWN"
    try:
        options_market_status = get_market_status(reference_now, "CME_GC")
    except (TypeError, ValueError):
        options_market_status = "UNKNOWN"

    issues: list[str] = []
    warnings: list[str] = []
    source_reported_status = str(source_status.get("status") or "").upper()
    source_reported_unavailable = source_reported_status in {
        "UNAVAILABLE", "ERROR", "FAILED",
    }
    source_reported_stale = source_reported_status == "STALE"
    valid_last_known_price = (
        price is not None
        and price > 0
        and source in {"twelve_data", "twelvedata"}
        and price_timestamp is not None
    )

    if price is None or price <= 0:
        issues.append("TWELVEDATA_PRICE_MISSING")
    if source not in {"twelve_data", "twelvedata"}:
        issues.append("PRICE_SOURCE_NOT_TWELVEDATA")
    if price_timestamp is None:
        issues.append("TWELVEDATA_PRICE_TIMESTAMP_MISSING")

    crossed_close = (
        _crossed_non_open_window(price_timestamp, reference_now)
        if price_age_seconds is not None and price_age_seconds > max_price_age_seconds
        else False
    )
    if spot_market_status == "CLOSED":
        price_status = (
            "CLOSED_LAST_KNOWN" if valid_last_known_price else "FEED_UNAVAILABLE"
        )
    elif spot_market_status == "UNKNOWN":
        price_status = "FEED_UNAVAILABLE"
        issues.append("MARKET_STATUS_UNKNOWN")
    elif not valid_last_known_price or source_reported_unavailable:
        price_status = "FEED_UNAVAILABLE"
        issues.append("TWELVEDATA_PRICE_UNAVAILABLE")
    elif (
        price_age_seconds is not None
        and price_age_seconds <= max_price_age_seconds
        and not source_reported_stale
    ):
        price_status = "LIVE"
    elif crossed_close:
        price_status = "REOPENING_PENDING"
        issues.append("TWELVEDATA_PRICE_REOPENING_PENDING")
    else:
        price_status = "STALE_MARKET_OPEN"
        issues.append("TWELVEDATA_PRICE_STALE")

    if price_status == "STALE_MARKET_OPEN" and "TWELVEDATA_PRICE_STALE" not in issues:
        issues.append("TWELVEDATA_PRICE_STALE")
    if price_status == "REOPENING_PENDING" and "TWELVEDATA_PRICE_REOPENING_PENDING" not in issues:
        issues.append("TWELVEDATA_PRICE_REOPENING_PENDING")
    snapshot_quality = str(snapshot.get("quality_status") or "").upper()
    if snapshot_quality == "MOVED_AFTER_ANALYSIS":
        warnings.append("PRICE_MOVED_AFTER_ANALYSIS")
    elif snapshot_quality == "STALE" and price_status == "LIVE":
        # A provider-level stale flag is authoritative even if a caller supplied
        # an inconsistent age field.
        price_status = "STALE_MARKET_OPEN"
        issues.append("TWELVEDATA_PRICE_STALE")

    observed = _ts(parsed.get("observed_at") or parsed.get("retrieved_at"))
    age_minutes: float | None = None
    if observed is None:
        issues.append("OBSERVED_AT_MISSING_OR_INVALID")
    else:
        age_minutes = max(0.0, (reference_now - observed).total_seconds() / 60.0)
        if age_minutes > max_age_minutes:
            issues.append("MARKET_STATE_STALE")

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
    ohlc_ages: list[float] = []
    ohlc_states: dict[str, str] = {}
    market_closed = spot_market_status == "CLOSED"
    if (not technical or not ohlcv) and not market_closed:
        issues.append("TWELVEDATA_OHLC_UNAVAILABLE")
    elif ohlc_state == "DEGRADED" and not market_closed:
        issues.append("TWELVEDATA_OHLC_DEGRADED")

    timeframe_limits = {
        "m5": 480.0,
        "m15": 1080.0,
        "h1": 3780.0,
        "h4": 14580.0,
    }
    quality_timeframes = ohlc_quality.get("timeframes") or {}
    required_timeframes = ohlc_quality.get("required_timeframes") or quality_timeframes
    for timeframe, maximum_age in timeframe_limits.items():
        tf = required_timeframes.get(timeframe) or quality_timeframes.get(timeframe) or {}
        if not tf or str(tf.get("status") or "").upper() != "VALID":
            ohlc_states[timeframe] = (
                "CLOSED_LAST_KNOWN" if market_closed and bool(ohlcv.get(timeframe))
                else "MISSING"
            )
            if not market_closed:
                issues.append(f"TWELVEDATA_OHLC_{timeframe.upper()}_DEGRADED")
            continue

        stamp = _ts(tf.get("latest") or tf.get("as_of"))
        if stamp is None:
            bars = ohlcv.get(timeframe) or []
            stamps = [
                _ts(row.get("datetime") or row.get("bar_time") or row.get("ts_utc"))
                for row in bars
                if isinstance(row, dict)
            ]
            stamp = max((value for value in stamps if value is not None), default=None)
        if stamp is None:
            ohlc_states[timeframe] = "MISSING"
            if not market_closed:
                issues.append(f"TWELVEDATA_OHLC_{timeframe.upper()}_TIMESTAMP_MISSING")
            continue

        age = max(0.0, (reference_now - stamp).total_seconds())
        ohlc_ages.append(age)
        if market_closed:
            ohlc_states[timeframe] = "CLOSED_LAST_KNOWN"
        elif age > maximum_age:
            ohlc_states[timeframe] = "REOPENING_PENDING" if _crossed_non_open_window(stamp, reference_now) else "STALE"
            suffix = "_REOPENING_PENDING" if ohlc_states[timeframe] == "REOPENING_PENDING" else "_STALE"
            issues.append(f"TWELVEDATA_OHLC_{timeframe.upper()}{suffix}")
        else:
            ohlc_states[timeframe] = "FRESH"

    ohlc_age_seconds = max(ohlc_ages) if ohlc_ages else None

    # Options positioning has its own CME clock and never refreshes/overrides spot.
    options_timestamp = _ts(
        parsed.get("options_observed_at")
        or parsed.get("observed_at")
        or parsed.get("retrieved_at")
    )
    options_age = (
        max(0.0, (reference_now - options_timestamp).total_seconds())
        if options_timestamp
        else None
    )
    oi_available = bool((raw.get("totals") or {}) or (raw.get("oi") or {}))
    gex_available = (
        bool((raw.get("gex") or {}).get("rows"))
        or _num(gamma.get("net_gex")) is not None
    )
    if not oi_available:
        warnings.append("QUIKSTRIKE_OI_MISSING")
    if not gex_available:
        warnings.append("QUIKSTRIKE_GEX_MISSING")
    if options_age is not None and options_age > 900 and options_market_status != "CLOSED":
        warnings.append("QUIKSTRIKE_OPTIONS_STALE")

    news_state = raw.get("news_state") or (raw.get("news_intelligence") or {}).get("news_state") or {}
    if not (parsed.get("news_context") or raw.get("news_intelligence")):
        warnings.append("NEWS_CONTEXT_MISSING")
    elif news_state and not news_state.get("as_of"):
        warnings.append("NEWS_STATE_TIMESTAMP_MISSING")

    entries_allowed = (
        not issues
        and price_status == "LIVE"
        and spot_market_status == "OPEN"
    )
    status = (
        "BLOCKED" if issues
        else "CLOSED" if spot_market_status == "CLOSED"
        else "CLOSE_ONLY" if spot_market_status == "CLOSE_ONLY"
        else "PASS"
    )
    price_age_ok = (
        valid_last_known_price
        and price_age_seconds is not None
        and price_age_seconds <= max_price_age_seconds
        and price_status == "LIVE"
    )
    return {
        "version": "runtime-quality-v3-market-aware",
        "status": status,
        "delivery_allowed": not issues,
        "new_entries_allowed": entries_allowed,
        "market_status": spot_market_status,
        "options_market_status": options_market_status,
        "market_price_status": price_status,
        "price_source": source or "UNKNOWN",
        "price_age_seconds": round(price_age_seconds, 1) if price_age_seconds is not None else None,
        "max_price_age_seconds": max_price_age_seconds,
        "age_minutes": round(age_minutes, 2) if age_minutes is not None else None,
        "max_age_minutes": max_age_minutes,
        "options_age_seconds": round(options_age, 1) if options_age is not None else None,
        "ohlc_age_seconds": round(ohlc_age_seconds, 1) if ohlc_age_seconds is not None else None,
        "critical_fields": {
            "market_price": price is not None and price > 0,
            "price_source": source in {"twelve_data", "twelvedata"},
            "price_timestamp": bool(price_age_ok),
            "observed_at": observed is not None,
        },
        "source_freshness": {
            "PRICE": price_status,
            "OHLC": (
                "CLOSED_LAST_KNOWN" if market_closed and bool(ohlcv)
                else "REOPENING_PENDING" if "REOPENING_PENDING" in ohlc_states.values()
                else "STALE" if "STALE" in ohlc_states.values()
                else "FRESH" if bool(ohlcv) and all(v == "FRESH" for v in ohlc_states.values())
                else "MISSING"
            ),
            "OHLC_TIMEFRAMES": ohlc_states,
            "OPTIONS_OI": (
                "CLOSED_LAST_KNOWN" if options_market_status == "CLOSED" and oi_available
                else "AVAILABLE" if oi_available
                else "MISSING"
            ),
            "OPTIONS_GEX": (
                "CLOSED_LAST_KNOWN" if options_market_status == "CLOSED" and gex_available
                else "AVAILABLE" if gex_available
                else "MISSING"
            ),
        },
        "issues": issues,
        "warnings": warnings,
    }


__all__ = ["audit_runtime_payload"]
