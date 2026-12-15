from src import line, main, supabase_client, telegram


def test_telegram_success_calls_audit(monkeypatch):
    events = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(telegram, "_format_analysis_message", lambda *_: "analysis")
    monkeypatch.setattr(telegram, "_format_trade_plan_message", lambda *_: "plan")
    monkeypatch.setattr(telegram, "_render_unified_customer_messages", lambda *args, **kwargs: ("analysis", "plan", ""))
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
        market_story_h1_bytes=fake,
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
    monkeypatch.setattr(telegram, "_render_unified_customer_messages", lambda *args, **kwargs: ("analysis", "plan", ""))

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



def test_main_delivery_audit_uses_database_source_categories():
    events = []
    cases = [
        ("telegram", "judgment"),
        ("line", "judgment"),
        ("telegram_news_daily", "news_digest"),
        ("telegram_news_card", "news_digest"),
        ("line_news_event", "news_digest"),
    ]

    for index, (platform_source, expected_source) in enumerate(cases):
        callback = main._make_delivery_audit(
            f"ref-{index}",
            platform_source,
            sink=events,
        )
        callback("SENT", f"recipient-{index}", 1, None)

    assert [event["source"] for event in events] == [
        expected for _, expected in cases
    ]


def test_delivery_event_normalizes_legacy_source_aliases(monkeypatch):
    captured = {}

    class _Table:
        def insert(self, payload):
            captured.update(payload)
            return self

        def execute(self):
            return None

    class _Client:
        def table(self, name):
            assert name == "delivery_events"
            return _Table()

    monkeypatch.setattr(supabase_client, "get_client", lambda: _Client())

    supabase_client.record_delivery_event(
        platform="telegram",
        recipient_id="recipient",
        ref_id="ref",
        status="SENT",
        source="analyst",
    )

    assert captured["source"] == "judgment"
    assert captured["platform"] == "telegram"
    assert captured["status"] == "SENT"
