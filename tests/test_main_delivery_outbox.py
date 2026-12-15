from __future__ import annotations

from src import delivery_outbox
from src import main


def _claim(claimed=True, status="SENDING", owner="lease-1"):
    from src.delivery_outbox import DeliveryClaim

    return DeliveryClaim(
        claimed=claimed,
        status=status,
        delivery_id="delivery-1",
        lease_owner=owner,
        attempt_count=1,
        payload_hash="payload-hash",
    )


def test_claim_delivery_targets_is_per_recipient_and_fails_closed(monkeypatch):
    calls = []

    def fake_claim(**kwargs):
        calls.append(kwargs)
        if kwargs["recipient_id"] == "chat-2":
            return _claim(False, "IN_PROGRESS")
        if kwargs["recipient_id"] == "chat-3":
            raise delivery_outbox.DeliveryOutboxUnavailable("offline")
        return _claim()

    monkeypatch.setattr(delivery_outbox, "claim_delivery_outbox", fake_claim)

    claims, skipped = main._claim_delivery_targets(
        channel="telegram",
        recipient_ids=["chat-1", "chat-2", "chat-3", ""],
        event_id="calendar:fed-cpi",
        phase="PRE_T15",
        payload={"message": "source-backed alert"},
    )

    assert list(claims) == ["chat-1"]
    assert skipped == {"chat-2": "IN_PROGRESS", "chat-3": "OUTBOX_UNAVAILABLE"}
    assert len(calls) == 3
    assert all(call["event_id"] == "calendar:fed-cpi" for call in calls)
    assert all(call["phase"] == "PRE_T15" for call in calls)


def test_outbox_audit_completes_only_sent_recipient_and_tracks_message_count(monkeypatch):
    calls = []
    events = []
    claims = {"chat-1": _claim(), "chat-2": _claim(owner="lease-2")}

    monkeypatch.setattr(
        delivery_outbox,
        "complete_delivery_outbox",
        lambda claim, **kwargs: (calls.append(("complete", claim.lease_owner, kwargs)) or True),
    )
    monkeypatch.setattr(
        delivery_outbox,
        "fail_delivery_outbox",
        lambda claim, **kwargs: (calls.append(("fail", claim.lease_owner, kwargs)) or True),
    )

    callback = main._make_outbox_delivery_audit(
        channel="telegram",
        event_id="calendar:fed-cpi",
        phase="RELEASE",
        claims=claims,
        source="telegram_news_event",
        sink=events,
    )
    callback("SENT", "chat-1", 2, None)
    callback("PARTIAL", "chat-2", 1, "network reset")

    assert callback.sent_recipients == {"chat-1"}
    assert callback.finalized_recipients == {"chat-1", "chat-2"}
    assert [item["status"] for item in events] == ["SENT", "PARTIAL"]
    assert calls[0][0] == "complete"
    assert calls[0][2]["message_count"] == 2
    assert calls[1][0] == "fail"
    assert calls[1][2]["message_count"] == 1


def test_telegram_event_sender_sends_only_claimed_recipients(monkeypatch):
    sent = []
    monkeypatch.setattr(
        main,
        "_claim_delivery_targets",
        lambda **kwargs: (
            {"chat-1": _claim()},
            {"chat-2": "IN_PROGRESS"},
        ),
    )
    def fake_audit(**_kwargs):
        callback = lambda status, recipient, count, error: (
            callback.sent_recipients.add(recipient) if status == "SENT" else None
        )
        callback.sent_recipients = set()
        callback.finalized_recipients = set()
        return callback

    monkeypatch.setattr(main, "_make_outbox_delivery_audit", fake_audit)
    def fake_send_news(message, *, chat_ids, audit_callback=None):
        sent.extend(chat_ids)
        for cid in chat_ids:
            if audit_callback:
                audit_callback("SENT", cid, 1, None)

    monkeypatch.setattr(main.telegram, "send_news", fake_send_news)

    result = main._send_telegram_event_with_outbox(
        "news alert",
        chat_ids=["chat-1", "chat-2"],
        event_id="calendar:fed-cpi",
        phase="POST_T5",
        source="telegram_news_event",
        audit_sink=[],
    )

    assert sent == ["chat-1"]
    assert result == {"chat-1"}


def test_line_event_sender_sends_only_claimed_recipients(monkeypatch):
    sent = []
    monkeypatch.setattr(
        main,
        "_claim_delivery_targets",
        lambda **kwargs: (
            {"line-1": _claim()},
            {"line-2": "SENT"},
        ),
    )
    def fake_audit(**_kwargs):
        callback = lambda status, recipient, count, error: (
            callback.sent_recipients.add(recipient) if status == "SENT" else None
        )
        callback.sent_recipients = set()
        callback.finalized_recipients = set()
        return callback

    monkeypatch.setattr(main, "_make_outbox_delivery_audit", fake_audit)
    def fake_send_news(message, *, recipient_ids, audit_callback=None):
        sent.extend(recipient_ids)
        for cid in recipient_ids:
            if audit_callback:
                audit_callback("SENT", cid, 1, None)

    monkeypatch.setattr(main.line, "send_news", fake_send_news)

    result = main._send_line_event_with_outbox(
        "news alert",
        recipient_ids=["line-1", "line-2"],
        event_id="calendar:fed-cpi",
        phase="POST_T5",
        source="line_news_event",
        audit_sink=[],
    )

    assert sent == ["line-1"]
    assert result == {"line-1"}
