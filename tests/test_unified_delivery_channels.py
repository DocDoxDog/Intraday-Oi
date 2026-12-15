from __future__ import annotations


def _parsed():
    return {
        "observed_at": "2026-12-10T00:04:00+00:00",
        "cfd_price": 3785.53,
        "future_price": 3809.20,
        "basis_diff": 23.67,
        "vol": 43.20,
        "dte": 1.06,
        "raw_series": {
            "market_state": {
                "range": {"low": 3781.33, "high": 3791.33},
                "levels": {
                    "support_current": 3781.33,
                    "resistance_current": 3791.33,
                    "support_deep": 3775.00,
                    "resistance_far": 3816.33,
                },
                "gamma": {
                    "net_gex": 30_380_000,
                    "gamma_flip": 3511.33,
                    "call_wall": 3796.00,
                    "put_wall": 3776.33,
                },
                "volatility": {"iv": 43.20, "rv_state": "NORMAL", "vol_regime": "CONTRACTION"},
            },
            "canonical_execution_plan": {
                "state": "WAIT",
                "primary_setup": {
                    "side": "LONG",
                    "trigger": 3791.33,
                    "stop": 3786.33,
                    "targets": [3801.33, 3806.33],
                    "execution_ready": False,
                },
                "hard_invalidation": 3775.00,
            },
        },
        "news_context": [],
    }


def test_line_format_message_uses_unified_decision_card(monkeypatch):
    from src import line

    calls = []
    monkeypatch.setattr(line, "build_decision_object", lambda parsed, ai: calls.append((parsed, ai)) or object())
    monkeypatch.setattr(line, "render_market_analysis_card", lambda decision: "UNIFIED_ANALYSIS")

    text = line.format_message(_parsed(), {})

    assert text == "UNIFIED_ANALYSIS"
    assert len(calls) == 1


def test_line_trade_plan_uses_unified_decision_card(monkeypatch):
    from src import line

    calls = []
    monkeypatch.setattr(line, "build_decision_object", lambda parsed, ai: calls.append((parsed, ai)) or object())
    monkeypatch.setattr(line, "render_trade_plan_card", lambda decision: "UNIFIED_TRADE")

    text = line._trade_plan_message(_parsed(), {})

    assert text == "UNIFIED_TRADE"
    assert len(calls) == 1


def test_discord_customer_narrative_uses_unified_decision_card(monkeypatch):
    from src import discord

    calls = []
    monkeypatch.setattr(discord, "build_decision_object", lambda parsed, ai: calls.append((parsed, ai)) or object())
    monkeypatch.setattr(discord, "render_market_analysis_card", lambda decision: "UNIFIED_ANALYSIS")

    result = discord.build_customer_narrative(_parsed(), {})

    assert result == {"commentary": "UNIFIED_ANALYSIS"}
    assert len(calls) == 1


def test_discord_human_article_uses_unified_decision_card(monkeypatch):
    from src import discord

    calls = []
    monkeypatch.setattr(discord, "build_decision_object", lambda parsed, ai: calls.append((parsed, ai)) or object())
    monkeypatch.setattr(discord, "render_market_analysis_card", lambda decision: "UNIFIED_ANALYSIS")

    text = discord.build_human_article(_parsed(), None, {})

    assert text == "UNIFIED_ANALYSIS"
    assert len(calls) == 1


def test_discord_event_cards_build_one_shared_decision_object(monkeypatch):
    from src import discord

    class FakeState:
        def __init__(self):
            self.action = "WAIT"

    decision_calls = []
    monkeypatch.setenv("V4_DISCORD", "1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.invalid/webhook")
    monkeypatch.setenv("DISCORD_REQUIRE_FOUR_IMAGES", "0")

    monkeypatch.setattr(discord, "_load_state", lambda: {"sent": {}, "last_signature": None})
    monkeypatch.setattr(discord, "_save_state", lambda state: None)
    monkeypatch.setattr(discord, "build_event_plan", lambda *args, **kwargs: [
        {"key": "session:TEST:2026-12-10", "title": "TEST EVENT", "context": "TEST"}
    ])
    monkeypatch.setattr(
        discord,
        "build_decision_object",
        lambda parsed, ai: decision_calls.append((parsed, ai)) or FakeState(),
    )
    monkeypatch.setattr(discord, "render_market_analysis_card", lambda decision: "ANALYSIS")
    monkeypatch.setattr(discord, "render_trade_plan_card", lambda decision: "TRADE")
    monkeypatch.setattr(discord, "render_macro_news", lambda parsed, ai: "")
    monkeypatch.setattr(discord, "_post_webhook", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        discord,
        "_post_event_part",
        lambda event_id, phase, part_number, content, files=None: (True, True),
    )

    delivered = discord.send_event_updates(_parsed(), {}, event_actions=[], images=[])

    assert delivered == ["session:TEST:2026-12-10"]
    assert len(decision_calls) == 1


def test_line_send_builds_one_shared_decision_object(monkeypatch):
    from src import line

    calls = []
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "test-token")

    class FakeDecision:
        key_levels = ()

    monkeypatch.setattr(line, "build_decision_object", lambda parsed, ai: calls.append((parsed, ai)) or FakeDecision())
    monkeypatch.setattr(line, "render_market_analysis_card", lambda decision: "ANALYSIS")
    monkeypatch.setattr(line, "render_trade_plan_card", lambda decision: "TRADE")
    monkeypatch.setattr(line, "_image_message", lambda url: {"type": "image", "url": url})
    monkeypatch.setattr(line, "_post_push", lambda *args, **kwargs: None)

    line.send(
        _parsed(),
        {},
        recipient_ids=["123"],
    )

    assert len(calls) == 1
