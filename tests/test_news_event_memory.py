from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.news_event_memory import (
    filter_unsent_actions,
    load_sent_event_keys,
    remember_sent_event,
    save_sent_event_keys,
)


UTC = timezone.utc


def test_event_memory_round_trip_and_unsent_filter(tmp_path: Path):
    path = tmp_path / "news_event_delivery.json"
    now = datetime(2026, 12, 8, 4, 0, tzinfo=UTC)
    sent = {"ff|123|2026-12-08T04:00:00+00:00|POST_T5": now.isoformat()}
    assert save_sent_event_keys(sent, path=path, now=now)

    loaded = load_sent_event_keys(path=path, now=now)
    assert loaded == sent

    actions = [
        {"event_key": "ff|123|2026-12-08T04:00:00+00:00|POST_T5"},
        {"event_key": "ff|123|2026-12-08T04:00:00+00:00|POST_T30"},
    ]
    assert filter_unsent_actions(actions, loaded) == [actions[1]]


def test_event_memory_keeps_analysis_independent_from_delivery_state():
    sent = {}
    action = {"event_key": "ff|123|2026-12-08T04:00:00+00:00|RELEASE"}
    assert remember_sent_event(action, sent, when=datetime(2026, 12, 8, 4, 0, tzinfo=UTC))
    assert action in filter_unsent_actions([action], {})
    assert filter_unsent_actions([action], sent) == []


def test_event_memory_expires_old_entries(tmp_path: Path):
    path = tmp_path / "news_event_delivery.json"
    now = datetime(2026, 12, 8, 4, 0, tzinfo=UTC)
    old = now - timedelta(hours=49)
    save_sent_event_keys(
        {
            "old": old.isoformat(),
            "fresh": now.isoformat(),
        },
        path=path,
        now=now,
    )
    loaded = load_sent_event_keys(path=path, now=now)
    assert "fresh" in loaded
    assert "old" not in loaded
