"""GC/Gold options GEX calculation from source OI/IV rows.

Missing OI is UNKNOWN, never silently converted to zero.
"""
from __future__ import annotations

import math
from typing import Any

GC_CONTRACT_MULTIPLIER = 100.0


def _num(v: Any) -> float | None:
    try:
        number = None if v is None else float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number is None or math.isfinite(number) else None


def _crossing_level(rows: list[dict[str, Any]], key: str) -> float | None:
    prev = None
    for row in rows:
        value = _num(row.get(key))
        strike = _num(row.get("strike"))
        if value is None or strike is None:
            continue
        if prev is not None:
            previous_strike, previous_value = prev
            if previous_value == 0:
                return previous_strike
            if (previous_value < 0 <= value) or (previous_value > 0 >= value):
                if value == previous_value:
                    return strike
                return previous_strike + (strike - previous_strike) * (-previous_value) / (value - previous_value)
        prev = (strike, value)
    return None


def black76_gamma(F: float, strike: float, iv_percent: float | None, dte_days: float) -> float | None:
    if iv_percent is None or not all(map(math.isfinite, (F, strike, iv_percent, dte_days))):
        return None
    if F <= 0 or strike <= 0 or dte_days <= 0:
        return None
    sigma = iv_percent / 100.0
    T = dte_days / 365.0
    if sigma <= 0:
        return None
    d1 = (math.log(F / strike) + 0.5 * sigma * sigma * T) / (sigma * math.sqrt(T))
    return math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) / (F * sigma * math.sqrt(T))



def _gamma_flip_from_iv_surface(
    rows: list[dict[str, Any]],
    future_price: float,
    dte_days: float | None,
    multiplier: float,
    *,
    min_rows: int = 5,
    min_coverage: float = 0.80,
    grid_points: int = 201,
) -> dict[str, Any]:
    """Revalue aggregate signed gamma over hypothetical futures prices.

    A strike-ordered cumulative GEX crossing is not a gamma flip. This method
    recomputes Black-76 gamma from the observed IV surface at each hypothetical
    futures price and applies the same modeled dealer inventory sign convention
    as calculate_gex. The dealer-sign convention remains an assumption.
    """
    dte = _num(dte_days)
    if dte is None or dte <= 0:
        return {
            "status": "UNAVAILABLE",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "DTE_MISSING_OR_INVALID",
            "surface_rows": 0,
            "total_rows": len(rows),
            "coverage": 0.0,
            "crossings": [],
        }

    surface: list[tuple[float, float, float, float]] = []
    for row in rows:
        strike = _num(row.get("strike"))
        iv = _num(row.get("vol"))
        call_oi = _num(row.get("oiCall"))
        put_oi = _num(row.get("oiPut"))
        if (
            strike is None or strike <= 0
            or iv is None or iv <= 0
            or call_oi is None or put_oi is None
            or call_oi < 0 or put_oi < 0
        ):
            continue
        surface.append((strike, iv, call_oi, put_oi))

    coverage = len(surface) / len(rows) if rows else 0.0
    if len(surface) < min_rows or coverage < min_coverage:
        return {
            "status": "INSUFFICIENT_COVERAGE",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "IV_AND_BOTH_OI_SIDES_REQUIRED",
            "surface_rows": len(surface),
            "total_rows": len(rows),
            "coverage": coverage,
            "crossings": [],
        }

    low = max(0.01, min(min(item[0] for item in surface), future_price) * 0.85)
    high = max(max(item[0] for item in surface), future_price) * 1.15
    if not math.isfinite(low) or not math.isfinite(high) or high <= low:
        return {
            "status": "UNAVAILABLE",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "INVALID_PRICE_GRID",
            "surface_rows": len(surface),
            "total_rows": len(rows),
            "coverage": coverage,
            "crossings": [],
        }

    def aggregate_at(underlying: float) -> float | None:
        total = 0.0
        for strike, iv, call_oi, put_oi in surface:
            gamma = black76_gamma(underlying, strike, iv, dte)
            if gamma is None:
                return None
            total += gamma * (call_oi - put_oi) * multiplier * (underlying ** 2) * 0.01
        return total if math.isfinite(total) else None

    points = max(21, int(grid_points))
    grid = [
        low + (high - low) * index / (points - 1)
        for index in range(points)
    ]
    values = [(price, aggregate_at(price)) for price in grid]
    if any(value is None for _, value in values):
        return {
            "status": "UNAVAILABLE",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "GAMMA_REVALUATION_FAILED",
            "surface_rows": len(surface),
            "total_rows": len(rows),
            "coverage": coverage,
            "crossings": [],
        }

    crossings: list[float] = []
    for (left_price, left_value), (right_price, right_value) in zip(values, values[1:]):
        assert left_value is not None and right_value is not None
        if left_value == 0:
            crossings.append(left_price)
        elif (left_value < 0 <= right_value) or (left_value > 0 >= right_value):
            if right_value == left_value:
                crossings.append(right_price)
            else:
                root = left_price + (right_price - left_price) * (-left_value) / (right_value - left_value)
                crossings.append(root)

    crossings = sorted({round(value, 6) for value in crossings})
    if not crossings:
        return {
            "status": "NO_CROSSING",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "NO_AGGREGATE_SIGN_CHANGE_IN_SEARCH_RANGE",
            "surface_rows": len(surface),
            "total_rows": len(rows),
            "coverage": coverage,
            "search_range": [low, high],
            "grid_points": points,
            "crossings": [],
        }

    level = min(crossings, key=lambda value: (abs(value - future_price), value))
    return {
        "status": "VALID",
        "level": level,
        "method": "BLACK76_IV_SURFACE_GRID",
        "reason": None,
        "surface_rows": len(surface),
        "total_rows": len(rows),
        "coverage": coverage,
        "search_range": [low, high],
        "grid_points": points,
        "crossings": crossings,
        "selected_root_distance": abs(level - future_price),
        "assumption": "dealer_call_positive_put_negative",
        "limitations": [
            "Dealer inventory sign is modeled, not observed.",
            "IV is held constant by strike across hypothetical underlying prices.",
            "A sparse or stale surface can make the zero crossing unstable.",
        ],
    }

def calculate_gex(
    rows: list[dict[str, Any]],
    future_price: float,
    dte_days: float | None = None,
    multiplier: float = GC_CONTRACT_MULTIPLIER,
) -> dict[str, Any]:
    F = _num(future_price)
    if F is None or F <= 0:
        return {"status": "unavailable", "reason": "future_price_missing", "rows": []}

    out = []
    for raw in rows:
        strike = _num(raw.get("strike"))
        gamma = _num(raw.get("gamma"))
        source = "quikstrike"
        if gamma is None and strike is not None:
            iv = _num(raw.get("vol"))
            dte = _num(dte_days)
            if iv is not None and dte is not None:
                gamma = black76_gamma(F, strike, iv, dte)
                source = "black76_from_iv"

        if strike is None or gamma is None:
            continue

        call_oi = _num(raw.get("oiCall"))
        put_oi = _num(raw.get("oiPut"))
        scale = multiplier * (F**2) * 0.01

        call_gex = gamma * call_oi * scale if call_oi is not None else None
        put_gex = -gamma * put_oi * scale if put_oi is not None else None
        net_gex = call_gex + put_gex if call_gex is not None and put_gex is not None else None

        item = dict(raw)
        item.update({
            "call_gex": call_gex,
            "put_gex": put_gex,
            "net_gex": net_gex,
            "gamma": gamma,
            "gex_multiplier": multiplier,
            "gamma_source": source,
            "gamma_math_sign": "positive",
            "inventory_sign_assumption": "dealer_call_positive_put_negative",
            "evidence_class": "DERIVED",
        })
        out.append(item)

    out.sort(key=lambda r: r["strike"])
    cumulative = 0.0
    for row in out:
        net = _num(row.get("net_gex"))
        if net is None:
            row["cumulative_gex"] = None
        else:
            cumulative += net
            row["cumulative_gex"] = cumulative

    net_values = [_num(row.get("net_gex")) for row in out if _num(row.get("net_gex")) is not None]
    call_values = [_num(row.get("call_gex")) for row in out if _num(row.get("call_gex")) is not None]
    put_values = [_num(row.get("put_gex")) for row in out if _num(row.get("put_gex")) is not None]

    net = sum(net_values) if net_values else None
    call_total = sum(call_values) if call_values else None
    put_total = sum(put_values) if put_values else None
    # Coverage is measured against every input strike row, not only the rows
    # that survived parsing. Partial sums must never be presented as whole-chain
    # dealer exposure. A side or net aggregate is withheld below 80% coverage.
    total_input_rows = len(rows)
    call_rows = [row for row in out if _num(row.get("call_gex")) is not None]
    put_rows = [row for row in out if _num(row.get("put_gex")) is not None]
    net_rows = [row for row in out if _num(row.get("net_gex")) is not None]

    def coverage_count(items: list[dict[str, Any]]) -> float:
        return len(items) / total_input_rows if total_input_rows else 0.0

    call_coverage = coverage_count(call_rows)
    put_coverage = coverage_count(put_rows)
    net_coverage = coverage_count(net_rows)
    min_coverage = 0.80
    call_valid = bool(call_rows) and call_coverage >= min_coverage
    put_valid = bool(put_rows) and put_coverage >= min_coverage
    net_valid = bool(net_rows) and net_coverage >= min_coverage

    # Revalue flip from all source rows so missing/skipped strikes reduce the
    # surface coverage denominator rather than disappearing from the audit.
    flip_result = _gamma_flip_from_iv_surface(
        rows,
        F,
        dte_days,
        multiplier,
    )

    return {
        "status": "ok" if out else "unavailable",
        "coverage_status": (
            "VALID" if call_valid and put_valid and net_valid
            else "PARTIAL" if call_rows or put_rows or net_rows
            else "UNKNOWN"
        ),
        "coverage": {
            "input_rows": total_input_rows,
            "gamma_rows": len(out),
            "call_rows": len(call_rows),
            "put_rows": len(put_rows),
            "net_rows": len(net_rows),
            "call_pct": call_coverage,
            "put_pct": put_coverage,
            "net_pct": net_coverage,
            "minimum_pct": min_coverage,
        },
        "underlying": "GC",
        "future_price": F,
        "contract_multiplier": multiplier,
        "gex_unit": "USD per 1% underlying move",
        "convention": "dealer_call_positive_put_negative",
        "convention_version": "gex-v2",
        "inventory_assumption": {
            "call": "positive",
            "put": "negative",
            "statement": "modeled dealer-sign convention; not observed dealer inventory",
        },
        "model_version": "black76-gc-v1",
        "source": "quikstrike",
        "evidence_class": "DERIVED",
        "model_assumption_class": "MODEL_ASSUMPTION",
        "net_gex": net if net_valid else None,
        "net_gex_status": "VALID" if net_valid else "PARTIAL" if net_rows else "UNKNOWN",
        "call_gex_total": call_total if call_valid else None,
        "call_gex_status": "VALID" if call_valid else "PARTIAL" if call_rows else "UNKNOWN",
        "put_gex_total": put_total if put_valid else None,
        "put_gex_status": "VALID" if put_valid else "PARTIAL" if put_rows else "UNKNOWN",
        "call_wall": max(call_rows, key=lambda row: row["call_gex"])["strike"] if call_valid else None,
        "put_wall": min(put_rows, key=lambda row: row["put_gex"])["strike"] if put_valid else None,
        "max_abs_gex_strike": max(net_rows, key=lambda row: abs(row["net_gex"]))["strike"] if net_valid else None,
        # Only expose Gamma Flip when a sufficiently covered IV surface has
        # an aggregate signed-GEX zero crossing under hypothetical repricing.
        "gamma_flip": (
            flip_result.get("level")
            if flip_result.get("status") == "VALID"
            else None
        ),
        "gamma_flip_status": flip_result.get("status"),
        "gamma_flip_method": flip_result.get("method"),
        "gamma_flip_coverage": flip_result.get("coverage"),
        "gamma_flip_details": flip_result,
        # Keep the old cumulative-by-strike crossing only as a diagnostic;
        # it is not the market's gamma-flip price.
        "cumulative_gex_zero_crossing_strike": _crossing_level(net_rows, "cumulative_gex"),
        "positive_gamma": net > 0 if net_valid and net is not None else None,
        "source_gamma_count": sum(row["gamma_source"] == "quikstrike" for row in out),
        "derived_gamma_count": sum(row["gamma_source"] == "black76_from_iv" for row in out),
        "rows": out,
    }


def enrich_raw_series(raw_series: dict[str, Any], future_price: float) -> dict[str, Any]:
    result = calculate_gex(
        raw_series.get("strike_rows") or [],
        future_price,
        raw_series.get("dte"),
    )
    raw_series["gex"] = result
    if result.get("status") == "ok":
        by = {row["strike"]: row for row in result["rows"]}
        for row in raw_series.get("strike_rows") or []:
            match = by.get(row.get("strike"))
            if match:
                row.update({
                    "call_gex": match["call_gex"],
                    "put_gex": match["put_gex"],
                    "net_gex": match["net_gex"],
                    "cumulative_gex": match["cumulative_gex"],
                    "gamma_source": match["gamma_source"],
                })
    return raw_series
