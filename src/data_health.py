"""Data-health utility with one authoritative market-decision source.

QuikStrike is the sole freshness authority for the required Futures/OI/GEX
packet. When source timestamp metadata is available, it—not scrape completion
time—anchors freshness. Spot conversion, technical timeframes and news remain
supplemental evidence and do not need cross-provider timestamp synchronization.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
from typing import Any

from .market_snapshot import num, ts
from .market_calendar import CHICAGO, cme_gc_status, is_holiday_closed


MAX_SOURCE_AGE_SECONDS = 900
MAX_FUTURE_SKEW_SECONDS = 30
# OI/settlement data follows a session cadence, not the 15-minute scrape cadence.
# Three days tolerate weekends while still failing closed on a frozen source.
try:
    MAX_QUIKSTRIKE_SOURCE_AGE_SECONDS = max(900, int(os.environ.get("QUIKSTRIKE_MAX_SOURCE_AGE_SECONDS", "259200")))
except (TypeError, ValueError):
    MAX_QUIKSTRIKE_SOURCE_AGE_SECONDS = 259200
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



def _latest_completed_eod_trade_date(as_of: Any) -> str | None:
    """Latest completed CME GC settlement trade date, with a publication grace buffer.

    GC active-month settlement is determined in the 13:29-13:30 ET window
    (12:29-12:30 Chicago). QuikStrike publication latency is not documented,
    so require a configurable 60-minute buffer before treating the same
    Chicago date as the latest expected EOD record. The trade-day probe remains
    at 12:30 so shortened sessions (for example Dec 24) remain valid.
    """
    observed = ts(as_of)
    if observed is None:
        return None
    local = observed.astimezone(CHICAGO)
    try:
        grace_minutes = max(0, min(240, int(os.environ.get("QUIKSTRIKE_EOD_PUBLICATION_GRACE_MINUTES", "60"))))
    except (TypeError, ValueError):
        grace_minutes = 60
    settlement_cutoff = (12 * 60) + 30 + grace_minutes
    minute = local.hour * 60 + local.minute
    candidate = local.date() if minute >= settlement_cutoff else local.date() - timedelta(days=1)
    for _ in range(15):
        if candidate.weekday() < 5:
            probe = datetime.combine(candidate, datetime.min.time()).replace(tzinfo=CHICAGO) + timedelta(hours=12, minutes=30)
            if not is_holiday_closed(probe) and cme_gc_status(probe) == "OPEN":
                return candidate.isoformat()
        candidate -= timedelta(days=1)
    return None


def _eod_trade_date_status(source_trade_date: Any, as_of: Any) -> tuple[str, str | None]:
    """Validate the published EOD date against the latest completed CME date."""
    try:
        source_date = date.fromisoformat(str(source_trade_date))
    except (TypeError, ValueError):
        return "INVALID", _latest_completed_eod_trade_date(as_of)
    expected = _latest_completed_eod_trade_date(as_of)
    if expected is None:
        return "UNKNOWN", None
    expected_date = date.fromisoformat(expected)
    if source_date > expected_date:
        return "INVALID", expected
    if source_date < expected_date:
        return "STALE", expected
    return "LIVE", expected

def _content_heartbeat(current: dict[str, Any], history: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Compare the current OI payload fingerprint with persisted hourly samples.

    Equal payloads are diagnostic only: settlement/OI can legitimately remain
    unchanged within a session, so content equality alone never blocks a trade.
    """
    fingerprint = str(current.get("content_fingerprint") or "")
    captured = ts(current.get("captured_at")) or now
    previous = []
    for label in ("hour_ago", "two_hours_ago"):
        record = (history or {}).get(label)
        if not isinstance(record, dict):
            continue
        previous_raw = record.get("raw_series") or {}
        if not isinstance(previous_raw, dict):
            continue
        prior = previous_raw.get("quikstrike_heartbeat") or {}
        prior_fingerprint = str(prior.get("content_fingerprint") or "")
        prior_captured = ts(prior.get("captured_at") or record.get("captured_at"))
        if prior_fingerprint and prior_captured:
            previous.append({
                "source": label,
                "fingerprint": prior_fingerprint,
                "captured_at": prior_captured,
            })
    if not fingerprint or not previous:
        return {"status": "NO_HISTORY", "previous_samples": len(previous), "unchanged_samples": 0, "unchanged_seconds": None}
    matching = [row for row in previous if row["fingerprint"] == fingerprint]
    if not matching:
        return {"status": "CHANGED", "previous_samples": len(previous), "unchanged_samples": 0, "unchanged_seconds": 0}
    oldest = min(row["captured_at"] for row in matching)
    unchanged_seconds = max(0.0, (captured - oldest).total_seconds())
    return {
        "status": "UNCHANGED",
        "previous_samples": len(previous),
        "unchanged_samples": len(matching),
        "unchanged_seconds": round(unchanged_seconds, 1),
        "oldest_matching_capture": oldest.isoformat(),
    }


def build_data_health(
    parsed: dict[str, Any],
    history: dict[str, Any] | None = None,
    *,
    max_age_seconds: int = MAX_SOURCE_AGE_SECONDS,
    checked_at: Any = None,
) -> dict[str, Any]:
    """Build a point-in-time health contract using one decision authority.

    QuikStrike is the only decision authority. For the Vol2Vol OI view, the
    underlying option data is EOD/final-settlement data, so an explicit CME
    Trade Date is the primary freshness check. A source timestamp is a fallback
    only when no trade date is exposed; capture time is never promoted to a
    source update. Twelve Data Spot/Basis, OHLC, timeframe bars and news keep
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
    heartbeat = raw.get("quikstrike_heartbeat")
    heartbeat_present = isinstance(heartbeat, dict)
    heartbeat_status = str((heartbeat or {}).get("timestamp_status") or "MISSING").upper()
    heartbeat_timestamp = ts((heartbeat or {}).get("source_timestamp"))
    heartbeat_cadence = str((heartbeat or {}).get("data_cadence") or "UNKNOWN").upper()
    source_trade_date = (heartbeat or {}).get("source_trade_date")
    source_trade_date_field = (heartbeat or {}).get("source_trade_date_field")
    expected_trade_date = None
    freshness_basis = "SOURCE_TIMESTAMP"
    if heartbeat_present:
        decision_age_limit = MAX_QUIKSTRIKE_SOURCE_AGE_SECONDS
        if heartbeat_cadence == "EOD_SETTLEMENT" and source_trade_date:
            heartbeat_forced_status, expected_trade_date = _eod_trade_date_status(source_trade_date, now)
            freshness_basis = "CME_EOD_TRADE_DATE"
            # Date-only evidence is a valid EOD freshness anchor when it exactly
            # matches the latest completed CME trade date. Do not manufacture a time.
            decision_timestamp = None
        else:
            decision_timestamp = heartbeat_timestamp
            if heartbeat_status == "VERIFIED" and heartbeat_timestamp is None:
                heartbeat_forced_status = "INVALID"
            elif heartbeat_status in {"MISSING", "UNVERIFIED", "DATE_ONLY"}:
                heartbeat_forced_status = "UNKNOWN"
            elif heartbeat_status != "VERIFIED":
                heartbeat_forced_status = "INVALID"
            else:
                heartbeat_forced_status = None
            if heartbeat_cadence == "EOD_SETTLEMENT":
                freshness_basis = "SOURCE_TIMESTAMP_FALLBACK_NO_TRADE_DATE"
        content_heartbeat = _content_heartbeat(heartbeat, history, now)
    else:
        # Compatibility for pre-instrumentation snapshots and isolated unit callers.
        decision_timestamp = snapshot_time
        decision_age_limit = max_age_seconds
        heartbeat_forced_status = None
        freshness_basis = "LEGACY_CAPTURE_TIME"
        content_heartbeat = {"status": "NOT_INSTRUMENTED", "previous_samples": 0, "unchanged_samples": 0, "unchanged_seconds": None}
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
        if forced in {"INVALID", "MISSING", "UNAVAILABLE", "UNKNOWN"}:
            status = forced
        elif stamp is not None and age is not None and age < -MAX_FUTURE_SKEW_SECONDS:
            status = "INVALID"
        elif stamp is not None and age is not None and age > limit:
            status = "STALE"
        elif forced == "STALE":
            status = "STALE"
        elif forced == "LIVE":
            # The EOD trade-date gate validates cadence, not payload completeness.
            status = "LIVE" if ok else "MISSING"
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

    if heartbeat_present:
        add(
            "QUIKSTRIKE_HEARTBEAT",
            heartbeat_forced_status == "LIVE" or (heartbeat_status == "VERIFIED" and heartbeat_timestamp is not None),
            "QuikStrike",
            heartbeat_timestamp,
            detail={
                "timestamp_status": heartbeat_status,
                "captured_at": heartbeat.get("captured_at"),
                "selected_field": heartbeat.get("selected_timestamp_field"),
                "selected_source": heartbeat.get("selected_timestamp_source"),
                "source_trade_date": source_trade_date,
                "source_trade_date_field": source_trade_date_field,
                "expected_trade_date": expected_trade_date,
                "data_cadence": heartbeat_cadence,
                "freshness_basis": freshness_basis,
                "content_fingerprint": heartbeat.get("content_fingerprint"),
                "content_scope_status": heartbeat.get("content_scope_status"),
                "content_status": content_heartbeat.get("status"),
                "content_unchanged_seconds": content_heartbeat.get("unchanged_seconds"),
                "data_object_id": heartbeat.get("data_object_id"),
                "transport_diagnostics": heartbeat.get("transport_diagnostics") or [],
                "policy": "SOURCE_TIMESTAMP_ONLY_HTTP_HEADERS_ARE_DIAGNOSTIC",
            },
            forced_status=heartbeat_forced_status,
            age_limit_seconds=decision_age_limit,
        )

    # All required decision fields inherit one source-asserted QuikStrike time.
    # Legacy payloads without heartbeat metadata retain the capture-time fallback.
    decision_detail = {
        "authority": "QUIKSTRIKE_DECISION_SNAPSHOT",
        "timestamp_status": heartbeat_status if heartbeat_present else "LEGACY_CAPTURE_TIME",
        "captured_at": snapshot_time.isoformat() if snapshot_time else None,
        "source_timestamp": heartbeat.get("source_timestamp") if heartbeat_present else None,
        "source_trade_date": source_trade_date,
        "expected_trade_date": expected_trade_date,
        "data_cadence": heartbeat_cadence,
        "freshness_basis": freshness_basis,
        "content_fingerprint": (heartbeat or {}).get("content_fingerprint"),
        "content_scope_status": (heartbeat or {}).get("content_scope_status"),
        "content_status": content_heartbeat.get("status"),
    }
    add(
        "FUTURES",
        num(parsed.get("future_price")) is not None,
        "QuikStrike",
        decision_timestamp,
        detail=decision_detail,
        forced_status=heartbeat_forced_status,
        age_limit_seconds=decision_age_limit,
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
        decision_timestamp,
        detail=decision_detail,
        forced_status=heartbeat_forced_status,
        age_limit_seconds=decision_age_limit,
    )

    gex = raw.get("gex") or {}
    add(
        "GEX",
        bool(gex.get("rows")) and num(gex.get("net_gex")) is not None,
        "QuikStrike",
        decision_timestamp,
        detail={**decision_detail, "source_status": gex.get("status")},
        forced_status=heartbeat_forced_status,
        age_limit_seconds=decision_age_limit,
    )
    # IV is useful context but is not allowed to veto a valid Futures/OI/GEX
    # packet by itself.
    add(
        "IV",
        num(parsed.get("vol")) is not None,
        "QuikStrike",
        decision_timestamp,
        detail={**decision_detail, "role": "SUPPLEMENTAL_VOLATILITY_CONTEXT"},
        forced_status=heartbeat_forced_status,
        age_limit_seconds=decision_age_limit,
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
            "timestamp": decision_timestamp.isoformat() if decision_timestamp else None,
            "captured_at": snapshot_time.isoformat() if snapshot_time else None,
            "timestamp_status": heartbeat_status if heartbeat_present else "LEGACY_CAPTURE_TIME",
            "source_timestamp": heartbeat.get("source_timestamp") if heartbeat_present else None,
            "source_trade_date": source_trade_date,
            "source_trade_date_field": source_trade_date_field,
            "expected_trade_date": expected_trade_date,
            "data_cadence": heartbeat_cadence,
            "freshness_basis": freshness_basis,
            "selected_field": (heartbeat or {}).get("selected_timestamp_field"),
            "content_fingerprint": (heartbeat or {}).get("content_fingerprint"),
            "content_scope_status": (heartbeat or {}).get("content_scope_status"),
            "content_status": content_heartbeat.get("status"),
            "content_unchanged_seconds": content_heartbeat.get("unchanged_seconds"),
            "max_age_seconds": decision_age_limit,
        },
        "execution_status": "READY" if execution_ready else "WAIT_PRICE_REFERENCE",
        "execution_sources": list(execution_sources),
        "execution_reasons": execution_reasons,
        "checks": checks,
        "content_heartbeat": content_heartbeat,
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
    "MAX_QUIKSTRIKE_SOURCE_AGE_SECONDS",
]
