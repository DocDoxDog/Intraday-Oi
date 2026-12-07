"""Twelve Data spot enrichment and Futures-to-CFD level conversion."""

from __future__ import annotations

import os
from datetime import datetime, timezone, timedelta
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
    window: int = 49,
    contract: str | None = None,
    max_step: float | None = None,
    current_futures: float | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Stabilize Futures-minus-spot basis against stale Futures observations."""
    raw = float(observed_basis)
    expected_contract = str(contract or "").strip()
    step_limit = max(
        0.0,
        float(max_step)
        if max_step is not None
        else float(os.environ.get("OI_BASIS_MAX_STEP", "0.75")),
    )

    rows = []
    for row in history or []:
        if not isinstance(row, dict):
            continue
        try:
            row_contract = str(row.get("contract") or "").strip()
            if expected_contract and row_contract and row_contract != expected_contract:
                continue
            future = float(row["future_price"]) if row.get("future_price") is not None else None
            spot = float(row["spot_price"]) if row.get("spot_price") is not None else None
            # Prefer the original Futures - spot observation when both legs exist.
            value = future - spot if future is not None and spot is not None else row.get("basis_diff")
            if value is None:
                continue
            rows.append({
                "basis_diff": float(value),
                "used_basis": float(row["used_basis"]) if row.get("used_basis") is not None else None,
                "future_price": future,
                "captured_at": row.get("captured_at"),
            })
        except (TypeError, ValueError, AttributeError):
            continue

    rows.sort(
        key=lambda r: _parse_timestamp(r.get("captured_at"))
        or datetime.min.replace(tzinfo=timezone.utc)
    )
    anchor = _parse_timestamp(observed_at)
    if anchor is None:
        anchor = next(
            (_parse_timestamp(r.get("captured_at")) for r in reversed(rows)
             if _parse_timestamp(r.get("captured_at")) is not None),
            datetime.now(timezone.utc),
        )
    cutoff = anchor - timedelta(hours=24)
    rows = [
        r for r in rows
        if _parse_timestamp(r.get("captured_at")) is None
        or _parse_timestamp(r.get("captured_at")) >= cutoff
    ][-max(0, int(window) - 1):]

    # Remove repeated Futures prints: a frozen Futures quote must not become
    # the median simply because it was repeated for several snapshots.
    fresh = []
    previous_future = None
    for row in rows:
        future = row.get("future_price")
        if future is not None and previous_future is not None and future == previous_future:
            continue
        fresh.append(row)
        if future is not None:
            previous_future = future

    previous_used = next(
        (r["used_basis"] for r in reversed(fresh) if r.get("used_basis") is not None),
        None,
    )
    latest_future = next(
        (r["future_price"] for r in reversed(fresh) if r.get("future_price") is not None),
        None,
    )

    # Current Futures unchanged from the latest good print: hold the last good
    # basis instead of allowing the newer spot tick to manufacture a jump.
    if (
        current_futures is not None
        and latest_future is not None
        and float(current_futures) == latest_future
        and previous_used is not None
    ):
        return {
            "raw_basis": raw,
            "used_basis": round(previous_used, 5),
            "status": "STALE_FUTURES_HOLD",
            "method": "stale_futures_hold",
            "history_count": len(fresh),
            "median_basis": round(previous_used, 5),
            "previous_used_basis": previous_used,
            "step_limit": step_limit,
            "step_applied": 0.0,
            "outlier": True,
            "stale_futures": True,
        }

    values = [r["basis_diff"] for r in fresh]
    sample = values + [raw]
    if previous_used is None and len(sample) < 3:
        return {
            "raw_basis": raw,
            "used_basis": raw,
            "status": "RAW_INSUFFICIENT_HISTORY",
            "method": "none",
            "history_count": len(values),
            "median_basis": raw,
            "previous_used_basis": None,
            "step_limit": step_limit,
            "step_applied": None,
            "outlier": False,
            "stale_futures": False,
        }

    med = float(median(sample))
    deviations = [abs(x - med) for x in sample]
    mad = float(median(deviations))
    threshold = max(1.0, 3.0 * mad)
    outlier = abs(raw - med) > threshold

    tail = (values + [raw])[-5:]
    reanchor = False
    if previous_used is not None and len(tail) >= 5:
        same_up = all(v > previous_used for v in tail)
        same_down = all(v < previous_used for v in tail)
        reanchor = (same_up or same_down) and abs(float(median(tail)) - previous_used) > step_limit

    if previous_used is None:
        used = med
        status = "MEDIAN_CLAMP" if outlier else "ROLLING_MEDIAN"
        step_applied = None
    elif reanchor:
        used = float(median(tail))
        status = "REANCHOR"
        step_applied = used - previous_used
    else:
        try:
            deadband = max(0.0, float(os.environ.get("OI_BASIS_DEADBAND", "0.20")))
        except (TypeError, ValueError):
            deadband = 0.20
        delta = med - previous_used
        if abs(delta) <= deadband:
            step_applied = 0.0
            used = previous_used
            status = "MEDIAN_ANCHORED"
        else:
            step_applied = max(-step_limit, min(step_limit, delta))
            used = previous_used + step_applied
            status = "MEDIAN_ANCHORED_CLAMP" if outlier else "MEDIAN_ANCHORED"

    return {
        "raw_basis": raw,
        "used_basis": round(used, 5),
        "status": status,
        "method": f"rolling_median_24h_{len(sample)}_anchored",
        "history_count": len(values),
        "median_basis": round(med, 5),
        "previous_used_basis": previous_used,
        "step_limit": round(step_limit, 5),
        "step_applied": round(step_applied, 5) if step_applied is not None else None,
        "mad": round(mad, 5),
        "threshold": round(threshold, 5),
        "outlier": outlier,
        "stale_futures": False,
        "fresh_history_count": len(fresh),
        "reanchored": reanchor,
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
        current_futures=futures,
        observed_at=parsed.get("observed_at") or parsed.get("retrieved_at"),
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
