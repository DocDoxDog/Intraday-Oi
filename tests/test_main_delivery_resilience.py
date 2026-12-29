from src.main import _filter_telegram_recipients


def test_telegram_cooldown_failure_fails_open_for_authorized_recipients():
    calls = []

    def unavailable(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("supabase unavailable")

    eligible, skipped = _filter_telegram_recipients(
        ["100", "200", "100", ""],
        30,
        force_notify=False,
        can_notify_fn=unavailable,
    )

    assert eligible == ["100", "200", "100"]
    assert skipped == []
    assert len(calls) == 3


def test_telegram_cooldown_still_respects_authorized_recipient_state():
    def can_notify(platform, cooldown_minutes, *, recipient_id):
        return (recipient_id == "100", 0.0 if recipient_id == "100" else 120.0)

    eligible, skipped = _filter_telegram_recipients(
        ["100", "200"],
        30,
        force_notify=False,
        can_notify_fn=can_notify,
    )

    assert eligible == ["100"]
    assert skipped == [("200", 120.0)]



def test_market_story_falls_back_when_canonical_renderer_fails(monkeypatch):
    from src import main

    monkeypatch.setattr(
        main,
        "render_tv_chart",
        lambda parsed, timeframe, ai_result=None: (_ for _ in ()).throw(RuntimeError("renderer boom")),
    )
    monkeypatch.setattr(
        main,
        "render_volatility_profile",
        lambda parsed, timeframe="h1": b"fallback-" + timeframe.encode(),
    )

    image, renderer = main._render_market_story_with_fallback({}, "m15", ai_result={})

    assert image == b"fallback-m15"
    assert renderer == "volatility_profile_fallback"


def test_h1_chart_failure_does_not_affect_m15_call_path(monkeypatch):
    from src import main

    calls = []

    def canonical(parsed, timeframe, ai_result=None):
        calls.append(("tv", timeframe, bool(ai_result)))
        if timeframe == "h1":
            raise RuntimeError("h1 boom")
        return b"m15"

    def fallback(parsed, timeframe="h1"):
        calls.append(("fallback", timeframe))
        return b"h1-fallback"

    monkeypatch.setattr(main, "render_tv_chart", canonical)
    monkeypatch.setattr(main, "render_volatility_profile", fallback)

    m15, m15_renderer = main._render_market_story_with_fallback({}, "m15", ai_result={"x": 1})
    h1, h1_renderer = main._render_market_story_with_fallback({}, "h1", ai_result={"x": 1})

    assert (m15, m15_renderer) == (b"m15", "tv_chart")
    assert (h1, h1_renderer) == (b"h1-fallback", "volatility_profile_fallback")
    assert calls == [("tv", "m15", True), ("tv", "h1", True), ("fallback", "h1")]



def test_persistence_failure_summary_is_sorted_and_deduplicated():
    from src import main

    assert main._format_persistence_failures(
        {"trade_plan_journal", "market_ohlcv", "trade_plan_journal"}
    ) == "market_ohlcv, trade_plan_journal"


def test_persistence_failure_summary_is_empty_when_all_writes_succeed():
    from src import main

    assert main._format_persistence_failures(set()) == ""


def test_quarantined_chat_id_is_filtered_after_all_authorization_sources(monkeypatch, tmp_path):
    from src import main
    from src.recipient_memory import quarantine_chat_id, load_quarantined_chat_ids

    quarantine_path = tmp_path / "telegram_recipient_quarantine.json"
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH", str(quarantine_path))
    assert quarantine_chat_id("123456789")
    assert "123456789" in load_quarantined_chat_ids()

    result = main._filter_quarantined_telegram_recipients([
        "123456789", "8629494695", "123456789",
    ])

    assert result == ["8629494695"]


def test_recipient_quarantine_filter_preserves_valid_ids_when_no_quarantine(monkeypatch, tmp_path):
    from src import main

    monkeypatch.setenv(
        "OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH",
        str(tmp_path / "empty-quarantine.json"),
    )
    assert main._filter_quarantined_telegram_recipients(["100", "200", "100"]) == [
        "100", "200", "100",
    ]
