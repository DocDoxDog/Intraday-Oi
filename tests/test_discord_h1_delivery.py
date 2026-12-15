import os

from src import discord


def _parsed():
    return {
        "observed_at": "2026-12-09T10:34:00+00:00",
        "cfd_price": 3782.39,
        "future_price": 3806.30,
        "basis_diff": 23.91,
        "vol": 30.45,
        "dte": 0.33,
        "raw_series": {"market_state": {}},
    }


def test_discord_required_bundle_includes_h1_chart(monkeypatch):
    monkeypatch.setenv("V4_DISCORD", "1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook")
    captured = []

    monkeypatch.setattr(discord, "_post_webhook", lambda content, files=None, **kwargs: captured.append((content, files)))
    monkeypatch.setattr(
        discord,
        "_post_event_part",
        lambda event_id, phase, part_number, content, files=None: (
            (captured.append((content, files)), True)[1],
            True,
        ),
    )
    monkeypatch.setattr(discord, "_load_state", lambda: {"sent": {}, "last_signature": None})
    monkeypatch.setattr(discord, "_save_state", lambda state: None)
    monkeypatch.setattr(discord, "_prepare_discord_attachment", lambda name, data: data)

    images = [
        ("01_gamma.png", b"1"),
        ("02_gamma_full.png", b"2"),
        ("03_oi_source.png", b"3"),
        ("04_market_story_m15.png", b"4"),
        ("05_chart_h1.png", b"5"),
        ("06_smc_structure.png", b"6"),
    ]
    discord.send_event_updates(
        _parsed(),
        {},
        event_actions=[{"event_phase": "PRE_T15", "event_key": "test-event", "headline": "Test event", "impact_tier": "CRITICAL"}],
        images=images,
    )
    attached_names = [
        files[0][0]
        for _content, files in captured
        if files
    ]
    assert "04_market_story_m15.png" in attached_names
    assert "05_chart_h1.png" in attached_names
    assert "06_smc_structure.png" in attached_names
