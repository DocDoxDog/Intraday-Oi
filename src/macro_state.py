"""Slow Gold macro context from point-in-time-labeled public FRED observations.

This module deliberately supplies context, not intraday trade signals. A macro
regime is eligible for evidence fusion only when its two core transmission
series (10Y TIPS real yield and broad USD) are both fresh and reasonably aligned.
FRED observations can be revised; this live snapshot is not a vintage-safe
historical backtest input.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from math import isfinite
from typing import Any
import os

import requests


SERIES = {
    "nominal_2y": "DGS2",
    "nominal_10y": "DGS10",
    "real_10y": "DFII10",
    "breakeven_10y": "T10YIE",
    "policy_rate": "DFF",
    "broad_usd": "DTWEXBGS",
}
CORE_SERIES = ("real_10y", "broad_usd")
MAX_OBSERVATIONS = 65
MAX_AGE_DAYS = 5
MAX_CORE_ASOF_SPREAD_DAYS = 4
# Yield series are expressed in percentage points; 0.02 = 2 basis points.
# The broad USD threshold is a percentage change, not index points.
DIRECTION_THRESHOLDS = {
    "nominal_2y": 0.02,
    "nominal_10y": 0.02,
    "real_10y": 0.02,
    "breakeven_10y": 0.02,
    "policy_rate": 0.005,
    "broad_usd": 0.10,
}


def _num(value: Any) -> float | None:
    if value in (None, "", ".") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _direction(change: float | None, threshold: float) -> str:
    if change is None:
        return "UNKNOWN"
    if change > threshold:
        return "UP"
    if change < -threshold:
        return "DOWN"
    return "FLAT"


def _clean_observations(rows: Any) -> list[dict[str, Any]]:
    cleaned = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        value = _num(row.get("value"))
        observed = _parse_date(row.get("date") or row.get("observation_date"))
        if value is None or observed is None:
            continue
        cleaned.append({"date": observed.isoformat(), "value": value})
    cleaned.sort(key=lambda item: item["date"])
    # FRED may return duplicate dates in malformed or merged source payloads.
    by_date = {row["date"]: row for row in cleaned}
    return list(by_date.values())[-MAX_OBSERVATIONS:]


def _fetch_series(series: str, api_key: str | None = None) -> dict[str, Any]:
    """Fetch a bounded recent history; prefer explicit FRED API if configured."""
    key = api_key or os.environ.get("FRED_API_KEY", "")
    if not key:
        # Public graph CSV is the no-key fallback. Keep only the recent window.
        response = requests.get(
            f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}",
            timeout=15,
        )
        response.raise_for_status()
        lines = response.text.strip().splitlines()
        rows = []
        for line in lines[1:]:
            parts = line.split(",")
            if len(parts) >= 2:
                rows.append({"date": parts[0], "value": parts[1]})
        observations = _clean_observations(rows)
    else:
        response = requests.get(
            "https://api.stlouisfed.org/fred/series/observations",
            params={
                "series_id": series,
                "file_type": "json",
                "api_key": key,
                "order_by": "observation_date",
                "sort_order": "desc",
                "limit": MAX_OBSERVATIONS,
            },
            timeout=15,
        )
        response.raise_for_status()
        # The API request is descending to bound the response; calculations use
        # chronological order so lag windows are unambiguous.
        observations = _clean_observations(
            list(reversed(response.json().get("observations") or []))
        )

    if len(observations) < 2:
        return {"observations": observations, "latest": None, "previous": None}
    return {
        "observations": observations,
        "latest": observations[-1],
        "previous": observations[-2],
    }


def _series_snapshot(
    name: str,
    series_id: str,
    data: dict[str, Any],
    now_date: date,
) -> dict[str, Any]:
    observations = _clean_observations(data.get("observations"))
    if not observations:
        latest, previous = data.get("latest"), data.get("previous")
        observations = _clean_observations([previous, latest])

    latest = observations[-1] if observations else None
    previous = observations[-2] if len(observations) >= 2 else None
    current_value = latest["value"] if latest else None
    previous_value = previous["value"] if previous else None
    as_of = _parse_date(latest.get("date")) if latest else None
    age_days = (now_date - as_of).days if as_of else None
    freshness = (
        "MISSING" if as_of is None
        else "FRESH" if 0 <= age_days <= MAX_AGE_DAYS
        else "STALE"
    )

    def change_at_lag(lag: int) -> float | None:
        if current_value is None or len(observations) <= lag:
            return None
        base = observations[-(lag + 1)]["value"]
        if name == "broad_usd":
            return ((current_value / base) - 1.0) * 100.0 if base else None
        return current_value - base

    change_5 = change_at_lag(5)
    change_20 = change_at_lag(20)
    threshold_5obs = DIRECTION_THRESHOLDS[name]
    # The longer window needs a proportionally larger noise filter. These are
    # transparent heuristic deadbands, not statistically calibrated cutoffs.
    threshold_20obs = threshold_5obs * 4.0
    return {
        "series_id": series_id,
        "value": current_value,
        "previous": previous_value,
        "as_of": as_of.isoformat() if as_of else None,
        "age_days": age_days,
        "freshness": freshness,
        "observations_count": len(observations),
        "change_5obs": round(change_5, 6) if change_5 is not None else None,
        "change_20obs": round(change_20, 6) if change_20 is not None else None,
        "change_unit": "percent" if name == "broad_usd" else "percentage_points",
        "direction_5obs": _direction(change_5, threshold_5obs),
        "direction_20obs": _direction(change_20, threshold_20obs),
        "direction_threshold_5obs": threshold_5obs,
        "direction_threshold_20obs": threshold_20obs,
    }


def build_macro_state(
    api_key: str | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build a freshness-aware macro regime using comparable recent horizons."""
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    clock = clock.astimezone(timezone.utc)
    state: dict[str, Any] = {
        "version": "macro-state-v2",
        "source": "fred",
        "status": "UNKNOWN",
        "observed_at": clock.isoformat(),
        "as_of": None,
        "series": {},
        "macro_bias": "UNKNOWN",
        "bias_eligible": False,
        "data_quality": {},
        "limitations": [
            "Macro observations are slow explanatory context, not intraday entry signals.",
            "Macro regime requires consistent 5- and 20-observation directions; it is not a calibrated forecast or probability.",
            "FRED observations can be revised; this snapshot is not vintage-safe for historical backtests.",
            "Real-yield and USD changes are contextual transmission proxies; observed gold response still matters.",
        ],
    }
    failures: list[str] = []

    # FRED requests are independent. Fetch concurrently so the additional
    # supporting series do not multiply the bot's worst-case wait time.
    with ThreadPoolExecutor(
        max_workers=min(6, len(SERIES)),
        thread_name_prefix="intraday-oi-fred",
    ) as pool:
        futures = {
            pool.submit(_fetch_series, series_id, api_key): (name, series_id)
            for name, series_id in SERIES.items()
        }
        for future in as_completed(futures):
            name, series_id = futures[future]
            try:
                data = future.result()
                snapshot = _series_snapshot(name, series_id, data, clock.date())
            except Exception as exc:
                failures.append(f"{series_id}:{type(exc).__name__}")
                snapshot = _series_snapshot(name, series_id, {}, clock.date())
            state["series"][name] = snapshot

    dated = [
        _parse_date(item.get("as_of"))
        for item in state["series"].values()
        if item.get("as_of")
    ]
    dated = [item for item in dated if item is not None]
    if dated:
        state["as_of"] = max(item.isoformat() for item in dated)

    core = [state["series"][name] for name in CORE_SERIES]
    core_fresh = all(item["freshness"] == "FRESH" for item in core)
    core_dates = [_parse_date(item.get("as_of")) for item in core]
    core_dates = [item for item in core_dates if item is not None]
    asof_spread = (
        (max(core_dates) - min(core_dates)).days if len(core_dates) == len(CORE_SERIES)
        else None
    )
    aligned = (
        asof_spread is not None
        and asof_spread <= MAX_CORE_ASOF_SPREAD_DAYS
    )
    core_series = {
        name: state["series"][name] for name in CORE_SERIES
    }
    horizon_agreement = {
        name: (
            item["direction_5obs"] == item["direction_20obs"]
            and item["direction_5obs"] != "UNKNOWN"
        )
        for name, item in core_series.items()
    }
    direction_available = all(
        item["direction_5obs"] != "UNKNOWN"
        and item["direction_20obs"] != "UNKNOWN"
        for item in core_series.values()
    )
    bias_eligible = core_fresh and aligned and direction_available

    if bias_eligible:
        # Only call a macro regime directional when the short and slower
        # observation windows agree for both real yields and USD.
        if not all(horizon_agreement.values()):
            state["macro_bias"] = "MIXED"
        else:
            real_direction = core_series["real_10y"]["direction_5obs"]
            usd_direction = core_series["broad_usd"]["direction_5obs"]
            if real_direction == "DOWN" and usd_direction == "DOWN":
                state["macro_bias"] = "GOLD_SUPPORTIVE"
            elif real_direction == "UP" and usd_direction == "UP":
                state["macro_bias"] = "GOLD_HEADWIND"
            elif real_direction == "FLAT" and usd_direction == "FLAT":
                state["macro_bias"] = "NEUTRAL"
            else:
                state["macro_bias"] = "MIXED"

    freshness_values = [item["freshness"] for item in state["series"].values()]
    fresh_count = freshness_values.count("FRESH")
    if fresh_count == 0:
        status = "UNKNOWN"
    elif fresh_count == len(SERIES) and not failures:
        status = "OK"
    else:
        status = "PARTIAL"

    state["status"] = status
    state["bias_eligible"] = bias_eligible
    state["data_quality"] = {
        "series_total": len(SERIES),
        "series_fresh": fresh_count,
        "series_stale": [
            name for name, item in state["series"].items()
            if item["freshness"] == "STALE"
        ],
        "series_missing": [
            name for name, item in state["series"].items()
            if item["freshness"] == "MISSING"
        ],
        "core_series": list(CORE_SERIES),
        "core_fresh": core_fresh,
        "core_asof_spread_days": asof_spread,
        "core_aligned": aligned,
        "core_horizon_agreement": horizon_agreement,
        "bias_eligible": bias_eligible,
    }
    state["failures"] = failures
    if not bias_eligible:
        state["limitations"].append(
            "Macro directional label withheld: core real-yield/USD evidence is stale, missing, "
            "insufficient for both 5- and 20-observation windows, or not time-aligned."
        )
    return state


__all__ = ["build_macro_state"]
