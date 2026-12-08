from datetime import datetime, timezone

import src.discord as discord


def _parsed():
    return {
        "observed_at": "2026-12-08T01:00:00+00:00",
        "cfd_price": 3780.29,
        "future_price": 3806.80,
        "basis": 26.51,
        "vol": 37.03,
        "dte": 0.43,
        "raw_series": {
            "market_state": {
                "decision": {"structural_bias": "BULLISH"},
                "gamma": {"net_gex": 64_120_000},
                "levels": {"support_current": 3778.49, "resistance_current": 3783.49},
                "liquidity": {"gate": "WAITING"},
            }
        },
    }


def test_session_events_use_market_local_time():
    # 09:00 JST = 00:00 UTC, so Asia is due.
    now = datetime(2026, 12, 8, 0, 10, tzinfo=timezone.utc)
    events = discord.build_event_plan(_parsed(), {}, now=now, state={"sent": {}, "last_signature": None})
    assert any(item["key"] == "session:ASIA:2026-12-08" for item in events)


def test_london_and_new_york_open_are_dst_aware():
    # Winter London 08:00 = 08:00 UTC; New York 09:30 = 14:30 UTC.
    london = datetime(2026, 12, 8, 8, 10, tzinfo=timezone.utc)
    new_york = datetime(2026, 12, 8, 14, 40, tzinfo=timezone.utc)
    assert any(x["context"] == "LONDON" for x in discord.build_event_plan(_parsed(), {}, now=london, state={"sent": {}, "last_signature": None}))
    assert any(x["context"] == "NEW_YORK" for x in discord.build_event_plan(_parsed(), {}, now=new_york, state={"sent": {}, "last_signature": None}))


def test_discord_news_selects_pre_and_post_only():
    actions = [
        {"event_phase": "PRE_T90", "event_key": "a", "news_score": 99},
        {"event_phase": "PRE_T15", "event_key": "b", "news_score": 50},
        {"event_phase": "RELEASE", "event_key": "c", "news_score": 100},
        {"event_phase": "POST_T5", "event_key": "d", "news_score": 40},
        {"event_phase": "POST_T30", "event_key": "e", "news_score": 100},
    ]
    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    events = discord.build_event_plan(_parsed(), {}, actions, now=now, state={"sent": {}, "last_signature": None})
    contexts = {x["context"] for x in events if "context" in x}
    assert "PRE_T15" in contexts
    assert "POST_T5" in contexts
    assert "PRE_T90" not in contexts
    assert "POST_T30" not in contexts


def test_structure_change_is_only_emitted_when_signature_changes():
    state = {"sent": {}, "last_signature": "OLD|SIGNATURE"}
    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    events = discord.build_event_plan(_parsed(), {"trade_plan": {"direction": "LONG"}}, now=now, state=state)
    assert any(x["context"] == "STRUCTURE_CHANGE" for x in events)


def test_disabled_by_default_without_flag(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("V4_DISCORD", raising=False)
    assert discord.enabled() is False


def test_structure_signature_does_not_advance_when_webhook_fails(monkeypatch, tmp_path):
    state_path = tmp_path / "discord.json"
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook")
    monkeypatch.setenv("V4_DISCORD", "1")
    monkeypatch.setenv("OI_DISCORD_EVENT_STATE_PATH", str(state_path))

    state = {"sent": {}, "last_signature": "OLD|SIGNATURE"}
    discord._save_state(state)

    monkeypatch.setattr(
        discord,
        "_post_webhook",
        lambda content: (_ for _ in ()).throw(RuntimeError("webhook unavailable")),
    )

    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    delivered = discord.send_event_updates(
        _parsed(),
        {"trade_plan": {"direction": "LONG"}},
    )

    assert delivered == []
    saved = discord._load_state()
    assert saved["last_signature"] == "OLD|SIGNATURE"


def test_structure_signature_not_acknowledged_by_other_event_success(monkeypatch, tmp_path):
    state_path = tmp_path / "discord.json"
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook")
    monkeypatch.setenv("V4_DISCORD", "1")
    monkeypatch.setenv("OI_DISCORD_EVENT_STATE_PATH", str(state_path))

    state = {"sent": {}, "last_signature": "OLD|SIGNATURE"}
    discord._save_state(state)
    monkeypatch.setattr(discord, "_post_webhook", lambda content: None)

    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        discord,
        "build_event_plan",
        lambda *args, **kwargs: [
            {"key": "session:ASIA:2026-12-08", "title": "🌏 ASIA OPEN", "context": "ASIA"},
            {"key": "structure:2026-12-08:NEW", "title": "🚨 MARKET STRUCTURE CHANGE", "context": "STRUCTURE_CHANGE"},
        ],
    )
    # Simulate the structure webhook failing while the session succeeds.
    calls = {"n": 0}
    def post(content):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("structure webhook unavailable")
    monkeypatch.setattr(discord, "_post_webhook", post)

    delivered = discord.send_event_updates(_parsed(), {"trade_plan": {"direction": "LONG"}})
    assert delivered == ["session:ASIA:2026-12-08"]
    assert discord._load_state()["last_signature"] == "OLD|SIGNATURE"
