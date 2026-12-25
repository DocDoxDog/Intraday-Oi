"""Data-health utility with one authoritative market-decision source.

QuikStrike is the sole freshness authority for the required Futures/OI/GEX
packet. When source timestamp metadata is available, it—not scrape completion
time—anchors freshness. Spot conversion, technical timeframes and news remain
supplemental evidence and do not need cross-provider timestamp synchronization.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .market_snapshot import num, ts


MAX_SOURCE_AGE_SECONDS = 900
MAX_FUTURE_SKEW_SECONDS = 30
# QuikStrike is the single authority for the OI/GEX market-decision packet.
CRITICAL_SOURCES = ("FUTURES", "OI", "GEX")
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
    checked_at: Any = None,
) -> dict[str, Any]:
    """Build a point-in-time health contract using one decision authority.

    A source-asserted QuikStrike timestamp anchors the required Futures/OI/GEX
    packet when heartbeat metadata is available. Capture time is diagnostic
    only in that case; legacy payloads retain their previous capture-time
    fallback. Twelve Data Spot/Basis, OHLC, timeframe bars and news keep
    independent diagnostic timestamps. A separate
    execution_status reports whether the Futures-to-CFD Basis transform is
    ready; the last-mile Spot quote is validated by the separate delivery gate.
    """
    observed_at = parsed.get("observed_at") or parsed.get("retrieved_at")
    snapshot_time = ts(observed_at)
    now = ts(checked_at) or datetime.now(timezone.utc)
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
        limit = age_limit_seconds if age_limit_seconds is not None else max_age_seconds
        if forced in {"INVALID", "MISSING", "UNAVAILABLE"}:
            status = forced
        elif stamp is not None and age is not None and age < -MAX_FUTURE_SKEW_SECONDS:
            status = "INVALID"
        elif stamp is not None and age is not None and age > limit:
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

    # Supplemental Spot/Basis timestamps are diagnostic and execution-only.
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
            "role": "SUPPLEMENTAL_EXECUTION_REFERENCE",
        },
        forced_status=cfd_forced_status,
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

    # All required decision fields inherit exactly the same QuikStrike
    # snapshot timestamp. No cross-provider timestamp equality is required.
    add(
        "FUTURES",
        num(parsed.get("future_price")) is not None,
        "QuikStrike",
        snapshot_time,
        detail={"authority": "QUIKSTRIKE_DECISION_SNAPSHOT"},
    )
    totals = raw.get("totals") or {}
    oi_rows = raw.get("oi_positioning_rows") or raw.get("strike_rows") or []
    has_oi = bool(oi_rows) and any(
        num(row.get("oiCall")) is not None or num(row.get("oiPut")) is not None
        for row in oi_rows if isinstance(row, dict)
    )
    add(
        "OI",
        has_oi or num(totals.get("open_interest_view_total")) is not None,
        "QuikStrike",
        snapshot_time,
        detail={"authority": "QUIKSTRIKE_DECISION_SNAPSHOT"},
    )

    gex = raw.get("gex") or {}
    add(
        "GEX",
        bool(gex.get("rows")) and num(gex.get("net_gex")) is not None,
        "QuikStrike",
        snapshot_time,
        detail={
            "authority": "QUIKSTRIKE_DECISION_SNAPSHOT",
            "source_status": gex.get("status"),
        },
    )
    # IV is useful context but is not allowed to veto a valid Futures/OI/GEX
    # packet by itself.
    add(
        "IV",
        num(parsed.get("vol")) is not None,
        "QuikStrike",
        snapshot_time,
        detail={"role": "SUPPLEMENTAL_VOLATILITY_CONTEXT"},
    )

    # News health remains visible to the operator but is not a market-data
    # freshness gate for the OI/GEX decision.
    news_health = raw.get("news_source_health") or {}
    news_status = str(news_health.get("status") or "").upper()
    news_checked = news_health.get("checked_at_utc") or news_health.get("as_of")
    news_force = None
    if news_status == "PARTIAL":
        news_force = "PARTIAL"
    elif news_status in {"FAILED", "NOT_RUN", "UNKNOWN"}:
        news_force = "MISSING"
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
            "role": "OPTIONAL_CONTEXT",
        },
        forced_status=news_force,
    )

    ohlc_timestamp = _latest_ohlc_timestamp(technical)
    add(
        "OHLC",
        bool(technical.get("ohlcv")),
        "TwelveData",
        ohlc_timestamp,
        detail={"role": "OPTIONAL_TECHNICAL_CONTEXT"},
    )

    # Technical timeframes remain per-timeframe diagnostics because the
    # latest completed M5 and H4 bars are naturally not timestamp-identical.
    time_series = raw.get("time_series") or {}
    timeframes = time_series.get("timeframes") or {}
    timeframe_statuses: dict[str, str] = {}
    valid_timeframes: list[str] = []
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
            forced = "PARTIAL" if is_decision_timeframe else "UNAVAILABLE"
            timestamp = latest_any
        else:
            forced = None
            timestamp = latest_final
            valid_timeframes.append(timeframe)
            latest_final_times.append(latest_final)

        age_limit = expected_minutes * 120 + 60
        add(
            "TIMEFRAME_" + timeframe.upper(),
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
                "role": "OPTIONAL_TECHNICAL_CONTEXT",
            },
            forced_status=forced,
            age_limit_seconds=age_limit,
        )
        timeframe_statuses[timeframe] = checks[-1]["status"]

    series_stamp = max(latest_final_times).isoformat() if latest_final_times else None
    time_series_status = (
        "MISSING" if not any(
            timeframe_statuses.get(tf) == "LIVE" for tf in DECISION_TIMEFRAMES
        )
        else "LIVE" if all(
            timeframe_statuses.get(tf) == "LIVE" for tf in DECISION_TIMEFRAMES
        )
        else "PARTIAL"
    )
    add(
        "TIME_SERIES",
        bool(valid_timeframes),
        "TwelveData",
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
            "role": "OPTIONAL_TECHNICAL_CONTEXT",
            "aggregate_status": time_series_status,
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
    critical_states = [by_name.get(name, "UNKNOWN") for name in CRITICAL_SOURCES]
    critical_live = all(state == "LIVE" for state in critical_states)
    if any(state == "INVALID" for state in critical_states):
        decision_status = "INVALID"
    elif any(state == "STALE" for state in critical_states):
        decision_status = "STALE"
    elif any(state == "MISSING" for state in critical_states):
        decision_status = "INVALID"
    elif any(state in {"UNKNOWN", "PARTIAL"} for state in critical_states):
        decision_status = "PARTIAL"
    else:
        decision_status = "HEALTHY"

    # Basis is the coordinate transform for QuikStrike Futures levels into
    # the customer's CFD chart. The last-mile quote refresh independently
    # validates current Spot price immediately before delivery.
    execution_sources = ("BASIS",)
    execution_states = [by_name.get(name, "UNKNOWN") for name in execution_sources]
    execution_ready = all(state == "LIVE" for state in execution_states)
    execution_reasons = [
        name for name in execution_sources if by_name.get(name) != "LIVE"
    ]

    return {
        "version": "data-health-v3",
        "overall": overall,
        "status": overall,
        "decision_source": "QuikStrike",
        "decision_status": decision_status,
        "decision_sources": list(CRITICAL_SOURCES),
        "critical_sources": list(CRITICAL_SOURCES),
        "freshness_anchor": {
            "source": "QuikStrike",
            "timestamp": snapshot_time.isoformat() if snapshot_time else None,
            "max_age_seconds": max_age_seconds,
        },
        "execution_status": "READY" if execution_ready else "WAIT_PRICE_REFERENCE",
        "execution_sources": list(execution_sources),
        "execution_reasons": execution_reasons,
        "checks": checks,
        "missing": [row["name"] for row in checks if row["status"] == "MISSING"],
        "stale": [row["name"] for row in checks if row["status"] == "STALE"],
        "unknown": [row["name"] for row in checks if row["status"] == "UNKNOWN"],
        "invalid": [row["name"] for row in checks if row["status"] == "INVALID"],
        "partial": [row["name"] for row in checks if row["status"] == "PARTIAL"],
        "unavailable": [row["name"] for row in checks if row["status"] == "UNAVAILABLE"],
        "fail_closed": not critical_live,
        "checked_at": now.isoformat(),
    }


__all__ = [
    "build_data_health",
    "CRITICAL_SOURCES",
    "TIMEFRAME_MINUTES",
    "DECISION_TIMEFRAMES",
]
