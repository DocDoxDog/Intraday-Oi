from src import telegram


def test_send_continues_after_one_recipient_failure(monkeypatch):
    sent = []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_post_with_retry", lambda url, payload: (
        (_ for _ in ()).throw(RuntimeError("boom"))
        if payload["chat_id"] == "bad"
        else sent.append(payload["chat_id"])
    ))

    try:
        telegram.send(
            {"cfd_price": 1},
            {},
            chat_ids=["bad", "good"],
        )
    except RuntimeError as exc:
        assert "bad" in str(exc)
    else:
        raise AssertionError("expected aggregated delivery error")

    assert sent == ["good"]
