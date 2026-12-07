"""Twelve Data spot enrichment and Futures-to-CFD level conversion."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import requests
from statistics import median

from .price_memory import build_price_memory

API_URL = "https://api.twelvedata.com/time_series"
DEFAULT_SYMBOL = "XAU/USD"
DEFAULT_MAX_AGE_SECONDS = 600


def _parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


class TwelveDataError(RuntimeError):
    pass


def fetch_spot(symbol: str | None = None, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("TWELVEDATA_API_KEY", "")
    if not key:
        raise TwelveDataError("TWELVEDATA_API_KEY ไม่ได้ตั้งค่า")
    params = {
        "symbol": symbol or os.environ.get("TWELVEDATA_SYMBOL", DEFAULT_SYMBOL),
        "interval": "1min",
        "outputsize": 1,
        "timezone": "UTC",
        "apikey": key,
    }
    try:
        response = requests.get(API_URL, params=params, timeout=20)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise TwelveDataError(f"เรียก Twelve Data ไม่สำเร็จ: {exc}") from exc
    if data.get("status") == "error" or data.get("code"):
        raise TwelveDataError(data.get("message") or str(data))
    values = data.get("values") or []
    if not values:
        raise TwelveDataError("Twelve Data ไม่คืนค่า spot")
    latest = values[0]
    try:
        spot = float(latest["close"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TwelveDataError(f"ค่า close จาก Twelve Data ไม่ถูกต้อง: {latest}") from exc

    timestamp_raw = latest.get("datetime")
    timestamp = _parse_timestamp(timestamp_raw)
    if timestamp is None:
        raise TwelveDataError(f"Twelve Data คืน timestamp ไม่ถูกต้อง: {timestamp_raw}")

    now = datetime.now(timezone.utc)
    age_seconds = (now - timestamp).total_seconds()
    max_age = max(30, int(os.environ.get("TWELVEDATA_MAX_AGE_SECONDS", str(DEFAULT_MAX_AGE_SECONDS))))
    if age_seconds < -30:
        raise TwelveDataError(f"Twelve Data timestamp อยู่ในอนาคต {abs(age_seconds):.0f}s")
    if age_seconds > max_age:
        raise TwelveDataError(f"Twelve Data spot stale: age={age_seconds:.0f}s > max={max_age}s")

    return {
        "symbol": params["symbol"],
        "spot_price": spot,
        "timestamp": timestamp.isoformat(),
        "age_seconds": round(max(0.0, age_seconds), 1),
        "max_age_seconds": max_age,
        "interval": "1min",
        "source": "twelve_data",
    }


def _convert(value: Any, diff: float) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value) - diff, 5)
    except (TypeError, ValueError):
        return None


def stabilize_basis(
    observed_basis: float,
    history: list[dict[str, Any]] | None = None,
    *,
    window: int = 15,
    contract: str | None = None,
    max_step: float | None = None,
) -> dict[str, Any]:
    """Stabilize basis without hiding raw noise or chasing stale snapshots.

    The displayed basis is an anchor, not a live tick. A robust median removes
    short-lived timestamp/venue mismatch, while a bounded step prevents CFD
    conversion from jumping several dollars between 15-minute runs.
    """
    raw = float(observed_basis)
    expected_contract = str(contract or "").strip()
    rows = []
    for row in history or []:
        try:
            row_contract = str(row.get("contract") or "").strip()
            if expected_contract and row_contract and row_contract != expected_contract:
                continue
            value = row.get("basis_diff")
            if value is not None:
                rows.append({
                    "basis_diff": float(value),
                    "used_basis": (
                        float(row["used_basis"])
                        if row.get("used_basis") is not None
                        else None
                    ),
                })
        except (TypeError, ValueError, AttributeError):
            continue

    rows = rows[-max(0, int(window) - 1):]
    history_values = [row["basis_diff"] for row in rows]
    sample = history_values + [raw]
    previous_used = next(
        (row["used_basis"] for row in reversed(rows) if row.get("used_basis") is not None),
        None,
    )

    if len(sample) < 3:
        target = raw if previous_used is None else float(median([previous_used, raw]))
        if previous_used is None:
            used = target
            status = "RAW_INSUFFICIENT_HISTORY"
        else:
            step_limit = (
                float(max_step)
                if max_step is not None
                else float(os.environ.get("OI_BASIS_MAX_STEP", "0.25"))
            )
            step = max(0.0, step_limit)
            delta = target - previous_used
            used = previous_used + max(-step, min(step, delta))
            status = "ANCHOR_RAMP"
        return {
            "raw_basis": raw,
            "used_basis": round(used, 5),
            "status": status,
            "method": "anchor_ramp" if previous_used is not None else "none",
            "history_count": len(history_values),
            "median_basis": round(target, 5),
            "previous_used_basis": previous_used,
            "step_limit": round(step, 5) if previous_used is not None else None,
            "step_applied": round(used - previous_used, 5) if previous_used is not None else None,
            "outlier": False,
        }

    med = float(median(sample))
    deviations = [abs(x - med) for x in sample]
    mad = float(median(deviations))
    threshold = max(1.0, 3.0 * mad)
    outlier = abs(raw - med) > threshold

    target = med
    if previous_used is None:
        used = target
        status = "MEDIAN_CLAMP" if outlier else "ROLLING_MEDIAN"
        step_applied = None
        step_limit = None
    else:
        step_limit = (
            float(max_step)
            if max_step is not None
            else float(os.environ.get("OI_BASIS_MAX_STEP", "0.75"))
        )
        step = max(0.0, step_limit)
        try:
            deadband = max(0.0, float(os.environ.get("OI_BASIS_DEADBAND", "0.20")))
        except (TypeError, ValueError):
            deadband = 0.20
        delta = target - previous_used
        if abs(delta) <= deadband:
            step_applied = 0.0
            used = previous_used
            status = "MEDIAN_ANCHORED_HOLD"
        else:
            step_applied = max(-step, min(step, delta))
            used = previous_used + step_applied
            status = "MEDIAN_ANCHORED_CLAMP" if outlier else "MEDIAN_ANCHORED"
    return {
        "raw_basis": raw,
        "used_basis": round(used, 5),
        "status": status,
        "method": f"rolling_median_{len(sample)}_anchored",
        "history_count": len(history_values),
        "median_basis": round(target, 5),
        "previous_used_basis": previous_used,
        "step_limit": round(step_limit, 5) if previous_used is not None else None,
        "step_applied": round(step_applied, 5) if previous_used is not None else None,
        "mad": round(mad, 5),
        "threshold": round(threshold, 5),
        "outlier": outlier,
    }


def enrich_with_basis(
    parsed: dict,
    spot_data: dict,
    basis_history: list[dict[str, Any]] | None = None,
) -> dict:
    """Add spot/basis and CFD equivalents while preserving the raw observation."""
    futures = parsed.get("future_price")
    spot = spot_data.get("spot_price")
    if futures is None or spot is None:
        raise TwelveDataError("ขาด future_price หรือ spot_price สำหรับคำนวณ diff")
    futures = float(futures)
    spot = float(spot)
    raw_diff = round(futures - spot, 5)
    basis_state = stabilize_basis(
        raw_diff,
        basis_history,
        contract=parsed.get("contract"),
    )
    diff = float(basis_state["used_basis"])
    parsed["spot_price"] = spot
    parsed["basis_observed_diff"] = raw_diff
    parsed["basis_diff"] = diff
    cfd_price = round(futures - diff, 5)
    parsed["cfd_price"] = cfd_price
    parsed["price_conversion"] = {
        "formula": "CFD = Futures level - stabilized basis anchor",
        "futures_price": futures,
        "spot_price": spot,
        "raw_diff": raw_diff,
        "diff": diff,
        "basis_anchor": diff,
        "used_diff": diff,
        "basis_filter": basis_state,
        "cfd_price": cfd_price,
        "cfd_source": "futures_minus_stabilized_basis",
        "source": spot_data,
        "source_name": "twelve_data",
        "source_symbol": spot_data.get("symbol") or os.environ.get("TWELVEDATA_SYMBOL", DEFAULT_SYMBOL),
        "source_timestamp": spot_data.get("timestamp"),
        "source_age_seconds": spot_data.get("age_seconds"),
    }

    raw = parsed.get("raw_series")
    if not isinstance(raw, dict):
        return parsed

    rows = raw.get("strike_rows") or []
    for row in rows:
        row["strike_cfd"] = _convert(row.get("strike"), diff)
    for item in raw.get("expected_ranges") or []:
        item["lower_cfd"] = _convert(item.get("lower"), diff)
        item["upper_cfd"] = _convert(item.get("upper"), diff)
    for marker in raw.get("delta_markers") or []:
        marker["strike_cfd"] = _convert(marker.get("strike"), diff)
    raw["cfd_conversion"] = parsed["price_conversion"]
    raw["cfd_strike_rows"] = [
        {
            "strike_cfd": row.get("strike_cfd"),
            "oiPut": row.get("oiPut"),
            "oiCall": row.get("oiCall"),
            "oiTotal": row.get("oiTotal"),
            "ivolumePut": row.get("ivolumePut"),
            "ivolumeCall": row.get("ivolumeCall"),
        }
        for row in rows
    ]
    raw["cfd_expected_ranges"] = [
        {
            "title": item.get("title"),
            "lower_cfd": item.get("lower_cfd"),
            "upper_cfd": item.get("upper_cfd"),
            "percent": item.get("percent"),
        }
        for item in raw.get("expected_ranges") or []
    ]
    return parsed
