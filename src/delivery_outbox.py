"""Durable idempotent delivery claims backed by the Supabase outbox RPCs.

A successful claim is required before a customer channel is contacted. A SENT
row is terminal; FAILED/PARTIAL rows can be reclaimed after the prior lease is
released. This layer never interprets delivery as a trade execution.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any


class DeliveryOutboxUnavailable(RuntimeError):
    """The durable send authority could not be consulted or updated."""


@dataclass(frozen=True)
class DeliveryClaim:
    claimed: bool
    status: str
    delivery_id: str | None
    lease_owner: str
    attempt_count: int
    payload_hash: str


def _client(client: Any | None) -> Any:
    if client is not None:
        return client
    from src.supabase_client import get_client

    return get_client()


def payload_digest(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _first_row(result: Any) -> dict[str, Any]:
    rows = getattr(result, "data", None)
    if isinstance(rows, dict):
        return rows
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    raise DeliveryOutboxUnavailable("DELIVERY_OUTBOX_EMPTY_RPC_RESULT")


def claim_delivery_outbox(
    *,
    channel: str,
    recipient_id: str,
    event_id: str,
    phase: str,
    payload: Any,
    lease_seconds: int = 180,
    client: Any | None = None,
) -> DeliveryClaim:
    """Atomically claim one event/phase for one recipient."""
    owner = str(uuid.uuid4())
    digest = payload_digest(payload)
    args = {
        "p_channel": str(channel).strip(),
        "p_recipient_id": str(recipient_id).strip(),
        "p_event_id": str(event_id).strip(),
        "p_phase": str(phase).strip(),
        "p_payload_hash": digest,
        "p_payload_metadata": payload if isinstance(payload, dict) else {"payload_type": type(payload).__name__},
        "p_lease_owner": owner,
        "p_lease_seconds": max(15, min(1800, int(lease_seconds))),
    }
    try:
        response = _client(client).rpc("claim_delivery_outbox", args).execute()
        row = _first_row(response)
    except Exception as exc:
        raise DeliveryOutboxUnavailable("DELIVERY_OUTBOX_CLAIM_UNAVAILABLE") from exc

    stored_hash = str(row.get("stored_payload_hash") or digest)
    status = str(row.get("state") or "UNKNOWN").upper()
    return DeliveryClaim(
        claimed=bool(row.get("claimed")),
        status=status,
        delivery_id=str(row["delivery_id"]) if row.get("delivery_id") else None,
        lease_owner=owner,
        attempt_count=int(row.get("attempts") or 0),
        payload_hash=stored_hash,
    )


def complete_delivery_outbox(
    claim: DeliveryClaim,
    *,
    channel: str,
    recipient_id: str,
    event_id: str,
    phase: str,
    message_count: int,
    client: Any | None = None,
) -> bool:
    if not claim.claimed:
        return False
    args = {
        "p_channel": str(channel).strip(),
        "p_recipient_id": str(recipient_id).strip(),
        "p_event_id": str(event_id).strip(),
        "p_phase": str(phase).strip(),
        "p_lease_owner": claim.lease_owner,
        "p_message_count": max(0, int(message_count)),
    }
    try:
        response = _client(client).rpc("complete_delivery_outbox", args).execute()
        return bool(response.data)
    except Exception as exc:
        raise DeliveryOutboxUnavailable("DELIVERY_OUTBOX_COMPLETE_UNAVAILABLE") from exc


def fail_delivery_outbox(
    claim: DeliveryClaim,
    *,
    channel: str,
    recipient_id: str,
    event_id: str,
    phase: str,
    message_count: int,
    error: str | None,
    client: Any | None = None,
) -> bool:
    if not claim.claimed:
        return False
    args = {
        "p_channel": str(channel).strip(),
        "p_recipient_id": str(recipient_id).strip(),
        "p_event_id": str(event_id).strip(),
        "p_phase": str(phase).strip(),
        "p_lease_owner": claim.lease_owner,
        "p_message_count": max(0, int(message_count)),
        "p_error": str(error or "DELIVERY_FAILED")[:500],
    }
    try:
        response = _client(client).rpc("fail_delivery_outbox", args).execute()
        return bool(response.data)
    except Exception as exc:
        raise DeliveryOutboxUnavailable("DELIVERY_OUTBOX_FAIL_UNAVAILABLE") from exc


__all__ = [
    "DeliveryClaim",
    "DeliveryOutboxUnavailable",
    "claim_delivery_outbox",
    "complete_delivery_outbox",
    "fail_delivery_outbox",
    "payload_digest",
]
