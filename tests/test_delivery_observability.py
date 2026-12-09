from src import line, telegram


def test_telegram_success_calls_audit(monkeypatch):
    events = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_format_analysis_message", lambda *_: "analysis")
    monkeypatch.setattr(telegram, "_format_trade_plan_message", lambda *_: "plan")
    monkeypatch.setattr(telegram, "_post_with_retry", lambda *_: None)
    monkeypatch.setattr(telegram, "_send_photo_with_fallback", lambda *_args, **_kwargs: None)

    fake = b"fake-image"
    telegram.send(
        {},
        {},
        chat_ids=["u1"],
        gamma_table_bytes=fake,
        gamma_table_full_bytes=fake,
        screenshot_bytes=fake,
        volatility_profile_bytes=fake,
        smc_chart_bytes=fake,
        audit_callback=lambda *args: events.append(args),
    )
    assert events == [("SENT", "u1", 2, None)]


def test_telegram_partial_calls_audit(monkeypatch):
    events = []
    calls = {"n": 0}
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_format_analysis_message", lambda *_: "analysis")
    monkeypatch.setattr(telegram, "_format_trade_plan_message", lambda *_: "plan")

    def flaky(*_):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")

    monkeypatch.setattr(telegram, "_post_with_retry", flaky)

    try:
        telegram.send({}, {}, chat_ids=["u1"], audit_callback=lambda *args: events.append(args))
    except RuntimeError:
        pass

    assert events == [("PARTIAL", "u1", 1, "boom")]


def test_line_news_does_not_bypass_without_recipient(monkeypatch):
    calls = []
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    monkeypatch.setattr(line, "_post_broadcast", lambda *args, **kwargs: calls.append("broadcast"))
    line.send_news("news", recipient_ids=[])
    assert calls == []
