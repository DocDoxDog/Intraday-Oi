from __future__ import annotations

from src.delivery_outbox import (
    DeliveryOutboxUnavailable,
    claim_delivery_outbox,
    complete_delivery_outbox,
    fail_delivery_outbox,
    payload_digest,
)


class _Response:
    def __init__(self, data):
        self.data = data


class _Rpc:
    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.args = None

    def execute(self):
        self.client.calls.append((self.name, self.args))
        return _Response(self.client.responses[self.name])


class _Client:
    def __init__(self, **responses):
        self.responses = responses
        self.calls = []

    def rpc(self, name, args):
        obj = _Rpc(self, name)
        obj.args = args
        return obj


def test_payload_digest_is_independent_of_dict_key_order():
    assert payload_digest({"a": 1, "b": 2}) == payload_digest({"b": 2, "a": 1})


def test_claim_returns_lease_only_when_rpc_says_claimed():
    client = _Client(
        claim_delivery_outbox=[{
            "delivery_id": "d1",
            "claimed": True,
            "state": "SENDING",
            "attempts": 1,
            "stored_payload_hash": payload_digest({"report": "hash"}),
        }]
    )

    claim = claim_delivery_outbox(
        channel="telegram",
        recipient_id="chat-1",
        event_id="weekly:2026-W50:abc",
        phase="WEEKLY_RECAP",
        payload={"report": "hash"},
        client=client,
    )

    assert claim.claimed is True
    assert claim.status == "SENDING"
    assert claim.delivery_id == "d1"
    assert claim.attempt_count == 1
    assert client.calls[0][0] == "claim_delivery_outbox"
    assert client.calls[0][1]["p_channel"] == "telegram"
    assert client.calls[0][1]["p_recipient_id"] == "chat-1"
    assert client.calls[0][1]["p_lease_owner"] == claim.lease_owner


def test_claim_denies_already_sent_in_progress_and_payload_conflict():
    for status in ("SENT", "IN_PROGRESS", "PAYLOAD_CONFLICT"):
        client = _Client(
            claim_delivery_outbox=[{
                "delivery_id": "d1",
                "claimed": False,
                "state": status,
                "attempts": 1,
                "stored_payload_hash": "different" if status == "PAYLOAD_CONFLICT" else payload_digest("same"),
            }]
        )
        claim = claim_delivery_outbox(
            channel="line",
            recipient_id="user-1",
            event_id="news-1",
            phase="POST_T5",
            payload="same",
            client=client,
        )
        assert claim.claimed is False
        assert claim.status == status


def test_complete_and_fail_require_lease_claim_and_preserve_counts():
    client = _Client(
        complete_delivery_outbox=True,
        fail_delivery_outbox=True,
    )
    claim = claim_delivery_outbox(
        channel="discord",
        recipient_id="webhook",
        event_id="weekly:2026-W50:abc",
        phase="WEEKLY_RECAP",
        payload={"report": "hash"},
        client=_Client(
            claim_delivery_outbox=[{
                "delivery_id": "d1",
                "claimed": True,
                "state": "SENDING",
                "attempts": 1,
                "stored_payload_hash": payload_digest({"report": "hash"}),
            }]
        ),
    )

    assert complete_delivery_outbox(
        claim,
        channel="discord",
        recipient_id="webhook",
        event_id="weekly:2026-W50:abc",
        phase="WEEKLY_RECAP",
        message_count=3,
        client=client,
    )
    assert fail_delivery_outbox(
        claim,
        channel="telegram",
        recipient_id="chat-2",
        event_id="event-2",
        phase="RELEASE",
        message_count=1,
        error="network failure",
        client=client,
    )
    assert client.calls[0][1]["p_message_count"] == 3
    assert client.calls[1][1]["p_message_count"] == 1
    assert client.calls[1][1]["p_error"] == "network failure"


def test_claim_fails_closed_when_rpc_is_unavailable():
    class BrokenClient:
        def rpc(self, *_args):
            raise RuntimeError("offline")

    import pytest
    with pytest.raises(DeliveryOutboxUnavailable, match="DELIVERY_OUTBOX_CLAIM_UNAVAILABLE"):
        claim_delivery_outbox(
            channel="telegram",
            recipient_id="chat-1",
            event_id="event-1",
            phase="PRE_T15",
            payload={"report": "hash"},
            client=BrokenClient(),
        )


def test_completion_without_claim_is_rejected():
    from src.delivery_outbox import DeliveryClaim

    claim = DeliveryClaim(
        claimed=False,
        status="SENT",
        delivery_id="d1",
        lease_owner="owner",
        attempt_count=1,
        payload_hash="abc",
    )
    client = _Client()
    assert complete_delivery_outbox(
        claim,
        channel="telegram",
        recipient_id="chat-1",
        event_id="event-1",
        phase="PRE_T15",
        message_count=1,
        client=client,
    ) is False
    assert client.calls == []
