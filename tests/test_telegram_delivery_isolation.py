from src import telegram


def test_send_continues_after_one_recipient_failure(monkeypatch):
    sent = []
    delivered = []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_format_analysis_message", lambda *_: "analysis")
    monkeypatch.setattr(telegram, "_format_trade_plan_message", lambda *_: "plan")

    def fake_post(url, payload):
        if payload["chat_id"] == "bad":
            raise RuntimeError("boom")
        sent.append(payload["chat_id"])

    monkeypatch.setattr(telegram, "_post_with_retry", fake_post)

    try:
        telegram.send(
            {},
            {},
            chat_ids=["bad", "good"],
            recipient_success_callback=delivered.append,
        )
    except RuntimeError as exc:
        assert "bad" in str(exc)
    else:
        raise AssertionError("expected aggregated delivery error")

    assert sent == ["good", "good"]
    assert delivered == ["good"]
