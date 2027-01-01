"""Independent freshness contracts for Twelve Data price/OHLC and QuikStrike options."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.market_calendar import is_market_open

from .market_snapshot import num, ts


def build_data_health(parsed: dict[str, Any], history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Report price and options health separately; never make QuikStrike a price authority."""
    now = ts(parsed.get("observed_at") or parsed.get("retrieved_at")) or datetime.now(timezone.utc)
    raw = parsed.get("raw_series") or {}
    snapshot = parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot") or {}
    price_status = parsed.get("price_source_status") or {}
    price_source = str(snapshot.get("source") or parsed.get("price_source") or price_status.get("source") or "").lower()
    price_value = num(snapshot.get("price"))
    if price_value is None:
        price_value = num(parsed.get("market_price")) or num(parsed.get("spot_price"))
    price_at = ts(snapshot.get("market_timestamp") or snapshot.get("timestamp") or parsed.get("price_timestamp") or price_status.get("timestamp"))
    price_age = max(0.0, (now - price_at).total_seconds()) if price_at else None
    price_ok = bool(
        price_value is not None and price_value > 0
        and price_source in {"twelve_data", "twelvedata"}
        and price_at is not None
        and price_age is not None and price_age <= 180
        and str(price_status.get("status") or "LIVE").upper() == "LIVE"
        and str(snapshot.get("quality_status") or "FRESH").upper() not in {"STALE", "INVALID", "UNAVAILABLE"}
    )

    technical = parsed.get("technical_context") or {}
    ohlcv = technical.get("ohlcv") or {}
    ohlc_quality = technical.get("data_quality") or {}
    timeframe_limits = {"m5": 480.0, "m15": 1080.0, "h1": 3780.0, "h4": 14580.0}
    quality_timeframes = ohlc_quality.get("timeframes") or {}
    required_timeframes = ohlc_quality.get("required_timeframes") or quality_timeframes
    ohlc_ages: list[float] = []
    ohlc_timeframes_ok = True
    for timeframe, maximum_age in timeframe_limits.items():
        tf = required_timeframes.get(timeframe) or quality_timeframes.get(timeframe) or {}
        if not tf or str(tf.get("status") or "").upper() != "VALID":
            ohlc_timeframes_ok = False
            continue
        stamp = ts(tf.get("latest") or tf.get("as_of"))
        if stamp is None:
            bars = ohlcv.get(timeframe) or []
            stamps = [ts(row.get("datetime") or row.get("bar_time")) for row in bars if isinstance(row, dict)]
            stamp = max((value for value in stamps if value is not None), default=None)
        if stamp is None:
            ohlc_timeframes_ok = False
            continue
        age = max(0.0, (now - stamp).total_seconds())
        ohlc_ages.append(age)
        if age > maximum_age:
            ohlc_timeframes_ok = False
    ohlc_age = max(ohlc_ages) if ohlc_ages else None
    ohlc_ok = bool(ohlcv) and ohlc_timeframes_ok and str(ohlc_quality.get("status") or "OK").upper() != "DEGRADED"

    options_at = ts(parsed.get("options_observed_at") or parsed.get("observed_at") or parsed.get("retrieved_at"))
    options_age = max(0.0, (now - options_at).total_seconds()) if options_at else None
    oi_ok = bool((raw.get("totals") or {}) or (raw.get("oi") or {}))
    gex_ok = bool((raw.get("gex") or {}).get("rows"))

    market_open = is_market_open(now)
    checks = [
        {"name": "PRICE", "status": "LIVE" if price_ok else "STALE" if price_value is not None else "MISSING", "source": "Twelve Data", "age_seconds": round(price_age, 1) if price_age is not None else None, "detail": "sole decision-price authority"},
        {"name": "OHLC", "status": "LIVE" if ohlc_ok else "STALE" if ohlcv else "MISSING", "source": "Twelve Data", "age_seconds": round(ohlc_age, 1) if ohlc_age is not None else None, "detail": "M1/M5/M15/M30/H1/H4/D1 technical candles"},
        {"name": "OPTIONS_OI", "status": "LIVE" if oi_ok and (options_age is None or options_age <= 900) else "STALE" if oi_ok else "MISSING", "source": "QuikStrike", "age_seconds": round(options_age, 1) if options_age is not None else None, "detail": "options positioning only"},
        {"name": "OPTIONS_GEX", "status": "LIVE" if gex_ok and (options_age is None or options_age <= 900) else "STALE" if gex_ok else "MISSING", "source": "QuikStrike", "age_seconds": round(options_age, 1) if options_age is not None else None, "detail": "options gamma and wall data only"},
    ]
    statuses = [item["status"] for item in checks]
    overall = "BLOCKED" if not price_ok or not ohlc_ok else "DEGRADED" if any(item != "LIVE" for item in statuses) else "HEALTHY"
    return {
        "version": "data-health-v2",
        "overall": overall,
        "price": {"source": "Twelve Data", "value": price_value, "timestamp": price_at.isoformat() if price_at else None, "age_seconds": round(price_age, 1) if price_age is not None else None, "status": "LIVE" if price_ok else "STALE" if price_value is not None else "UNAVAILABLE"},
        "options": {"source": "QuikStrike", "oi_status": checks[2]["status"], "gex_status": checks[3]["status"], "age_seconds": round(options_age, 1) if options_age is not None else None},
        "checks": checks,
        "missing": [item["name"] for item in checks if item["status"] == "MISSING"],
        "stale": [item["name"] for item in checks if item["status"] == "STALE"],
        "fail_closed": not (price_ok and ohlc_ok),
        "market_open": market_open,
        "new_entries_allowed": price_ok and ohlc_ok and market_open,
    }
