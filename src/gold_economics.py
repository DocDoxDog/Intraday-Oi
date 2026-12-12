"""Validated, slow-horizon gold physical supply/demand context.

The engine consumes normalized, source-attributed metrics. It does not scrape or
invent physical-market data, and it deliberately does not convert quarterly
tonnage into an intraday directional score.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from math import isfinite
from typing import Any


DEMAND_METRICS = (
    "central_bank_net_purchases_tonnes",
    "gold_etf_demand_tonnes",
    "gold_etf_net_flows_tonnes",  # legacy field; do not confuse with USD fund flows
    "gold_etf_holdings_tonnes",
    "jewellery_demand_tonnes",
    "jewellery_consumption_tonnes",
    "bar_coin_demand_tonnes",
    "technology_demand_tonnes",
    "otc_investment_demand_tonnes",
)
SUPPLY_METRICS = (
    "mine_production_tonnes",
    "recycling_tonnes",
    "producer_hedging_tonnes",
)
METRIC_MAX_AGE_DAYS = {
    "gold_etf_demand_tonnes": 180,
    "gold_etf_net_flows_tonnes": 45,
    "gold_etf_holdings_tonnes": 45,
    "central_bank_net_purchases_tonnes": 180,
    "jewellery_demand_tonnes": 180,
    "jewellery_consumption_tonnes": 180,
    "bar_coin_demand_tonnes": 180,
    "technology_demand_tonnes": 180,
    "otc_investment_demand_tonnes": 180,
    "mine_production_tonnes": 180,
    "recycling_tonnes": 180,
    "producer_hedging_tonnes": 180,
}


def _value(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _as_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def build_gold_market_economics_context(
    parsed: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate slow gold supply/demand records; return UNKNOWN when not ingested."""
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    today = clock.astimezone(timezone.utc).date()

    raw = parsed.get("raw_series") or {}
    source_packet = (
        raw.get("gold_market_economics")
        or raw.get("gold_economics")
        or {}
    )
    source_metrics = source_packet.get("metrics") or {}
    metrics: dict[str, Any] = {}
    invalid: list[str] = []
    stale: list[str] = []

    for name in (*DEMAND_METRICS, *SUPPLY_METRICS):
        record = source_metrics.get(name)
        if record is None:
            continue
        if not isinstance(record, dict):
            invalid.append(name)
            continue

        value = _value(record.get("value"))
        as_of = _as_date(record.get("as_of"))
        source = str(record.get("source") or "").strip()
        unit = str(record.get("unit") or "").strip().lower()
        if value is None or as_of is None or not source or unit not in {"tonne", "tonnes", "metric_tonne", "metric_tonnes", "metric tonne", "metric tonnes"}:
            invalid.append(name)
            continue

        age_days = (today - as_of).days
        if age_days < 0:
            invalid.append(name)
            continue
        max_age = METRIC_MAX_AGE_DAYS[name]
        freshness = "FRESH" if 0 <= age_days <= max_age else "STALE"
        if freshness == "STALE":
            stale.append(name)
        metrics[name] = {
            "value": value,
            "unit": "tonnes",
            "as_of": as_of.isoformat(),
            "age_days": age_days,
            "max_age_days": max_age,
            "freshness": freshness,
            "source": source,
            "source_url": record.get("source_url"),
            "source_api_url": record.get("source_api_url"),
            "period": record.get("period"),
            "published_at": record.get("published_at"),
            "page_modified_at": record.get("page_modified_at"),
            "source_api_response_time": record.get("source_api_response_time"),
            "retrieved_at": record.get("retrieved_at"),
            "definition": record.get("definition"),
            "historical_methodology": record.get("historical_methodology"),
            "data_coverage": record.get("data_coverage"),
            "revision_policy": record.get("revision_policy"),
            "usable": freshness == "FRESH",
        }

    demand_available = [
        name for name in DEMAND_METRICS
        if (metrics.get(name) or {}).get("usable") is True
    ]
    supply_available = [
        name for name in SUPPLY_METRICS
        if (metrics.get(name) or {}).get("usable") is True
    ]
    any_available = bool(demand_available or supply_available)
    both_sides = bool(demand_available and supply_available)

    usable_records = [item for item in metrics.values() if item["usable"]]
    declared_periods = {item.get("period") for item in usable_records if item.get("period")}
    has_unlabelled_period = any(not item.get("period") for item in usable_records)
    period_consistent = len(declared_periods) <= 1 and not (declared_periods and has_unlabelled_period)
    source_status = str(source_packet.get("status") or "").upper()
    source_eligible = source_status in {"", "AVAILABLE"}
    status = (
        "AVAILABLE"
        if both_sides and period_consistent and source_eligible
        else "PARTIAL" if any_available else "UNKNOWN"
    )
    as_of_values = [
        item["as_of"] for item in metrics.values() if item["usable"]
    ]
    return {
        "version": "gold-market-economics-v1",
        "status": status,
        "horizon": "STRUCTURAL_SLOW_CONTEXT",
        "as_of": max(as_of_values) if as_of_values else None,
        "period": next(iter(declared_periods)) if len(declared_periods) == 1 and period_consistent else None,
        "period_consistent": period_consistent,
        "source_status": source_status or "UNKNOWN",
        "source": source_packet.get("source"),
        "dataset": source_packet.get("dataset"),
        "snapshot_id": source_packet.get("snapshot_id"),
        "snapshot_complete": source_packet.get("snapshot_complete"),
        "snapshot_observation_count": source_packet.get("snapshot_observation_count"),
        "published_at": source_packet.get("published_at"),
        "page_modified_at": source_packet.get("page_modified_at"),
        "page_data_as_of": source_packet.get("page_data_as_of"),
        "source_api_response_time": source_packet.get("source_api_response_time"),
        "retrieved_at": source_packet.get("retrieved_at"),
        "metrics": metrics,
        "missing_metrics": source_packet.get("missing_metrics") or [],
        "coverage": {
            "demand_available": demand_available,
            "supply_available": supply_available,
            "demand_coverage": len(demand_available),
            "supply_coverage": len(supply_available),
        },
        "invalid_metrics": invalid,
        "stale_metrics": stale,
        "directional_signal": "NONE",
        "limitations": [
            "Tonnage records describe slow physical-market conditions, not intraday futures order flow.",
            "Demand and supply components must retain their source, as-of date and units.",
            "Quarterly and monthly releases must not be treated as real-time observations.",
            "WGC ETF demand in tonnes is the change in physical holdings; it is not USD fund flow.",
            "OTC investment demand and separate ETF holdings are UNKNOWN unless a separately authorized source is ingested.",
            "A cross-period mixture is PARTIAL and cannot support a same-period demand/supply comparison.",
            "No net supply-demand balance is calculated from incomplete or mixed-period components.",
            "CFTC COT is futures positioning, not physical gold demand or supply.",
        ],
    }


__all__ = ["build_gold_market_economics_context"]
