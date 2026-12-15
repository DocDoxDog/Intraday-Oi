from src import telegram


def test_send_continues_after_one_recipient_failure(monkeypatch):
    sent = []
    delivered = []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_format_analysis_message", lambda *_: "analysis")
    monkeypatch.setattr(telegram, "_format_trade_plan_message", lambda *_: "plan")
    monkeypatch.setattr(telegram, "_render_unified_customer_messages", lambda *args, **kwargs: ("analysis", "plan", ""))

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



def test_send_quarantines_stale_cached_recipient_and_continues(monkeypatch, tmp_path):
    from src.recipient_memory import save_authorized_chat_ids, load_cached_chat_ids

    cache = tmp_path / "recipients.json"
    save_authorized_chat_ids(["123", "456"], path=cache)
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_format_analysis_message", lambda *_: "analysis")
    monkeypatch.setattr(telegram, "_format_trade_plan_message", lambda *_: "plan")
    monkeypatch.setattr(telegram, "_render_unified_customer_messages", lambda *args, **kwargs: ("analysis", "plan", ""))

    sent = []

    def fake_post(url, payload):
        if payload["chat_id"] == "123":
            raise RuntimeError("Telegram API HTTP 400: {\"description\":\"Bad Request: chat not found\"}")
        sent.append(payload["chat_id"])

    monkeypatch.setattr(telegram, "_post_with_retry", fake_post)

    telegram.send(
        {},
        {},
        chat_ids=["123", "456"],
        recipient_success_callback=lambda _: None,
    )

    assert sent == ["456", "456"]
    assert load_cached_chat_ids(path=cache) == ["456"]
