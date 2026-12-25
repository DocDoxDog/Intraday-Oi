"""Read-only client for the CFTC Disaggregated Combined COT dataset."""
from __future__ import annotations

import os
import re
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

CFTC_DATASET_URL = "https://publicreporting.cftc.gov/resource/kh3c-gbw2.json"

# Field names are taken from the dataset metadata. CFTC's published names
# include legacy spelling/underscore variants; do not silently rename them.
COT_FIELDS = (
    "market_and_exchange_names",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "open_interest_all",
    "prod_merc_positions_long",
    "prod_merc_positions_short",
    "swap_positions_long_all",
    "swap__positions_short_all",
    "m_money_positions_long_all",
    "m_money_positions_short_all",
)


class CFTCError(RuntimeError):
    """Sanitized CFTC query error; does not include response bodies or tokens."""


def fetch_cot_rows(
    *,
    market_contains: str = "GOLD - COMMODITY EXCHANGE INC.",
    limit: int = 3,
    app_token: str | None = None,
    session: Any = requests,
    timeout: tuple[int, int] = (8, 30),
) -> list[dict[str, Any]]:
    """Fetch a small recent COT sample by market label from the official API.

    The CFTC report is weekly. This function returns reported positions as
    published and does not infer intraday or daily positioning.
    """
    if not 1 <= int(limit) <= 100:
        raise ValueError("limit must be between 1 and 100")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}", market_contains):
        raise ValueError("market_contains may contain only letters, digits, spaces, dot, _ and -")

    params = {
        "$select": ",".join(COT_FIELDS),
        "$where": f"contract_market_name = '{market_contains}'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": str(int(limit)),
    }
    headers = {"User-Agent": "Intraday-Oi-CFTC-COT-Probe/1.0"}
    token = app_token if app_token is not None else os.getenv("CFTC_APP_TOKEN")
    if token:
        headers["X-App-Token"] = token

    try:
        response = session.get(
            CFTC_DATASET_URL,
            params=params,
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        rows = response.json()
    except requests.RequestException as exc:
        raise CFTCError(f"CFTC_COT_HTTP_{getattr(exc.response, 'status_code', 'ERROR')}") from None
    except (ValueError, TypeError):
        raise CFTCError("CFTC_COT_INVALID_RESPONSE") from None

    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CFTCError("CFTC_COT_UNEXPECTED_RESPONSE_SHAPE")
    return rows



def _number(value: Any) -> float | None:
    try:
        return None if value in (None, "") else float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _report_date(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _stale_cache_fallback(
    cached: dict[str, Any] | None,
    *,
    current: datetime,
    refresh_error: str,
) -> dict[str, Any] | None:
    """Retain the last verified weekly report when refresh fails, visibly stale.

    The retrieval cache TTL controls when to retry the API; it does not define
    whether the underlying weekly report itself is current. The report date
    controls the data status and remains visible in the returned payload.
    """
    if not isinstance(cached, dict):
        return None
    report_date = _report_date(cached.get("as_of"))
    managed_net = _number(cached.get("managed_money_net"))
    if report_date is None or managed_net is None:
        return None

    age_days = max(0.0, (current - report_date).total_seconds() / 86400.0)
    fetched_at = _report_date(cached.get("fetched_at"))
    cache_age_hours = (
        max(0.0, (current - fetched_at).total_seconds() / 3600.0)
        if fetched_at is not None
        else None
    )
    result = dict(cached)
    result["status"] = "OK" if age_days <= 14 else "STALE"
    result["report_age_days"] = round(age_days, 1)
    result["cache_status"] = "STALE_FALLBACK"
    result["cache_age_hours"] = (
        round(cache_age_hours, 1) if cache_age_hours is not None else None
    )
    result["refresh_attempted_at"] = current.isoformat()
    result["refresh_error"] = refresh_error
    limitations = list(result.get("limitations") or [])
    fallback_note = (
        "Latest API refresh failed; retained the last verified weekly report. "
        "Check report date and cache_status before interpretation."
    )
    if fallback_note not in limitations:
        limitations.append(fallback_note)
    result["limitations"] = limitations
    return result


def build_cot_state(
    *,
    now: datetime | None = None,
    cache_path: str | Path = ".runtime/cot_state.json",
    cache_max_age_hours: float = 6.0,
    app_token: str | None = None,
) -> dict[str, Any]:
    """Return cached or fresh CFTC gold positioning summary (never raw rows).

    COT is a weekly positioning report, not intraday flow. Cache the last
    successful pull locally between GitHub Actions runs to avoid polling the
    public API on every 15-minute heartbeat.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    path = Path(cache_path)
    stale_cache: dict[str, Any] | None = None

    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                fetched_at = _report_date(loaded.get("fetched_at"))
                age_hours = (
                    (current - fetched_at).total_seconds() / 3600
                    if fetched_at is not None
                    else None
                )
                if age_hours is not None and age_hours >= 0:
                    stale_cache = loaded
                if age_hours is not None and 0 <= age_hours < max(0.25, cache_max_age_hours):
                    cached = dict(loaded)
                    cached["cache_status"] = "HIT"
                    cached["cache_age_hours"] = round(age_hours, 1)
                    return cached
        except (OSError, ValueError, TypeError):
            pass

    try:
        rows = fetch_cot_rows(
            market_contains="GOLD - COMMODITY EXCHANGE INC.",
            limit=52,
            app_token=app_token,
            timeout=(5, 12),
        )
    except Exception as exc:
        fallback = _stale_cache_fallback(
            stale_cache,
            current=current,
            refresh_error=type(exc).__name__,
        )
        if fallback is not None:
            return fallback
        return {
            "version": "cftc-cot-v1",
            "source": "CFTC_DISAGGREGATED_COMBINED",
            "status": "UNAVAILABLE",
            "error": type(exc).__name__,
            "cache_status": "MISS",
            "limitations": ["Weekly report only; never use as intraday order flow."],
        }

    valid = []
    for row in rows:
        report_date = _report_date(row.get("report_date_as_yyyy_mm_dd"))
        if report_date is None:
            continue
        mm_long = _number(row.get("m_money_positions_long_all"))
        mm_short = _number(row.get("m_money_positions_short_all"))
        if mm_long is None or mm_short is None:
            continue
        valid.append({
            "report_date": report_date,
            "open_interest": _number(row.get("open_interest_all")),
            "managed_money_long": mm_long,
            "managed_money_short": mm_short,
            "managed_money_net": mm_long - mm_short,
            "swap_dealer_net": (
                (_number(row.get("swap_positions_long_all")) or 0.0)
                - (_number(row.get("swap__positions_short_all")) or 0.0)
            ),
            "producer_net": (
                (_number(row.get("prod_merc_positions_long")) or 0.0)
                - (_number(row.get("prod_merc_positions_short")) or 0.0)
            ),
        })
    valid.sort(key=lambda item: item["report_date"], reverse=True)
    if not valid:
        fallback = _stale_cache_fallback(
            stale_cache,
            current=current,
            refresh_error="NO_VALID_GOLD_ROWS",
        )
        if fallback is not None:
            return fallback
        return {
            "version": "cftc-cot-v1",
            "source": "CFTC_DISAGGREGATED_COMBINED",
            "status": "UNAVAILABLE",
            "reason": "NO_VALID_GOLD_ROWS",
            "cache_status": "MISS",
        }

    latest = valid[0]
    prior = valid[1] if len(valid) > 1 else None
    history = [item["managed_money_net"] for item in valid]
    mean_net = sum(history) / len(history)
    variance = sum((value - mean_net) ** 2 for value in history) / len(history)
    std_net = math.sqrt(variance)
    percentile = (
        sum(value <= latest["managed_money_net"] for value in history) / len(history) * 100.0
    )
    history_points = len(history)
    history_complete_52w = history_points >= 52
    age_days = max(0.0, (current - latest["report_date"]).total_seconds() / 86400.0)
    state = {
        "version": "cftc-cot-v1",
        "source": "CFTC_DISAGGREGATED_COMBINED",
        "status": "OK" if age_days <= 14 else "STALE",
        "as_of": latest["report_date"].isoformat(),
        "report_age_days": round(age_days, 1),
        "market": "COMEX Gold",
        "open_interest": latest["open_interest"],
        "managed_money_long": latest["managed_money_long"],
        "managed_money_short": latest["managed_money_short"],
        "managed_money_net": latest["managed_money_net"],
        "managed_money_net_change": (
            latest["managed_money_net"] - prior["managed_money_net"] if prior else None
        ),
        "managed_money_net_percentile_52w": round(percentile, 1) if history_complete_52w else None,
        "managed_money_net_zscore_52w": round((latest["managed_money_net"] - mean_net) / std_net, 3) if history_complete_52w and std_net else None,
        "managed_money_net_percentile_available_history": round(percentile, 1),
        "managed_money_net_zscore_available_history": round((latest["managed_money_net"] - mean_net) / std_net, 3) if std_net else None,
        "swap_dealer_net": latest["swap_dealer_net"],
        "producer_merchant_net": latest["producer_net"],
        "history_points": history_points,
        "history_window_weeks": 52,
        "history_complete_52w": history_complete_52w,
        "cache_status": "MISS",
        "fetched_at": current.isoformat(),
        "limitations": [
            "Position date is Tuesday; report is normally published Friday.",
            "Managed Money and Swap Dealer classifications describe reported categories, not the intent of each individual position.",
            "Weekly positioning is slow context and cannot identify current intraday order flow.",
            "52-week percentile/z-score are withheld unless at least 52 valid weekly observations are present; available-history statistics are labelled separately.",
            "The query is restricted to the standard COMEX Gold contract to avoid mixing Micro Gold or other similarly named products.",
        ],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    except OSError:
        pass
    return state
