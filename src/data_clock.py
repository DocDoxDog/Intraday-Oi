"""Canonical data-clock and provenance helpers."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any

REALTIME = "REALTIME"
INTRADAY_DERIVED = "INTRADAY_DERIVED"
EOD_DELAYED = "EOD_DELAYED"
SLOW_MACRO = "SLOW_MACRO"

def _iso(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)

def entry(name: str, clock: str, source: str, *, observed_at: Any = None,
          as_of: Any = None, status: str = "UNKNOWN",
          freshness_seconds: float | None = None,
          provenance: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "name": name, "clock": clock, "source": source,
        "observed_at": _iso(observed_at), "as_of": _iso(as_of),
        "status": status,
        "freshness_seconds": freshness_seconds,
        "provenance": provenance or {},
    }

def build_data_clock(parsed: dict[str, Any]) -> dict[str, Any]:
    """Expose one Twelve Data market-price clock plus independent options/OHLC clocks."""
    raw = parsed.get("raw_series") or {}
    observed = parsed.get("observed_at") or parsed.get("retrieved_at")
    technical = parsed.get("technical_context") or {}
    delivery_snapshot = parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot") or {}
    source_status = parsed.get("price_source_status") or {}
    price_source = str(delivery_snapshot.get("source") or parsed.get("price_source") or source_status.get("source") or "").lower()
    price_timestamp = delivery_snapshot.get("market_timestamp") or delivery_snapshot.get("timestamp") or parsed.get("price_timestamp") or source_status.get("timestamp")
    price_quality = str(delivery_snapshot.get("quality_status") or source_status.get("status") or "").upper()
    price_value = delivery_snapshot.get("price")
    if price_value is None:
        price_value = parsed.get("market_price", parsed.get("spot_price"))
    price_status = "OK" if price_source in {"twelve_data", "twelvedata"} and price_value is not None and price_timestamp and price_quality not in {"STALE", "INVALID", "UNAVAILABLE"} else "STALE" if price_quality == "STALE" else "UNKNOWN"

    quality = technical.get("data_quality") or {}
    timeframes = quality.get("timeframes") or {}
    required = quality.get("required_timeframes") or timeframes
    ohlc_ok = bool(technical.get("ohlcv")) and str(quality.get("status") or "").upper() not in {"DEGRADED", "UNAVAILABLE"}
    for timeframe in ("h4", "h1", "m15", "m5"):
        item = required.get(timeframe) or timeframes.get(timeframe) or {}
        if not item or str(item.get("status") or "").upper() != "VALID":
            ohlc_ok = False
    latest_ohlc = [item.get("latest") or item.get("as_of") for item in timeframes.values() if isinstance(item, dict)]
    latest_ohlc = [stamp for stamp in latest_ohlc if stamp]
    auction_status = "OK" if (technical.get("auction") or {}).get("status") == "OK" else "UNKNOWN"
    oi_totals = raw.get("totals") or {}
    oi_available = any(oi_totals.get(key) is not None for key in ("open_interest_total", "open_interest_view_total", "oi_change_total"))
    gex = raw.get("gex") or {}
    gex_available = bool(gex.get("rows")) or gex.get("net_gex") is not None
    options_observed = parsed.get("options_observed_at") or observed
    macro_status = "OK" if (raw.get("macro_state") or {}).get("status") == "OK" else "UNKNOWN"
    flow_status = "OK" if (raw.get("order_flow") or {}).get("status") == "OK" else "UNKNOWN"
    reference = (parsed.get("price_conversion") or {}).get("delivery_reference") or {}
    return {
        "version": "data-clock-v2",
        "entries": [
            entry("market_price", REALTIME, "twelve_data", observed_at=price_timestamp or observed, as_of=price_timestamp,
                  status=price_status, freshness_seconds=reference.get("age_seconds"),
                  provenance={
                      "symbol": delivery_snapshot.get("symbol") or parsed.get("price_symbol") or "XAU/USD",
                      "price": price_value, "snapshot_id": delivery_snapshot.get("snapshot_id"),
                      "quality_status": price_quality or "UNKNOWN",
                      "price_role": "SOLE_DECISION_PRICE_NOT_BROKER_EXECUTION_QUOTE",
                  }),
            entry("ohlc", INTRADAY_DERIVED, "twelve_data", observed_at=max(latest_ohlc) if latest_ohlc else observed,
                  as_of=max(latest_ohlc) if latest_ohlc else None, status="OK" if ohlc_ok else "DEGRADED",
                  provenance={
                      "required_timeframes": ["h4", "h1", "m15", "m5"],
                      "timeframes": {key: {"status": (timeframes.get(key) or {}).get("status"), "latest": (timeframes.get(key) or {}).get("latest") or (timeframes.get(key) or {}).get("as_of")} for key in ("h4", "h1", "m30", "m15", "m5", "m1", "d1")},
                  }),
            entry("options_oi", EOD_DELAYED, "quikstrike", observed_at=options_observed, as_of=raw.get("oi_as_of"),
                  status="OK" if oi_available else "UNKNOWN", provenance={"options_positioning_only": True, "oi_is_not_tick_flow": True}),
            entry("options_gex", EOD_DELAYED, "quikstrike", observed_at=options_observed, as_of=raw.get("gex_as_of") or raw.get("oi_as_of"),
                  status="OK" if gex_available else "UNKNOWN", provenance={"options_strike_basis": "NATIVE_OPTIONS_COORDINATE", "spot_overlay": False}),
            entry("order_flow", INTRADAY_DERIVED, str((raw.get("order_flow") or {}).get("source") or "not_provided"),
                  observed_at=(raw.get("order_flow") or {}).get("observed_at"), as_of=(raw.get("order_flow") or {}).get("as_of"), status=flow_status),
            entry("auction_profile", INTRADAY_DERIVED, "twelve_data_ohlcv_bar_proxy",
                  observed_at=(technical.get("auction") or {}).get("observed_at"), status=auction_status,
                  provenance={"mode": (technical.get("auction") or {}).get("mode", "BAR_PROXY")}),
            entry("macro", SLOW_MACRO, str((raw.get("macro_state") or {}).get("source") or "fred"),
                  observed_at=(raw.get("macro_state") or {}).get("observed_at"), as_of=(raw.get("macro_state") or {}).get("as_of"), status=macro_status),
            entry("cot", SLOW_MACRO, "cftc_cot",
                  observed_at=(raw.get("cot_state") or {}).get("observed_at"), as_of=(raw.get("cot_state") or {}).get("as_of"),
                  status="OK" if raw.get("cot_state") else "UNKNOWN"),
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

def apply_data_clock(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.setdefault("raw_series", {})
    state = raw.setdefault("market_state", {})
    clock = build_data_clock(parsed)
    raw["data_clock"] = clock
    state["data_clock"] = clock
    return parsed
