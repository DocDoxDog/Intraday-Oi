from datetime import datetime, timedelta, timezone

from intelligence.news.event_clock import phase_for_event, select_event_actions


UTC = timezone.utc


def item(event_time, **extra):
    row = {
        "source": "Forex Factory",
        "external_id": "evt-1",
        "headline": "USD — CPI",
        "event_time": event_time,
        "event_type": "SCHEDULED_CALENDAR",
        "impact_tier": "CRITICAL",
        "news_score": 95,
        "novelty": "UPDATE",
    }
    row.update(extra)
    return row


def test_pre_t90():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event - timedelta(minutes=90)) == "PRE_T90"


def test_pre_t15():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event - timedelta(minutes=15)) == "PRE_T15"


def test_lock_without_actual():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event - timedelta(minutes=2)) == "LOCK"


def test_release_when_actual_is_available():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    row = item(event, actual="2.8%", forecast="2.6%")
    assert phase_for_event(row, now=event + timedelta(minutes=2)) == "RELEASE"


def test_post_t5_does_not_depend_on_actual():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event + timedelta(minutes=10)) == "POST_T5"


def test_post_t30_does_not_depend_on_actual():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event + timedelta(minutes=30)) == "POST_T30"


def test_breaking_news_is_immediate():
    row = {
        "source": "GDELT",
        "external_id": "breaking-1",
        "headline": "Breaking attack headline",
        "event_type": "UNSCHEDULED_BREAKING",
        "impact_tier": "HIGH",
        "novelty": "NEW",
        "news_score": 80,
    }
    assert phase_for_event(row, now=datetime(2026, 12, 4, tzinfo=UTC)) == "BREAKING"


def test_selector_prefers_release_over_preparation():
    now = datetime(2026, 12, 4, 20, 32, tzinfo=UTC)
    release = item(now - timedelta(minutes=2), external_id="release", actual="2.8%", forecast="2.6%")
    future = item(now + timedelta(minutes=15), external_id="future")
    actions = select_event_actions([future, release], now=now, limit=2)
    assert actions[0]["event_phase"] == "RELEASE"
