"""Derive OI positioning from two comparable snapshots; never call it traded volume."""
from __future__ import annotations

import math
from typing import Any


_IDENTITY_KEYS = (
    "symbol",
    "instrument",
    "contract",
    "expiration_code",
    "expiry_code",
    "expiration",
    "expiry",
)


def _number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _identity_value(snapshot: dict, key: str) -> str:
    value = snapshot.get(key)
    if value in (None, ""):
        raw = snapshot.get("raw_series")
        if isinstance(raw, dict):
            value = raw.get(key)
    if value in (None, ""):
        return ""
    text = str(value).strip().upper()
    if key in {"symbol", "instrument"}:
        return text.replace("/", "").replace("-", "").replace("_", "").replace(" ", "")
    return text


def snapshot_identity_mismatches(current: dict | None, baseline: dict | None) -> list[str]:
    """Return identity fields that contradict across two OI snapshots."""
    if not isinstance(current, dict) or not isinstance(baseline, dict):
        return []
    mismatches = []
    for key in _IDENTITY_KEYS:
        current_value = _identity_value(current, key)
        baseline_value = _identity_value(baseline, key)
        if current_value and baseline_value and current_value != baseline_value:
            mismatches.append(key)
    return mismatches


def _snapshot_rows(snapshot: dict | None) -> tuple[dict[float, dict], dict[str, Any]]:
    raw = snapshot.get("raw_series") if isinstance(snapshot, dict) else {}
    if not isinstance(raw, dict):
        raw = {}
    rows = raw.get("oi_positioning_rows")
    if not isinstance(rows, list):
        rows = raw.get("strike_rows")
    if not isinstance(rows, list):
        rows = []

    candidates: dict[float, dict] = {}
    duplicate_strikes: set[float] = set()
    invalid_rows = 0
    for row in rows:
        if not isinstance(row, dict):
            invalid_rows += 1
            continue
        strike = _number(row.get("strike"))
        if strike is None or strike <= 0:
            invalid_rows += 1
            continue
        if _oi_value(row, "oiCall") is None and _oi_value(row, "oiPut") is None:
            invalid_rows += 1
            continue
        if strike in candidates:
            duplicate_strikes.add(strike)
            continue
        candidates[strike] = row

    # A duplicate strike is ambiguous; exclude every row for that strike.
    for strike in duplicate_strikes:
        candidates.pop(strike, None)

    return candidates, {
        "input_rows": len(rows),
        "valid_unique_strikes": len(candidates),
        "invalid_rows": invalid_rows,
        "duplicate_strikes": sorted(duplicate_strikes),
    }


def _oi_value(row: dict | None, field: str) -> float | None:
    if not isinstance(row, dict):
        return None
    value = _number(row.get(field))
    return value if value is not None and value >= 0 else None


def enrich(current: dict, baseline: dict | None) -> dict:
    """Add strike ΔOI using only comparable rows from the previous snapshot.

    Source QuikStrike OI Change and source churn remain separate from computed
    snapshot-to-snapshot ΔOI. Missing, duplicated, negative or non-finite OI
    is unknown and is never silently converted to zero.
    """
    if not isinstance(current, dict):
        raise TypeError("OI_POSITIONING_CURRENT_MUST_BE_DICT")

    raw = current.get("raw_series")
    if not isinstance(raw, dict):
        raw = {}
        current["raw_series"] = raw

    current_rows, current_quality = _snapshot_rows(current)
    baseline_rows, baseline_quality = _snapshot_rows(baseline)
    identity_mismatches = snapshot_identity_mismatches(current, baseline)
    if identity_mismatches:
        baseline_rows = {}

    out = []
    matched_strikes: list[float] = []
    call_deltas: list[float] = []
    put_deltas: list[float] = []
    total_deltas: list[float] = []
    baseline_churn_values: list[float] = []

    for strike in sorted(current_rows):
        row = current_rows[strike]
        previous_row = baseline_rows.get(strike)

        call = _oi_value(row, "oiCall")
        put = _oi_value(row, "oiPut")
        old_call = _oi_value(previous_row, "oiCall")
        old_put = _oi_value(previous_row, "oiPut")

        call_delta = (
            call - old_call
            if previous_row is not None and call is not None and old_call is not None
            else None
        )
        put_delta = (
            put - old_put
            if previous_row is not None and put is not None and old_put is not None
            else None
        )
        total_delta = (
            call_delta + put_delta
            if call_delta is not None and put_delta is not None
            else None
        )
        # Absolute OI change is a positioning-activity proxy, not volume.
        churn = (
            abs(call_delta) + abs(put_delta)
            if call_delta is not None and put_delta is not None
            else None
        )

        if call_delta is not None:
            call_deltas.append(call_delta)
        if put_delta is not None:
            put_deltas.append(put_delta)
        if total_delta is not None:
            total_deltas.append(total_delta)
            matched_strikes.append(strike)
        if churn is not None:
            baseline_churn_values.append(churn)

        item = dict(row)
        item.update({
            "eod_oi_put": old_put,
            "eod_oi_call": old_call,
            "oi_delta_put": put_delta,
            "oi_delta_call": call_delta,
            "oi_delta_total": total_delta,
            "churn": churn,
            "churn_level": (
                "high" if churn >= 100
                else "medium" if churn >= 25
                else "low"
            ) if churn is not None else "unknown",
            "oi_delta_status": (
                "VALID" if total_delta is not None
                else "PARTIAL" if call_delta is not None or put_delta is not None
                else "UNKNOWN"
            ),
        })
        out.append(item)

    raw["oi_positioning_rows"] = out
    baseline_available = bool(call_deltas or put_deltas) and not identity_mismatches
    baseline_info = {
        "captured_at": (baseline or {}).get("captured_at") if isinstance(baseline, dict) else None,
        "available": baseline_available,
        "matched_strikes": len(matched_strikes),
        "valid_call_delta_rows": len(call_deltas),
        "valid_put_delta_rows": len(put_deltas),
        "identity_mismatches": identity_mismatches,
        "current_quality": current_quality,
        "baseline_quality": baseline_quality,
    }
    raw["oi_baseline"] = baseline_info
    raw["oi_positioning"] = {
        "definition": "Current OI vs previous comparable snapshot; not traded volume",
        "baseline": baseline_info,
        "rows": out,
    }

    totals = raw.get("totals")
    if not isinstance(totals, dict):
        totals = {}
        raw["totals"] = totals

    totals["oi_delta_put"] = sum(put_deltas) if put_deltas else None
    totals["oi_delta_call"] = sum(call_deltas) if call_deltas else None
    totals["oi_delta_total"] = sum(total_deltas) if total_deltas else None
    totals["oi_delta_valid_strikes"] = len(matched_strikes)
    totals["oi_baseline_available"] = baseline_available

    # Keep source QuikStrike OI Change/churn separate from measured baseline ΔOI.
    source_churn_values = [
        value
        for key in ("quikstrike_churn_put", "quikstrike_churn_call")
        if (value := _number(totals.get(key))) is not None and value >= 0
    ]
    if source_churn_values:
        totals["churn"] = sum(source_churn_values)
        totals["churn_source"] = "QUIKSTRIKE_SOURCE"
    elif baseline_churn_values:
        totals["churn"] = sum(baseline_churn_values)
        totals["churn_source"] = "SNAPSHOT_DELTA_PROXY"
    else:
        totals["churn"] = None
        totals["churn_source"] = "UNKNOWN"

    return current


__all__ = ["enrich", "snapshot_identity_mismatches"]
