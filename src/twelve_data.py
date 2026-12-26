"""Twelve Data spot enrichment and Futures-to-CFD level conversion."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone, timedelta
from typing import Any

import requests
from statistics import median

from .price_memory import build_price_memory

BASE_URL = "https://api.twelvedata.com"
API_URL = f"{BASE_URL}/time_series"
QUOTE_URL = f"{BASE_URL}/quote"
DEFAULT_SYMBOL = "XAU/USD"
DEFAULT_MAX_AGE_SECONDS = 600
TRANSIENT_HTTP_STATUSES = {429, 500, 502, 503, 504}


def _parse_timestamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        text = str(value).strip()
        if text.isdigit():
            return datetime.fromtimestamp(float(text), tz=timezone.utc)
        text = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _request_json(url: str, params: dict[str, Any], *, attempts: int = 3) -> dict[str, Any]:
    """Fetch Twelve Data JSON with bounded retries for transient provider failures.

    Twelve Data documents HTTP 500 as a server-side error that should be retried.
    We also retry rate limiting and common gateway/service-unavailable responses;
    authentication/parameter errors fail immediately so bad configuration is not
    hidden behind repeated requests.
    """
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            response = requests.get(url, params=params, timeout=(8, 20))
            if response.status_code in TRANSIENT_HTTP_STATUSES:
                last_error = RuntimeError(
                    f"HTTP {response.status_code} from {url.rsplit('/', 1)[-1]}"
                )
                if attempt < attempts - 1:
                    time.sleep(0.75 * (2 ** attempt))
                    continue
                raise TwelveDataError(str(last_error))
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("Twelve Data returned a non-object JSON payload")
            code = data.get("code")
            status = str(data.get("status") or "").lower()
            if code in TRANSIENT_HTTP_STATUSES or (
                status == "error" and str(code or "").isdigit() and int(code) in TRANSIENT_HTTP_STATUSES
            ):
                last_error = RuntimeError(
                    f"Twelve Data provider error code={code}: {data.get('message') or data}"
                )
                if attempt < attempts - 1:
                    time.sleep(0.75 * (2 ** attempt))
                    continue
                raise TwelveDataError(str(last_error))
            return data
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            last_error = exc
            if status in TRANSIENT_HTTP_STATUSES and attempt < attempts - 1:
                time.sleep(0.75 * (2 ** attempt))
                continue
            raise TwelveDataError(f"Twelve Data request failed: {exc}") from exc
        except ValueError as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(0.75 * (2 ** attempt))
                continue
            raise TwelveDataError(f"Twelve Data invalid JSON: {exc}") from exc
        except RuntimeError:
            raise

    raise TwelveDataError(f"Twelve Data request failed: {last_error}")


def _validate_spot_payload(
    payload: dict[str, Any],
    *,
    source_endpoint: str,
    symbol: str,
    max_age: int,
) -> dict[str, Any]:
    """Normalize /quote or /time_series into one point-in-time spot contract."""
    latest: dict[str, Any]
    if source_endpoint == "quote":
        latest = payload
    else:
        values = payload.get("values") or []
        if not values or not isinstance(values[0], dict):
            raise TwelveDataError("Twelve Data ไม่คืนค่า spot")
        latest = values[0]

    raw_price = latest.get("price")
    if raw_price in (None, ""):
        raw_price = latest.get("close")
    try:
        spot = float(raw_price)
    except (TypeError, ValueError) as exc:
        raise TwelveDataError(
            f"Twelve Data คืนราคา spot ไม่ถูกต้องจาก {source_endpoint}: {latest}"
        ) from exc

    timestamp_raw = latest.get("datetime")
    if timestamp_raw in (None, ""):
        timestamp_raw = latest.get("timestamp")
    timestamp = _parse_timestamp(timestamp_raw)
    if timestamp is None:
        raise TwelveDataError(
            f"Twelve Data คืน timestamp ไม่ถูกต้องจาก {source_endpoint}: {timestamp_raw}"
        )

    now = datetime.now(timezone.utc)
    age_seconds = (now - timestamp).total_seconds()
    if age_seconds < -30:
        raise TwelveDataError(
            f"Twelve Data timestamp อยู่ในอนาคต {abs(age_seconds):.0f}s"
        )
    if age_seconds > max_age:
        raise TwelveDataError(
            f"Twelve Data spot stale: age={age_seconds:.0f}s > max={max_age}s"
        )

    return {
        "symbol": symbol,
        "spot_price": spot,
        "timestamp": timestamp.isoformat(),
        "age_seconds": round(max(0.0, age_seconds), 1),
        "max_age_seconds": max_age,
        "interval": "realtime" if source_endpoint == "quote" else "1min",
        "source": "twelve_data",
        "source_endpoint": source_endpoint,
    }


class TwelveDataError(RuntimeError):
    pass


def fetch_spot(symbol: str | None = None, api_key: str | None = None, *, max_age_seconds: int | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("TWELVEDATA_API_KEY", "")
    if not key:
        raise TwelveDataError("TWELVEDATA_API_KEY ไม่ได้ตั้งค่า")

    resolved_symbol = symbol or os.environ.get("TWELVEDATA_SYMBOL", DEFAULT_SYMBOL)
    try:
        configured_max_age = int(
            os.environ.get(
                "TWELVEDATA_MAX_AGE_SECONDS",
                str(DEFAULT_MAX_AGE_SECONDS),
            )
        )
    except (TypeError, ValueError):
        configured_max_age = DEFAULT_MAX_AGE_SECONDS
    max_age = max(30, int(max_age_seconds)) if max_age_seconds is not None else max(30, configured_max_age)

    quote_params = {
        "symbol": resolved_symbol,
        "timezone": "UTC",
        "apikey": key,
    }
    series_params = {
        "symbol": resolved_symbol,
        "interval": "1min",
        "outputsize": 1,
        "timezone": "UTC",
        "apikey": key,
    }

    errors: list[str] = []
    # /quote is the lightweight latest-price endpoint; keep /time_series as a
    # compatibility fallback because the latter also provides a timestamped
    # close when /quote is unavailable.
    for endpoint_name, url, params in (
        ("quote", QUOTE_URL, quote_params),
        ("time_series", API_URL, series_params),
    ):
        try:
            data = _request_json(url, params)
            if data.get("status") == "error" or data.get("code"):
                raise TwelveDataError(data.get("message") or str(data))
            return _validate_spot_payload(
                data,
                source_endpoint=endpoint_name,
                symbol=resolved_symbol,
                max_age=max_age,
            )
        except TwelveDataError as exc:
            errors.append(f"{endpoint_name}: {exc}")
            print(
                f"⚠️ Twelve Data {endpoint_name} spot source failed; trying next source: {exc}",
                flush=True,
            )

    raise TwelveDataError(" | ".join(errors) or "Twelve Data ไม่คืนค่า spot")



def enrich_with_canonical_price(parsed: dict[str, Any], price_data: dict[str, Any]) -> dict[str, Any]:
    """Attach Twelve Data as the only live decision-price authority.

    QuikStrike may still supply options positioning and contract reference
    metadata, but its displayed Futures quote is not used to create a second
    live price, a synthetic CFD price, or a cross-provider basis.
    """
    if not isinstance(price_data, dict):
        raise TwelveDataError("Twelve Data price payload is missing")
    try:
        price = float(price_data.get("spot_price"))
    except (TypeError, ValueError) as exc:
        raise TwelveDataError("Twelve Data returned an invalid canonical price") from exc
    timestamp = _parse_timestamp(price_data.get("timestamp"))
    if timestamp is None or price <= 0:
        raise TwelveDataError("Twelve Data canonical price or timestamp is invalid")

    age_seconds = price_data.get("age_seconds")
    try:
        age_seconds = max(0.0, float(age_seconds))
    except (TypeError, ValueError):
        age_seconds = max(0.0, (datetime.now(timezone.utc) - timestamp).total_seconds())
    try:
        max_age_seconds = float(price_data.get("max_age_seconds", 180))
    except (TypeError, ValueError):
        max_age_seconds = 180.0
    if age_seconds > max_age_seconds:
        raise TwelveDataError(
            f"Twelve Data canonical price is stale ({age_seconds:.1f}s > {max_age_seconds:.1f}s)"
        )

    # Compatibility alias: cfd_price is the canonical XAU/USD decision
    # coordinate for legacy consumers, not a second CFD quote/provider.
    parsed["market_price"] = price
    parsed["spot_price"] = price
    parsed["cfd_price"] = price
    parsed["price_source"] = "twelve_data"
    parsed["price_timestamp"] = timestamp.isoformat()
    parsed["price_age_seconds"] = round(age_seconds, 1)
    parsed["price_symbol"] = price_data.get("symbol") or os.environ.get("TWELVEDATA_SYMBOL", DEFAULT_SYMBOL)
    parsed["price_source_status"] = {
        "status": "LIVE",
        "source": "twelve_data",
        "symbol": parsed["price_symbol"],
        "price": price,
        "timestamp": timestamp.isoformat(),
        "age_seconds": round(age_seconds, 1),
        "max_age_seconds": price_data.get("max_age_seconds"),
        "endpoint": price_data.get("source_endpoint"),
    }

    # Do not derive futures-to-spot basis from a QuikStrike price. Options
    # levels remain in their native strike coordinate until a same-source,
    # independently verified mapping is available.
    parsed["basis_diff"] = None
    parsed["basis_observed_diff"] = None
    parsed["options_reference_price"] = parsed.get("future_price")
    parsed["future_price_role"] = "OPTIONS_CONTEXT_ONLY_NOT_DECISION_PRICE"
    parsed["price_conversion"] = {
        "status": "UNALIGNED",
        "method": "single_source_twelve_data_spot",
        "basis_aligned": False,
        "reason": "Cross-provider Futures-to-Spot basis disabled; QuikStrike is not a decision-price source",
        "source_name": "twelve_data",
        "source_symbol": parsed["price_symbol"],
        "source_timestamp": timestamp.isoformat(),
        "source_age_seconds": round(age_seconds, 1),
        "basis_filter": {
            "status": "UNALIGNED_NO_CROSS_PROVIDER_BASIS",
            "outlier": True,
            "stale_futures": True,
        },
    }
    canonical_snapshot = {
        **parsed["price_source_status"],
        "price": price,
        "market_timestamp": timestamp.isoformat(),
        "quality_status": "FRESH",
        "price_role": "SOLE_DECISION_PRICE_NOT_BROKER_EXECUTION_QUOTE",
    }
    parsed["delivery_price_snapshot"] = canonical_snapshot
    raw = parsed.setdefault("raw_series", {})
    raw["market_price_snapshot"] = dict(canonical_snapshot)
    raw["delivery_price_snapshot"] = dict(canonical_snapshot)
    return parsed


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
    future_price: float | None = None,
    now: datetime | None = None,
    window_hours: float = 24.0,
    min_samples: int = 6,
    reanchor_points: int = 5,
    deadband: float | None = None,
) -> dict[str, Any]:
    """Keep Futures-Spot basis stable within one Bangkok trading day.

    A same-day anchor changes slowly: default $0.75 per run and no more than
    $5 drift from the day's anchor. The configured daily cap may be increased
    to $10, never beyond. Repeated/stale Futures prints are excluded and a
    persistent intraday shift is reported instead of causing a sudden CFD jump.
    """
    raw = float(observed_basis)
    expected_contract = str(contract or "").strip()
    if current_futures is None:
        current_futures = future_price
    anchor_time = _parse_timestamp(observed_at) or now or datetime.now(timezone.utc)

    try:
        configured_step = (
            max_step
            if max_step is not None
            else float(os.environ.get("OI_BASIS_MAX_STEP", "0.75"))
        )
    except (TypeError, ValueError):
        configured_step = 0.75
    step_limit = max(0.0, float(configured_step))

    try:
        configured_daily_cap = float(os.environ.get("OI_BASIS_MAX_DAILY_DRIFT", "5.0"))
    except (TypeError, ValueError):
        configured_daily_cap = 5.0
    daily_cap = min(10.0, max(5.0, configured_daily_cap))

    try:
        window_hours = max(1.0, float(window_hours))
    except (TypeError, ValueError):
        window_hours = 24.0
    cutoff = anchor_time - timedelta(hours=window_hours)

    rows: list[dict[str, Any]] = []
    unfiltered_history_rows: list[dict[str, Any]] = []
    for row in history or []:
        if not isinstance(row, dict):
            continue
        row_contract = str(row.get("contract") or "").strip()
        if expected_contract and row_contract and row_contract != expected_contract:
            unfiltered_history_rows.append(row)
            continue
        captured = _parse_timestamp(row.get("captured_at"))
        if captured is not None and captured < cutoff:
            continue
        try:
            future = float(row["future_price"]) if row.get("future_price") is not None else None
            spot = float(row["spot_price"]) if row.get("spot_price") is not None else None
            value = future - spot if future is not None and spot is not None else row.get("basis_diff")
            if value is None:
                continue
            rows.append({
                "captured_at": captured,
                "basis_diff": float(value),
                "used_basis": float(row["used_basis"]) if row.get("used_basis") is not None else None,
                "future_price": future,
            })
        except (TypeError, ValueError, AttributeError):
            continue

    if not rows and unfiltered_history_rows:
        # Contract labels can roll while the Futures-Spot basis remains the
        # same relationship. Preserve recent basis evidence instead of
        # resetting to raw whenever QuikStrike changes the option contract code.
        for row in unfiltered_history_rows:
            captured = _parse_timestamp(row.get("captured_at"))
            try:
                future = float(row["future_price"]) if row.get("future_price") is not None else None
                spot = float(row["spot_price"]) if row.get("spot_price") is not None else None
                value = future - spot if future is not None and spot is not None else row.get("basis_diff")
                if value is None:
                    continue
                rows.append({
                    "captured_at": captured,
                    "basis_diff": float(value),
                    "used_basis": float(row["used_basis"]) if row.get("used_basis") is not None else None,
                    "future_price": future,
                })
            except (TypeError, ValueError, AttributeError):
                continue

    rows.sort(key=lambda r: r["captured_at"] or datetime.min.replace(tzinfo=timezone.utc))

    fresh: list[dict[str, Any]] = []
    previous_future: float | None = None
    for row in rows:
        future = row.get("future_price")
        stale = future is not None and previous_future is not None and float(future) == float(previous_future)
        if not stale:
            fresh.append(row)
        if future is not None:
            previous_future = float(future)

    previous_used = next(
        (r["used_basis"] for r in reversed(fresh) if r.get("used_basis") is not None),
        None,
    )
    latest_future = next(
        (r["future_price"] for r in reversed(fresh) if r.get("future_price") is not None),
        None,
    )
    current_stale = (
        current_futures is not None
        and latest_future is not None
        and float(current_futures) == float(latest_future)
    )

    try:
        from zoneinfo import ZoneInfo
        bangkok = ZoneInfo("Asia/Bangkok")
    except Exception:
        bangkok = timezone(timedelta(hours=7))

    current_local_day = anchor_time.astimezone(bangkok).date()
    current_day_rows = [
        r for r in fresh
        if r.get("captured_at") is not None
        and r["captured_at"].astimezone(bangkok).date() == current_local_day
    ]

    day_anchor = next(
        (r["used_basis"] for r in current_day_rows if r.get("used_basis") is not None),
        None,
    )
    if day_anchor is None and current_day_rows:
        day_anchor = float(median([r["basis_diff"] for r in current_day_rows]))

    if day_anchor is None and fresh:
        # Legacy/minimal history may omit captured_at. Preserve the historical
        # used-basis level when available. Its median represents the stabilized
        # anchor better than raw basis (which may contain a persistent futures
        # premium shift), while still leaving the per-run step limit intact.
        used_values = [r["used_basis"] for r in fresh if r.get("used_basis") is not None]
        day_anchor = float(median(used_values)) if used_values else float(
            median([r["basis_diff"] for r in fresh])
        )

    if day_anchor is None:
        # Degraded mode: history may be unavailable (for example a restricted
        # Supabase project). Anchor to the current raw observation instead of
        # letting None propagate into arithmetic/rounding below.
        day_anchor = previous_used if previous_used is not None else raw

    if current_stale and previous_used is not None:
        used = previous_used
        daily_drift = used - day_anchor
        return {
            "raw_basis": raw,
            "used_basis": round(used, 5),
            "status": "STALE_FUTURES_HOLD",
            "method": "daily_anchor_stale_hold",
            "history_count": len(fresh),
            "median_basis": round(used, 5),
            "previous_used_basis": round(previous_used, 5),
            "step_limit": step_limit,
            "step_applied": 0.0,
            "daily_anchor": round(day_anchor, 5),
            "daily_drift": round(daily_drift, 5),
            "daily_cap": round(daily_cap, 5),
            "daily_cap_applied": False,
            "outlier": True,
            "stale_futures": True,
        }

    values = [r["basis_diff"] for r in fresh]
    sample = values + [raw]
    required_samples = 3 if previous_used is not None else max(3, int(min_samples))
    if len(sample) < required_samples:
        target = raw if previous_used is None else previous_used
        return {
            "raw_basis": raw,
            "used_basis": round(target, 5),
            "status": "RAW_INSUFFICIENT_HISTORY",
            "method": "daily_anchor_insufficient",
            "history_count": len(values),
            "median_basis": round(target, 5),
            "previous_used_basis": previous_used,
            "step_limit": step_limit,
            "step_applied": None,
            "daily_anchor": round(day_anchor, 5),
            "daily_drift": round(target - day_anchor, 5),
            "daily_cap": round(daily_cap, 5),
            "daily_cap_applied": False,
            "outlier": False,
            "stale_futures": False,
        }

    med = float(median(sample))
    if day_anchor is None:
        day_anchor = med
    deviations = [abs(x - med) for x in sample]
    mad = float(median(deviations))
    threshold = max(1.5, 3.0 * mad)
    outlier = abs(raw - med) > threshold

    try:
        configured_deadband = float(deadband if deadband is not None else os.environ.get("OI_BASIS_DEADBAND", "0.20"))
    except (TypeError, ValueError):
        configured_deadband = 0.20
    deadband_value = max(0.0, configured_deadband)

    if previous_used is None:
        target = med
        step_applied = None
    else:
        delta = med - previous_used
        if abs(delta) <= deadband_value:
            target = previous_used
        else:
            target = previous_used + max(-step_limit, min(step_limit, delta))
        step_applied = target - previous_used

    proposed_drift = target - day_anchor
    cap_applied = abs(proposed_drift) > daily_cap
    if cap_applied:
        target = day_anchor + (daily_cap if proposed_drift > 0 else -daily_cap)
        step_applied = target - previous_used if previous_used is not None else None

    persistent_shift = (
        len(fresh) >= 5
        and all(abs(x["basis_diff"] - day_anchor) > daily_cap for x in fresh[-5:])
        and (
            all(x["basis_diff"] > day_anchor for x in fresh[-5:])
            or all(x["basis_diff"] < day_anchor for x in fresh[-5:])
        )
    )

    if previous_used is not None and outlier:
        status = "MEDIAN_ANCHORED_CLAMP"
    elif (
        previous_used is not None
        and not cap_applied
        and abs(target - previous_used) <= deadband_value
    ):
        status = "MEDIAN_ANCHORED"
    else:
        status = "DAILY_BASIS_CAP" if cap_applied else "MEDIAN_CLAMP" if outlier else "DAILY_ANCHORED"
    if persistent_shift and not cap_applied:
        status = "PERSISTENT_SHIFT_PENDING_REANCHOR"

    return {
        "raw_basis": raw,
        "used_basis": round(target, 5),
        "status": status,
        "method": f"rolling_median_24h_daily_anchor_{len(sample)}",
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
        "daily_anchor": round(day_anchor, 5),
        "daily_drift": round(target - day_anchor, 5),
        "daily_cap": round(daily_cap, 5),
        "daily_cap_applied": cap_applied,
        "deadband": round(deadband_value, 5),
        "persistent_shift": persistent_shift,
        "reanchored": False,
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
