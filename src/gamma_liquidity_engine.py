"""Auditable Gamma × Auction × Liquidity confluence.

This module locates overlapping evidence domains. It never votes for a trade
side, creates an order level, or equates modeled GEX with dealer inventory.
Options levels are compared with XAU/USD only when the upstream price-basis
alignment flag is explicitly true.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _dt(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _level(name: str, price: Any, domain: str, family: str) -> dict[str, Any] | None:
    number = _n(price)
    if number is None or number <= 0:
        return None
    return {"name": name, "price": number, "domain": domain, "family": family}


def _cluster_levels(levels: list[dict[str, Any]], tolerance: float) -> list[dict[str, Any]]:
    ordered = sorted(levels, key=lambda item: item["price"])
    clusters: list[list[dict[str, Any]]] = []
    for level in ordered:
        if not clusters or level["price"] - clusters[-1][0]["price"] > tolerance:
            clusters.append([level])
        else:
            clusters[-1].append(level)

    result = []
    for cluster in clusters:
        domains = sorted({item["domain"] for item in cluster})
        if len(domains) < 2:
            continue
        prices = [item["price"] for item in cluster]
        result.append({
            "low": round(min(prices), 5),
            "high": round(max(prices), 5),
            "mid": round(sum(prices) / len(prices), 5),
            "spread": round(max(prices) - min(prices), 5),
            "domain_count": len(domains),
            "domains": domains,
            "levels": [
                {"name": item["name"], "price": round(item["price"], 5),
                 "domain": item["domain"], "family": item["family"]}
                for item in cluster
            ],
            "interpretation": "PRICE_LEVEL_CONFLUENCE_NOT_DIRECTIONAL_SIGNAL",
        })
    return sorted(result, key=lambda item: (-item["domain_count"], item["spread"], item["mid"]))


def build_gamma_liquidity_context(
    state: dict[str, Any],
    *,
    max_price_age_seconds: float = 180.0,
    atr_multiple: float = 0.15,
    min_tolerance: float = 0.5,
    max_tolerance: float = 3.0,
) -> dict[str, Any]:
    """Build proximity clusters from one fresh XAU/USD price coordinate."""
    price_state = state.get("price") or {}
    price = _n(price_state.get("cfd") or price_state.get("market"))
    source = str(price_state.get("source") or "").strip().lower()
    observed = _dt(state.get("observed_at") or state.get("captured_at"))
    price_time = _dt(price_state.get("timestamp"))
    if price is None or source != "twelve_data" or observed is None or price_time is None:
        return {
            "version": "gamma-liquidity-v1", "status": "UNAVAILABLE",
            "reason": "CANONICAL_TWELVE_DATA_PRICE_TIMESTAMP_REQUIRED",
            "options_comparable": False, "clusters": [], "levels": [],
        }

    age = max(0.0, (observed - price_time).total_seconds())
    if age > max_price_age_seconds:
        return {
            "version": "gamma-liquidity-v1", "status": "STALE",
            "reason": "CANONICAL_PRICE_EXCEEDS_FRESHNESS_LIMIT",
            "price_age_seconds": round(age, 2),
            "options_comparable": False, "clusters": [], "levels": [],
        }

    technical = state.get("technical") or {}
    atr = _n((technical.get("m15") or {}).get("atr14"))
    tolerance = min(max_tolerance, max(min_tolerance, (atr or 0.0) * atr_multiple))

    levels: list[dict[str, Any]] = []
    auction = (state.get("auction") or {}).get("intraday_tpo") or {}
    if str(auction.get("status") or "").upper() == "VALID":
        for key, label in (("poc", "TPO POC"), ("vah", "TPO VAH"), ("val", "TPO VAL")):
            row = _level(label, auction.get(key), "AUCTION", "TPO")
            if row:
                levels.append(row)

    liquidity = state.get("liquidity") or {}
    for group_name, group in (
        ("INTERNAL", liquidity.get("internal") or {}),
        ("EXTERNAL", liquidity.get("external") or {}),
    ):
        for side, key in (("HIGH", "highs"), ("LOW", "lows")):
            for index, value in enumerate(group.get(key) or []):
                row = _level(
                    f"{group_name} {side} {index + 1}", value, "LIQUIDITY", group_name
                )
                if row:
                    levels.append(row)

    for key, label in (
        ("support_current", "CURRENT SUPPORT"),
        ("resistance_current", "CURRENT RESISTANCE"),
    ):
        row = _level(label, (state.get("levels") or {}).get(key), "PRICE_STRUCTURE", "STRUCTURE")
        if row:
            levels.append(row)

    conversion = state.get("price_conversion") or {}
    options_aligned = (
        state.get("options_price_basis_aligned") is True
        or conversion.get("basis_aligned") is True
    )
    gamma = state.get("gamma") or {}
    if options_aligned:
        for key, label in (
            ("gamma_flip", "GAMMA FLIP"),
            ("put_wall", "PUT WALL"),
            ("call_wall", "CALL WALL"),
        ):
            row = _level(label, gamma.get(key), "OPTIONS", "GAMMA_OI")
            if row:
                levels.append(row)

    # De-duplicate exact same family/level pairs before grouping so repeated
    # fields cannot inflate the number of independent evidence domains.
    deduped: dict[tuple[str, str, float], dict[str, Any]] = {}
    for item in levels:
        deduped[(item["domain"], item["name"], round(item["price"], 5))] = item
    levels = list(deduped.values())
    clusters = _cluster_levels(levels, tolerance)

    for cluster in clusters:
        cluster["distance_from_spot"] = round(cluster["mid"] - price, 5)
        cluster["location"] = (
            "ABOVE_SPOT" if cluster["mid"] > price
            else "BELOW_SPOT" if cluster["mid"] < price
            else "AT_SPOT"
        )

    gex = _n(gamma.get("net_gex"))
    gex_context = (
        "NEGATIVE_NET_GEX_ESTIMATE" if gex is not None and gex < 0
        else "POSITIVE_NET_GEX_ESTIMATE" if gex is not None and gex > 0
        else "NEAR_ZERO_OR_UNKNOWN"
    )
    return {
        "version": "gamma-liquidity-v1",
        "status": "VALID",
        "price": price,
        "price_source": "TWELVE_DATA_XAU_USD",
        "price_age_seconds": round(age, 2),
        "options_comparable": options_aligned,
        "options_exclusion_reason": None if options_aligned else "OPTIONS_STRIKE_BASIS_NOT_VALIDATED",
        "net_gex_context": gex_context,
        "atr14_m15": atr,
        "cluster_tolerance_points": round(tolerance, 5),
        "levels": sorted(levels, key=lambda item: item["price"]),
        "clusters": clusters,
        "strongest_cluster": clusters[0] if clusters else None,
        "rules": [
            "Confluence is proximity across evidence domains, not a probability or trade direction.",
            "GEX is a model estimate and does not reveal actual dealer inventory.",
            "Options levels are omitted unless the upstream basis alignment flag is explicitly true.",
            "Confluence never creates or authorizes an entry, stop, or target.",
        ],
    }


__all__ = ["build_gamma_liquidity_context"]
