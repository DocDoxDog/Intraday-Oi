"""Data-health utility: source-specific freshness, completeness and provenance."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .market_snapshot import num, ts


MAX_SOURCE_AGE_SECONDS = 900
MAX_FUTURE_SKEW_SECONDS = 30
CRITICAL_SOURCES = ("CFD", "FUTURES", "BASIS")
TIMEFRAME_MINUTES = {
    "m1": 1, "m5": 5, "m15": 15, "m30": 30,
    "h1": 60, "h4": 240, "d1": 1440,
}
DECISION_TIMEFRAMES = ("m5", "m15", "h1", "h4")


def _latest_ohlc_timestamp(technical: dict[str, Any]) -> Any:
    """Return the newest actual candle timestamp, never the scrape time."""
    ohlcv = technical.get("ohlcv") or {}
    candidates: list[datetime] = []
    if isinstance(ohlcv, dict):
        for rows in ohlcv.values():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                stamp = ts(
                    row.get("datetime")
                    or row.get("timestamp")
                    or row.get("time")
                    or row.get("date")
                )
                if stamp is not None:
                    candidates.append(stamp)
    return max(candidates).isoformat() if candidates else None


def build_data_health(
    parsed: dict[str, Any],
    history: dict[str, Any] | None = None,
    *,
    max_age_seconds: int = MAX_SOURCE_AGE_SECONDS,
) -> dict[str, Any]:
    """Build a point-in-time health contract using each source's own timestamp.

    A current pipeline heartbeat is not proof that every upstream price or bar
    is current. Missing source timestamps remain UNKNOWN rather than LIVE.
    """
    observed_at = parsed.get("observed_at") or parsed.get("retrieved_at")
    now = ts(observed_at) or datetime.now(timezone.utc)
    raw = parsed.get("raw_series") or {}
    technical = parsed.get("technical_context") or {}
    conversion = parsed.get("price_conversion") or {}
    delivery = (
        parsed.get("delivery_price_snapshot")
        or raw.get("delivery_price_snapshot")
        or {}
    )
    checks: list[dict[str, Any]] = []

    def add(
        name: str,
        ok: bool,
        source: str,
        source_timestamp: Any,
        detail: Any = None,
        forced_status: str | None = None,
        age_limit_seconds: int | None = None,
    ) -> None:
        stamp = ts(source_timestamp)
        age = (now - stamp).total_seconds() if stamp is not None else None
        forced = str(forced_status or "").upper()
        if forced in {"INVALID", "MISSING", "UNAVAILABLE"}:
            status = forced
        elif stamp is not None and age is not None and age < -MAX_FUTURE_SKEW_SECONDS:
            status = "INVALID"
        elif stamp is not None and age is not None and age > (
            age_limit_seconds if age_limit_seconds is not None else max_age_seconds
        ):
            status = "STALE"
        elif forced == "STALE":
            status = "STALE"
        elif forced == "PARTIAL":
            status = "PARTIAL"
        elif not ok:
            status = "MISSING"
        elif stamp is None:
            status = "UNKNOWN"
        else:
            status = "LIVE"
        checks.append({
            "name": name,
            "status": status,
            "source": source,
            "observed_at": stamp.isoformat() if stamp is not None else None,
            "age_seconds": round(max(0.0, age), 1) if age is not None else None,
            "detail": detail,
        })

    spot_timestamp = (
        delivery.get("market_timestamp")
        or delivery.get("source_timestamp")
        or conversion.get("source_timestamp")
        or (conversion.get("source") or {}).get("timestamp")
    )
    delivery_quality = str(delivery.get("quality_status") or "").upper()
    cfd_forced_status = (
        "STALE" if delivery_quality == "STALE"
        else "INVALID" if delivery_quality == "INVALID"
        else "PARTIAL" if delivery_quality == "MOVED_AFTER_ANALYSIS"
        else None
    )
    add(
        "CFD",
        num(parsed.get("cfd_price")) is not None,
        "TwelveData",
        spot_timestamp,
        detail={
            "source_age_seconds": conversion.get("source_age_seconds"),
            "delivery_quality": delivery_quality or "UNKNOWN",
        },
        forced_status=cfd_forced_status,
    )
    add(
        "FUTURES",
        num(parsed.get("future_price")) is not None,
        "QuikStrike",
        observed_at,
    )
    basis_filter_status = str(
        (conversion.get("basis_filter") or {}).get("status") or ""
    ).upper()
    basis_forced_status = (
        "STALE" if basis_filter_status == "STALE_FUTURES_HOLD"
        else "PARTIAL" if basis_filter_status in {
            "PERSISTENT_SHIFT_PENDING_REANCHOR", "DAILY_BASIS_CAP"
        }
        else None
    )
    add(
        "BASIS",
        num(parsed.get("basis_diff")) is not None,
        "derived",
        spot_timestamp,
        detail=basis_filter_status or "UNKNOWN",
        forced_status=basis_forced_status,
    )

    ohlc_timestamp = _latest_ohlc_timestamp(technical)
    if ohlc_timestamp is None:
        ohlc_timestamp = technical.get("as_of") or technical.get("observed_at")
    add(
        "OHLC",
        bool(technical.get("ohlcv")),
        "TwelveData",
        ohlc_timestamp,
    )
    totals = raw.get("totals") or {}
    oi_rows = raw.get("oi_positioning_rows") or raw.get("strike_rows") or []
    has_oi = bool(oi_rows) and any(
        num(row.get("oiCall")) is not None or num(row.get("oiPut")) is not None
        for row in oi_rows if isinstance(row, dict)
    )
    add("OI", has_oi or bool(totals.get("open_interest_view_total")), "QuikStrike", observed_at)

    gex = raw.get("gex") or {}
    add(
        "GEX",
        bool(gex.get("rows")) and num(gex.get("net_gex")) is not None,
        "QuikStrike",
        observed_at,
        detail=gex.get("status"),
    )
    add("IV", num(parsed.get("vol")) is not None, "QuikStrike", observed_at)

    news_health = raw.get("news_source_health") or {}
    news_status = str(news_health.get("status") or "").upper()
    news_checked = news_health.get("checked_at_utc") or news_health.get("as_of")
    news_force = None
    if news_status in {"PARTIAL"}:
        news_force = "PARTIAL"
    elif news_status in {"FAILED", "NOT_RUN", "UNKNOWN"}:
        news_force = "MISSING"
    elif news_status == "NO_NEWS":
        news_force = None  # Successful empty collection is healthy, not missing.
    news_present = (
        bool(parsed.get("news_context"))
        or bool(raw.get("news_event"))
        or news_status in {"HEALTHY", "NO_NEWS"}
    )
    add(
        "NEWS",
        news_present,
        "news providers",
        news_checked or observed_at,
        detail={
            "status": news_status or "UNKNOWN",
            "sources_succeeded": news_health.get("sources_succeeded"),
            "sources_failed": news_health.get("sources_failed"),
            "items_returned": news_health.get("items_returned"),
        },
        forced_status=news_force,
    )

    time_series = raw.get("time_series") or {}
    timeframes = time_series.get("timeframes") or {}
    timeframe_statuses: dict[str, str] = {}
    valid_timeframes: list[str] = []
    missing_timeframes: list[str] = []
    latest_final_times: list[datetime] = []

    for timeframe, expected_minutes in TIMEFRAME_MINUTES.items():
        payload = timeframes.get(timeframe) if isinstance(timeframes, dict) else None
        payload = payload if isinstance(payload, dict) else {}
        source_status = str(payload.get("status") or "NO_DATA").upper()
        latest_final = ts(payload.get("latest_final_time"))
        latest_any = ts(payload.get("latest_event_time"))

        is_decision_timeframe = timeframe in DECISION_TIMEFRAMES
        if source_status != "VALID":
            forced = "MISSING" if is_decision_timeframe else "UNAVAILABLE"
            timestamp = latest_any
        elif latest_final is None:
            # A forming decision candle is partial; an optional timeframe
            # without a final bar is visible but not a decision blocker.
            forced = "PARTIAL" if is_decision_timeframe else "UNAVAILABLE"
            timestamp = latest_any
        else:
            forced = None
            timestamp = latest_final
            valid_timeframes.append(timeframe)
            latest_final_times.append(latest_final)

        age_limit = expected_minutes * 120 + 60
        check_name = "TIMEFRAME_" + timeframe.upper()
        add(
            check_name,
            source_status == "VALID",
            "TwelveData",
            timestamp.isoformat() if timestamp is not None else None,
            detail={
                "source_status": source_status,
                "latest_final_time": latest_final.isoformat() if latest_final else None,
                "latest_event_time": latest_any.isoformat() if latest_any else None,
                "staleness_seconds": payload.get("staleness_seconds"),
                "expected_minutes": expected_minutes,
                "age_limit_seconds": age_limit,
            },
            forced_status=forced,
            age_limit_seconds=age_limit,
        )
        timeframe_statuses[timeframe] = checks[-1]["status"]
        if checks[-1]["status"] != "LIVE":
            missing_timeframes.append(timeframe)

    required_timeframe_states = [
        timeframe_statuses.get(tf, "MISSING")
        for tf in DECISION_TIMEFRAMES
    ]
    time_series_status = (
        "MISSING" if not any(state == "LIVE" for state in required_timeframe_states)
        else "LIVE" if all(state == "LIVE" for state in required_timeframe_states)
        else "PARTIAL"
    )
    series_stamp = max(latest_final_times).isoformat() if latest_final_times else None
    add(
        "TIME_SERIES",
        bool(valid_timeframes),
        "time_series",
        series_stamp,
        detail={
            "timeframes_live": [
                tf for tf, status in timeframe_statuses.items() if status == "LIVE"
            ],
            "timeframes_partial": [
                tf for tf, status in timeframe_statuses.items() if status == "PARTIAL"
            ],
            "timeframes_missing_or_stale": [
                tf for tf, status in timeframe_statuses.items()
                if status in {"MISSING", "STALE", "UNKNOWN", "INVALID"}
            ],
            "timeframes_unavailable_optional": [
                tf for tf, status in timeframe_statuses.items()
                if status == "UNAVAILABLE"
            ],
            "decision_timeframes": list(DECISION_TIMEFRAMES),
        },
        forced_status=(
            "MISSING" if time_series_status == "MISSING"
            else "PARTIAL" if time_series_status == "PARTIAL"
            else None
        ),
    )

    statuses = [row["status"] for row in checks]
    if any(status in {"STALE", "MISSING", "UNKNOWN", "INVALID"} for status in statuses):
        overall = "DEGRADED"
    elif "PARTIAL" in statuses:
        overall = "PARTIAL"
    else:
        overall = "HEALTHY"

    by_name = {row["name"]: row["status"] for row in checks}
    critical_live = all(by_name.get(name) == "LIVE" for name in CRITICAL_SOURCES)
    decision_sources = (
        "CFD", "FUTURES", "BASIS", "OI", "GEX", "IV",
        *("TIMEFRAME_" + tf.upper() for tf in DECISION_TIMEFRAMES),
    )
    decision_statuses = [by_name.get(name, "UNKNOWN") for name in decision_sources]
    if any(value == "INVALID" for value in decision_statuses):
        decision_status = "INVALID"
    elif any(value == "STALE" for value in decision_statuses):
        decision_status = "STALE"
    elif any(value in {"MISSING", "UNKNOWN", "PARTIAL"} for value in decision_statuses):
        decision_status = "PARTIAL"
    else:
        decision_status = "HEALTHY"
    return {
        "version": "data-health-v2",
        "overall": overall,
        "status": overall,  # Compatibility alias for consumers expecting status.
        "decision_status": decision_status,
        "decision_sources": list(decision_sources),
        "checks": checks,
        "missing": [row["name"] for row in checks if row["status"] == "MISSING"],
        "stale": [row["name"] for row in checks if row["status"] == "STALE"],
        "unknown": [row["name"] for row in checks if row["status"] == "UNKNOWN"],
        "invalid": [row["name"] for row in checks if row["status"] == "INVALID"],
        "partial": [row["name"] for row in checks if row["status"] == "PARTIAL"],
        "unavailable": [row["name"] for row in checks if row["status"] == "UNAVAILABLE"],
        "critical_sources": list(CRITICAL_SOURCES),
        "fail_closed": not critical_live,
        "checked_at": now.isoformat(),
    }


__all__ = [
    "build_data_health",
    "CRITICAL_SOURCES",
    "TIMEFRAME_MINUTES",
    "DECISION_TIMEFRAMES",
]
