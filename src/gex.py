"""GC/Gold options GEX calculation from source OI/IV rows.

Missing OI is UNKNOWN, never silently converted to zero.
"""
from __future__ import annotations

import math
from typing import Any

GC_CONTRACT_MULTIPLIER = 100.0


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        number = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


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


def valid_iv_for_black76(iv_percent: float | None) -> bool:
    """Shared IV validity rule for both Black-76 pricing and surface coverage."""
    iv = _num(iv_percent)
    return iv is not None and 1e-6 < iv <= 500.0


def black76_gamma(F: float, strike: float, iv_percent: float | None, dte_days: float) -> float | None:
    if not valid_iv_for_black76(iv_percent):
        return None
    if not all(map(math.isfinite, (F, strike, float(iv_percent), dte_days))):
        return None
    if F <= 0 or strike <= 0 or dte_days <= 0:
        return None
    sigma = float(iv_percent) / 100.0
    T = dte_days / 365.0
    if not math.isfinite(sigma) or not math.isfinite(T) or T <= 0:
        return None
    try:
        root_t = math.sqrt(T)
        denominator = sigma * root_t
        ratio = F / strike
        if (
            not math.isfinite(root_t)
            or not math.isfinite(denominator)
            or denominator <= 0
            or not math.isfinite(ratio)
            or ratio <= 0
        ):
            return None
        d1 = (math.log(ratio) + 0.5 * sigma * sigma * T) / denominator
        gamma = math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) / (F * denominator)
    except (ValueError, OverflowError, ZeroDivisionError):
        return None
    return gamma if math.isfinite(gamma) and gamma >= 0 else None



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
    """Model a GC futures gamma flip from the observed strike IV surface.

    This reprices Black-76 gamma at hypothetical futures prices. The call
    positive / put negative inventory sign remains a model assumption, not an
    observation of dealer inventory. A zero-gamma surface has no unique flip.
    """
    dte = _num(dte_days)
    current = _num(future_price)
    contract_multiplier = _num(multiplier)
    if (
        dte is None or dte <= 0
        or current is None or current <= 0
        or contract_multiplier is None or contract_multiplier <= 0
    ):
        return {
            "status": "UNAVAILABLE",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "DTE_PRICE_OR_MULTIPLIER_INVALID",
            "surface_rows": 0,
            "total_rows": len(rows),
            "coverage": 0.0,
            "duplicate_strikes": [],
            "crossings": [],
        }

    strike_counts: dict[float, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = _num(row.get("strike"))
        if strike is not None and strike > 0:
            strike_counts[strike] = strike_counts.get(strike, 0) + 1
    duplicate_strikes = sorted(
        strike for strike, count in strike_counts.items() if count > 1
    )

    surface: list[tuple[float, float, float, float]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = _num(row.get("strike"))
        iv = _num(row.get("vol"))
        call_oi = _num(row.get("oiCall"))
        put_oi = _num(row.get("oiPut"))
        if (
            strike is None or strike <= 0
            or strike_counts.get(strike, 0) > 1
            or not valid_iv_for_black76(iv)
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
            "duplicate_strikes": duplicate_strikes,
            "crossings": [],
        }

    low = max(0.01, min(min(item[0] for item in surface), current) * 0.85)
    high = max(max(item[0] for item in surface), current) * 1.15
    if not math.isfinite(low) or not math.isfinite(high) or high <= low:
        return {
            "status": "UNAVAILABLE",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "INVALID_PRICE_GRID",
            "surface_rows": len(surface),
            "total_rows": len(rows),
            "coverage": coverage,
            "duplicate_strikes": duplicate_strikes,
            "crossings": [],
        }

    def aggregate_at(underlying: float) -> float | None:
        total = 0.0
        for strike, iv, call_oi, put_oi in surface:
            gamma = black76_gamma(underlying, strike, iv, dte)
            if gamma is None:
                return None
            total += (
                gamma
                * (call_oi - put_oi)
                * contract_multiplier
                * (underlying ** 2)
                * 0.01
            )
        return total if math.isfinite(total) else None

    points = min(1001, max(21, int(grid_points)))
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
            "duplicate_strikes": duplicate_strikes,
            "crossings": [],
        }

    numeric_values = [float(value) for _, value in values if value is not None]
    magnitude = max((abs(value) for value in numeric_values), default=0.0)
    tolerance = max(1e-12, magnitude * 1e-10)
    nonzero_values = [
        (price, float(value))
        for price, value in values
        if value is not None and abs(float(value)) > tolerance
    ]
    if len(nonzero_values) < 2 or magnitude <= tolerance:
        return {
            "status": "NO_CROSSING",
            "level": None,
            "method": "BLACK76_IV_SURFACE_GRID",
            "reason": "NO_UNIQUE_SIGN_CHANGE_ZERO_GAMMA_SURFACE",
            "surface_rows": len(surface),
            "total_rows": len(rows),
            "coverage": coverage,
            "search_range": [low, high],
            "grid_points": points,
            "crossings": [],
            "aggregate_abs_max": magnitude,
            "duplicate_strikes": duplicate_strikes,
        }

    crossings: list[float] = []
    for (left_price, left_value), (right_price, right_value) in zip(
        nonzero_values, nonzero_values[1:]
    ):
        if (left_value < 0 < right_value) or (left_value > 0 > right_value):
            root = (
                left_price
                + (right_price - left_price)
                * (-left_value)
                / (right_value - left_value)
            )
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
            "aggregate_abs_max": magnitude,
            "duplicate_strikes": duplicate_strikes,
        }

    level = min(crossings, key=lambda value: (abs(value - current), value))
    return {
        "status": "VALID",
        "level": level,
        "method": "BLACK76_IV_SURFACE_GRID",
        "reason": None,
        "surface_rows": len(surface),
        "total_rows": len(rows),
        "coverage": coverage,
        "duplicate_strikes": duplicate_strikes,
        "search_range": [low, high],
        "grid_points": points,
        "crossings": crossings,
        "selected_root_distance": abs(level - current),
        "assumption": "dealer_call_positive_put_negative",
        "limitations": [
            "Dealer inventory sign is modeled, not observed.",
            "IV is held constant by strike across hypothetical underlying prices.",
            "A sparse or stale surface can make the zero crossing unstable.",
            "The QuikStrike futures reference is used only within this GC options model, not as canonical XAU/USD spot.",
        ],
    }

def calculate_gex(
    rows: list[dict[str, Any]],
    future_price: float,
    dte_days: float | None = None,
    multiplier: float = GC_CONTRACT_MULTIPLIER,
) -> dict[str, Any]:
    F = _num(future_price)
    contract_multiplier = _num(multiplier)
    if F is None or F <= 0:
        return {"status": "unavailable", "reason": "future_price_missing", "rows": []}
    if contract_multiplier is None or contract_multiplier <= 0:
        return {"status": "unavailable", "reason": "invalid_contract_multiplier", "rows": []}
    if not isinstance(rows, list):
        rows = []

    strike_counts: dict[float, int] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        strike_value = _num(raw.get("strike"))
        if strike_value is not None and strike_value > 0:
            strike_counts[strike_value] = strike_counts.get(strike_value, 0) + 1
    duplicate_strikes = sorted(
        strike for strike, count in strike_counts.items() if count > 1
    )

    out = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        strike = _num(raw.get("strike"))
        if strike is not None and strike_counts.get(strike, 0) > 1:
            continue
        gamma = _num(raw.get("gamma"))
        source = "quikstrike"
        # Gamma cannot be negative. Prefer the validated IV-derived value if
        # the source field is missing or invalid.
        if gamma is None or gamma < 0:
            gamma = None
            iv = _num(raw.get("vol"))
            dte = _num(dte_days)
            if strike is not None and iv is not None and dte is not None:
                gamma = black76_gamma(F, strike, iv, dte)
                source = "black76_from_iv"

        if strike is None or strike <= 0 or gamma is None or gamma < 0:
            continue

        call_oi = _num(raw.get("oiCall"))
        put_oi = _num(raw.get("oiPut"))
        if call_oi is not None and call_oi < 0:
            call_oi = None
        if put_oi is not None and put_oi < 0:
            put_oi = None
        scale = contract_multiplier * (F**2) * 0.01

        call_gex = gamma * call_oi * scale if call_oi is not None else None
        put_gex = -gamma * put_oi * scale if put_oi is not None else None
        net_gex = call_gex + put_gex if call_gex is not None and put_gex is not None else None

        item = dict(raw)
        item.update({
            "call_gex": call_gex,
            "put_gex": put_gex,
            "net_gex": net_gex,
            "gamma": gamma,
            "gex_multiplier": contract_multiplier,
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

    total_input_rows = len(rows)
    call_rows = [row for row in out if _num(row.get("call_gex")) is not None]
    put_rows = [row for row in out if _num(row.get("put_gex")) is not None]
    net_rows = [row for row in out if _num(row.get("net_gex")) is not None]

    def _coverage(items: list[dict[str, Any]]) -> float:
        return len(items) / total_input_rows if total_input_rows else 0.0

    call_coverage = _coverage(call_rows)
    put_coverage = _coverage(put_rows)
    net_coverage = _coverage(net_rows)
    minimum_coverage = 0.80
    call_valid = bool(call_rows) and call_coverage >= minimum_coverage
    put_valid = bool(put_rows) and put_coverage >= minimum_coverage
    net_valid = bool(net_rows) and net_coverage >= minimum_coverage

    flip_result = _gamma_flip_from_iv_surface(
        rows,
        F,
        dte_days,
        contract_multiplier,
    )
    call_wall_rows = [row for row in call_rows if row["call_gex"] > 0]
    put_wall_rows = [row for row in put_rows if row["put_gex"] < 0]
    nonzero_net_rows = [
        row for row in net_rows if abs(row["net_gex"]) > 1e-12
    ]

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
            "call_coverage_ratio": call_coverage,
            "put_coverage_ratio": put_coverage,
            "net_coverage_ratio": net_coverage,
            "minimum_coverage_ratio": minimum_coverage,
            "duplicate_strikes": duplicate_strikes,
        },
        "underlying": "GC",
        "future_price": F,
        "future_price_role": "GC_OPTIONS_CHAIN_REFERENCE_ONLY_NOT_CANONICAL_XAUUSD_SPOT",
        "contract_multiplier": contract_multiplier,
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
        "call_wall": (
            max(call_wall_rows, key=lambda row: row["call_gex"])["strike"]
            if call_valid and call_wall_rows else None
        ),
        "put_wall": (
            min(put_wall_rows, key=lambda row: row["put_gex"])["strike"]
            if put_valid and put_wall_rows else None
        ),
        "max_abs_gex_strike": (
            max(nonzero_net_rows, key=lambda row: abs(row["net_gex"]))["strike"]
            if net_valid and nonzero_net_rows else None
        ),
        "gamma_flip": (
            flip_result.get("level")
            if flip_result.get("status") == "VALID" else None
        ),
        "gamma_flip_status": flip_result.get("status"),
        "gamma_flip_method": flip_result.get("method"),
        "gamma_flip_coverage": flip_result.get("coverage"),
        "gamma_flip_details": flip_result,
        # This is a cumulative exposure crossing along strike, not a price level.
        "cumulative_gex_zero_crossing_strike": _crossing_level(
            net_rows, "cumulative_gex"
        ),
        "positive_gamma": net > 0 if net_valid and net is not None else None,
        "source_gamma_count": sum(
            row["gamma_source"] == "quikstrike" for row in out
        ),
        "derived_gamma_count": sum(
            row["gamma_source"] == "black76_from_iv" for row in out
        ),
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
