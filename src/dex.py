"""Deterministic delta-exposure context for Gold options.

Two views are kept separate:
- aggregate_oi_dex: mechanically summed from published OI and option Delta;
- modeled_dealer_dex: applies the explicit dealer inventory sign convention used
  by the GEX engine (call positive, put negative).

Neither view proves actual dealer inventory or live hedge activity.
"""
from __future__ import annotations

import math
from typing import Any

GC_CONTRACT_MULTIPLIER = 100.0
CONVENTION = "dealer_call_positive_put_negative"
MODEL_VERSION = "dex-gc-v1"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def calculate_dex(
    rows: list[dict[str, Any]],
    future_price: float,
    *,
    multiplier: float = GC_CONTRACT_MULTIPLIER,
) -> dict[str, Any]:
    """Calculate unit and USD delta exposure without fabricating missing Delta."""
    F = _num(future_price)
    if F is None or F <= 0:
        return {
            "status": "unavailable",
            "reason": "future_price_missing",
            "rows": [],
            "source": "quikstrike",
            "model_version": MODEL_VERSION,
        }

    output: list[dict[str, Any]] = []
    aggregate_oi_units_total = 0.0
    modeled_units_total = 0.0
    aggregate_oi_seen = False
    modeled_seen = False

    for raw in rows or []:
        strike = _num(raw.get("strike"))
        call_oi = _num(raw.get("oiCall"))
        put_oi = _num(raw.get("oiPut"))
        call_delta = _num(raw.get("callDelta"))
        put_delta = _num(raw.get("putDelta"))
        if strike is None:
            continue

        call_observed_units = (
            call_oi * call_delta * multiplier
            if call_oi is not None and call_delta is not None
            else None
        )
        put_observed_units = (
            put_oi * put_delta * multiplier
            if put_oi is not None and put_delta is not None
            else None
        )
        observed_units = (
            call_observed_units + put_observed_units
            if call_observed_units is not None and put_observed_units is not None
            else call_observed_units if call_observed_units is not None
            else put_observed_units
            if put_observed_units is not None
            else None
        )

        call_modeled_units = call_observed_units
        put_modeled_units = -put_observed_units if put_observed_units is not None else None
        modeled_units = (
            call_modeled_units + put_modeled_units
            if call_modeled_units is not None and put_modeled_units is not None
            else call_modeled_units if call_modeled_units is not None
            else put_modeled_units
            if put_modeled_units is not None
            else None
        )

        observed_usd = observed_units * F if observed_units is not None else None
        modeled_usd = modeled_units * F if modeled_units is not None else None

        if observed_units is not None:
            aggregate_oi_units_total += observed_units
            aggregate_oi_seen = True
        if modeled_units is not None:
            modeled_units_total += modeled_units
            modeled_seen = True

        output.append({
            "strike": strike,
            "call_delta": call_delta,
            "put_delta": put_delta,
            "call_oi": call_oi,
            "put_oi": put_oi,
            "aggregate_oi_dex_units": observed_units,
            "aggregate_oi_dex_usd": observed_usd,
            "modeled_dealer_dex_units": modeled_units,
            "modeled_dealer_dex_usd": modeled_usd,
        })

    status = "ok" if output and (aggregate_oi_seen or modeled_seen) else "unavailable"
    return {
        "status": status,
        "underlying": "GC",
        "future_price": F,
        "contract_multiplier": multiplier,
        "dex_unit": "underlying units of delta",
        "usd_unit": "USD delta exposure",
        "source": "quikstrike",
        "model_version": MODEL_VERSION,
        "convention": CONVENTION,
        "evidence_class": "DERIVED",
        "inventory_assumption_class": "MODEL_ASSUMPTION",
        "inventory_assumption": {
            "call": "positive",
            "put": "negative",
            "statement": "modeled dealer-sign convention; not observed dealer inventory",
        },
        "aggregate_oi_dex_units": aggregate_oi_units_total if aggregate_oi_seen else None,
        "aggregate_oi_dex_usd": aggregate_oi_units_total * F if aggregate_oi_seen else None,
        "modeled_dealer_dex_units": modeled_units_total if modeled_seen else None,
        "modeled_dealer_dex_usd": modeled_units_total * F if modeled_seen else None,
        "rows": output,
    }


def enrich_raw_series(raw_series: dict[str, Any], future_price: float) -> dict[str, Any]:
    raw_series["dex"] = calculate_dex(
        raw_series.get("strike_rows") or [],
        future_price,
    )
    return raw_series
