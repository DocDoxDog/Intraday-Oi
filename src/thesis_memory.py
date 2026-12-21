"""Persistent Analyst Companion thesis continuity.

The thesis projection is deliberately separate from executable trade plans. A
heartbeat can update the market argument without opening a new ticket.
"""
from __future__ import annotations

from datetime import datetime, UTC
import hashlib
import json
from typing import Any


def _utc(value: Any) -> str:
    if value in (None, ""):
        return datetime.now(UTC).isoformat()
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return datetime.now(UTC).isoformat()
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _instrument(parsed: dict[str, Any]) -> str:
    return str(
        ((parsed.get("technical_context") or {}).get("symbol"))
        or parsed.get("symbol")
        or "XAU/USD"
    ).strip().upper()


def _thesis(parsed: dict[str, Any], ai: dict[str, Any]) -> dict[str, Any]:
    state = ((parsed.get("raw_series") or {}).get("market_state") or {})
    thesis = state.get("thesis") or ai.get("thesis") or {}
    return thesis if isinstance(thesis, dict) else {}


def build_thesis_memory_row(
    parsed: dict[str, Any],
    ai: dict[str, Any],
    *,
    previous: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    thesis = _thesis(parsed, ai)
    observed_at = _utc(parsed.get("observed_at") or parsed.get("retrieved_at"))
    instrument = _instrument(parsed)
    key_payload = {
        "instrument": instrument,
        "market_view": thesis.get("market_view"),
        "regime": thesis.get("regime"),
        "primary_thesis": thesis.get("primary_thesis"),
        "invalidation": thesis.get("invalidation"),
    }
    thesis_key = hashlib.sha256(
        json.dumps(key_payload, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:40]
    previous = previous if isinstance(previous, dict) else {}
    heartbeat_count = int(previous.get("heartbeat_count") or 0) + 1
    first_seen = previous.get("first_seen_at") or observed_at
    change = thesis.get("thesis_change") or {}
    if not isinstance(change, dict):
        change = {}
    what_changes_mind = {
        "bullish_confirmation": (thesis.get("bull_case") or {}).get("confirm") or [],
        "bearish_confirmation": (thesis.get("bear_case") or {}).get("confirm") or [],
        "invalidation": thesis.get("invalidation") or {},
    }
    row = {
        "instrument": instrument,
        "thesis_key": thesis_key,
        "status": thesis.get("status") or "VALID",
        "market_view": thesis.get("market_view"),
        "regime": thesis.get("regime"),
        "execution_state": thesis.get("execution_state"),
        "primary_thesis": thesis.get("primary_thesis"),
        "observation": thesis.get("primary_thesis"),
        "interpretation": thesis.get("preferred_action"),
        "evidence_for": thesis.get("evidence") or [],
        "evidence_against": thesis.get("contradictions") or [],
        "what_changes_mind": what_changes_mind,
        "next_observation": thesis.get("preferred_action"),
        "thesis_change": change,
        "heartbeat_count": heartbeat_count,
        "first_seen_at": first_seen,
        "last_seen_at": observed_at,
        "snapshot": thesis,
        "updated_at": observed_at,
    }
    event = {
        "instrument": instrument,
        "thesis_key": thesis_key,
        "observed_at": observed_at,
        "event_type": str(change.get("status") or "HEARTBEAT").upper(),
        "thesis_change": change,
        "thesis_snapshot": thesis,
    }
    return row, event


def persist_thesis_memory(client: Any, parsed: dict[str, Any], ai: dict[str, Any]) -> dict[str, Any]:
    """Upsert current thesis and append one idempotent heartbeat event."""
    instrument = _instrument(parsed)
    previous: dict[str, Any] = {}
    try:
        result = (
            client.table("analyst_thesis_memory")
            .select("instrument,thesis_key,heartbeat_count,first_seen_at")
            .eq("instrument", instrument)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        if rows and isinstance(rows[0], dict):
            previous = rows[0]
    except Exception:
        # Additive rollout: event/current writes below will expose a missing table
        # while preserving the rest of the analyst heartbeat.
        previous = {}
    row, event = build_thesis_memory_row(parsed, ai, previous=previous)
    client.table("analyst_thesis_memory").upsert(
        row, on_conflict="instrument"
    ).execute()
    client.table("analyst_thesis_events").upsert(
        event, on_conflict="instrument,thesis_key,observed_at", ignore_duplicates=True
    ).execute()
    return {
        "instrument": row["instrument"],
        "thesis_key": row["thesis_key"],
        "event_type": event["event_type"],
        "heartbeat_count": row["heartbeat_count"],
        "thesis_change": row["thesis_change"],
    }


__all__ = ["build_thesis_memory_row", "persist_thesis_memory"]
