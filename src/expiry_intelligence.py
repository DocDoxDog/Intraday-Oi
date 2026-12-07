"""Expiry-term intelligence for CME Gold options.

Descriptive only: it measures OI distribution across expiries and flags a
front/back change that is consistent with a possible roll. It never infers
buyer/seller identity or directional intent.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

VERSION = "expiry-intelligence-v1"


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _rows(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    raw = snapshot.get("raw_series") or {}
    rows = raw.get("strike_rows") or snapshot.get("strike_rows") or []
    return [row for row in rows if isinstance(row, dict)]


def _code(snapshot: dict[str, Any]) -> str | None:
    raw = snapshot.get("raw_series") or {}
    selection = raw.get("expiration_selection") or snapshot.get("expiration_selection") or {}
    code = snapshot.get("expiration_code") or selection.get("selected") or raw.get("expiration_code")
    code = str(code or "").strip().upper()
    return code or None


def _dte(snapshot: dict[str, Any]) -> float | None:
    raw = snapshot.get("raw_series") or {}
    direct = _num(snapshot.get("dte"))
    return direct if direct is not None else _num(raw.get("dte"))


def _expiry_date(snapshot: dict[str, Any]) -> str | None:
    value = snapshot.get("expiry_date") or (snapshot.get("raw_series") or {}).get("expiry_date")
    text = str(value or "").strip()
    return text or None


def _sum_optional(rows: list[dict[str, Any]], field: str) -> float | None:
    values = [_num(row.get(field)) for row in rows]
    values = [value for value in values if value is not None]
    return sum(values) if values else None


def aggregate_expiry_state(snapshots: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Normalize one multi-expiry observation into a compact term structure."""
    expiries: list[dict[str, Any]] = []
    seen: set[str] = set()

    for snapshot in snapshots or []:
        if not isinstance(snapshot, dict):
            continue

        code = _code(snapshot)
        if not code or code in seen:
            continue
        seen.add(code)

        rows = _rows(snapshot)
        call_oi = _sum_optional(rows, "oiCall")
        put_oi = _sum_optional(rows, "oiPut")
        total_oi = call_oi + put_oi if call_oi is not None and put_oi is not None else None

        expiries.append(
            {
                "code": code,
                "dte": _dte(snapshot),
                "expiry_date": _expiry_date(snapshot),
                "call_oi": call_oi,
                "put_oi": put_oi,
                "total_oi": total_oi,
                "net_gex": _sum_optional(rows, "net_gex"),
                "strike_rows": len(rows),
                "oi_complete": bool(rows)
                and all(
                    _num(row.get("oiCall")) is not None
                    and _num(row.get("oiPut")) is not None
                    for row in rows
                ),
            }
        )

    expiries.sort(
        key=lambda item: (
            item["dte"] is None,
            item["dte"] if item["dte"] is not None else float("inf"),
            item["code"],
        )
    )

    return {
        "version": VERSION,
        "status": "VALID" if expiries else "UNKNOWN",
        "expiry_count": len(expiries),
        "expiries": expiries,
        "front": expiries[0] if expiries else None,
        "next": expiries[1] if len(expiries) > 1 else None,
        "coverage": {
            "complete_oi_expiries": sum(1 for item in expiries if item["oi_complete"]),
            "missing_oi_expiries": sum(1 for item in expiries if not item["oi_complete"]),
        },
        "notes": [
            "OI concentration describes open exposure, not buyer/seller identity.",
            "Front/back OI migration is a redistribution hypothesis, not proof of institutional intent.",
        ],
    }


def compare_expiry_states(
    current: dict[str, Any],
    previous: dict[str, Any] | None,
    *,
    current_observed_at: Any = None,
    previous_observed_at: Any = None,
) -> dict[str, Any]:
    """Compare two term structures and flag only evidence-backed roll candidates."""
    current_items = {
        str(item["code"]).upper(): item for item in current.get("expiries") or []
    }
    previous_items = {
        str(item["code"]).upper(): item for item in (previous or {}).get("expiries") or []
    }

    deltas: list[dict[str, Any]] = []
    for code in sorted(set(current_items) | set(previous_items)):
        cur = current_items.get(code)
        prev = previous_items.get(code)
        cur_oi = _num(cur.get("total_oi")) if cur else None
        prev_oi = _num(prev.get("total_oi")) if prev else None
        deltas.append(
            {
                "code": code,
                "current_total_oi": cur_oi,
                "previous_total_oi": prev_oi,
                "delta_oi": cur_oi - prev_oi if cur_oi is not None and prev_oi is not None else None,
                "status": "CONTINUING" if cur and prev else "ADDED" if cur else "REMOVED",
                "current_dte": cur.get("dte") if cur else None,
            }
        )

    current_front = str((current.get("front") or {}).get("code") or "").upper()
    current_next = str((current.get("next") or {}).get("code") or "").upper()
    previous_front = str((previous or {}).get("front", {}).get("code") or "").upper()
    previous_next = str((previous or {}).get("next", {}).get("code") or "").upper()

    def delta_for(code: str) -> float | None:
        return next((item["delta_oi"] for item in deltas if item["code"] == code), None)

    front_delta = delta_for(previous_front)
    next_delta = delta_for(previous_next)

    roll_candidate = bool(
        previous_front
        and previous_next
        and previous_front != previous_next
        and current_front == previous_front
        and current_next == previous_next
        and front_delta is not None
        and next_delta is not None
        and front_delta < 0
        and next_delta > 0
    )

    current_dt = _dt(current_observed_at)
    previous_dt = _dt(previous_observed_at)
    elapsed_hours = (
        (current_dt - previous_dt).total_seconds() / 3600.0
        if current_dt and previous_dt and current_dt > previous_dt
        else None
    )

    return {
        "version": VERSION,
        "status": "VALID" if current_items and previous_items else "UNKNOWN",
        "deltas": deltas,
        "front_to_next": {
            "front_code": previous_front or None,
            "next_code": previous_next or None,
            "front_delta_oi": front_delta,
            "next_delta_oi": next_delta,
            "estimated_roll_oi": min(abs(front_delta), next_delta) if roll_candidate else None,
            "roll_candidate": roll_candidate,
            "confidence": "MEDIUM" if roll_candidate else "LOW",
            "method": "front expiry OI decrease + next expiry OI increase",
        },
        "elapsed_hours": elapsed_hours,
        "limitations": [
            "OI does not reveal whether contracts were bought or sold.",
            "A roll candidate requires matched expiry identities and paired OI observations.",
            "Expiry migration alone does not create a directional trading signal.",
        ],
    }


def build_expiry_intelligence(
    current_snapshots: list[dict[str, Any]] | None,
    previous_snapshots: list[dict[str, Any]] | None = None,
    *,
    current_observed_at: Any = None,
    previous_observed_at: Any = None,
) -> dict[str, Any]:
    current = aggregate_expiry_state(current_snapshots)
    previous = aggregate_expiry_state(previous_snapshots or [])
    return {
        **current,
        "comparison": compare_expiry_states(
            current,
            previous if previous.get("status") == "VALID" else None,
            current_observed_at=current_observed_at,
            previous_observed_at=previous_observed_at,
        ),
    }


__all__ = [
    "aggregate_expiry_state",
    "compare_expiry_states",
    "build_expiry_intelligence",
]
