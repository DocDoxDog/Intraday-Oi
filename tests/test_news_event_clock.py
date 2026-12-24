from datetime import datetime, timedelta, timezone

from intelligence.news.event_clock import (
    build_event_state,
    phase_for_event,
    select_event_actions,
    select_customer_news_card_actions,
)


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


def test_event_state_includes_final_lifecycle_alert_actions():
    actions = [{"event_phase": "LOCK"}, {"event_phase": "PRE_T15"}]
    deliverable = [actions[0]]
    state = build_event_state(actions, alert_actions=deliverable)

    assert state["actions"] == actions
    assert state["alert_actions"] == deliverable
    assert state["alert_suppressed_count"] == 1



def test_event_clock_has_no_dead_zone_overlap_at_t30():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event - timedelta(minutes=30)) is None
    assert phase_for_event(item(event), now=event + timedelta(minutes=45)) is None


def test_event_clock_pre_windows_are_single_heartbeat_sized():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert phase_for_event(item(event), now=event - timedelta(minutes=90)) == "PRE_T90"
    assert phase_for_event(item(event), now=event - timedelta(minutes=60)) is None
    assert phase_for_event(item(event), now=event - timedelta(minutes=15)) == "PRE_T15"


def test_breaking_news_expires_after_twenty_minutes():
    row = {
        "source": "GDELT",
        "external_id": "breaking-old",
        "headline": "Breaking attack headline",
        "event_type": "UNSCHEDULED_BREAKING",
        "impact_tier": "HIGH",
        "novelty": "NEW",
        "news_score": 80,
        "published_at": datetime(2026, 12, 4, 19, 0, tzinfo=UTC),
    }
    assert phase_for_event(row, now=datetime(2026, 12, 4, 19, 10, tzinfo=UTC)) == "BREAKING"
    assert phase_for_event(row, now=datetime(2026, 12, 4, 19, 21, tzinfo=UTC)) is None


def test_release_actual_does_not_get_misclassified_as_preparation():
    event = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    row = item(event, actual="2.8%", forecast="2.6%")
    assert phase_for_event(row, now=event + timedelta(minutes=2)) == "RELEASE"


def test_customer_news_card_uses_new_pre_event_and_released_stages():
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    new_far_event = item(
        now + timedelta(minutes=60),
        external_id="new-far",
        impact_tier="HIGH",
        severity="HIGH",
        novelty="NEW",
    )
    pre_event = item(
        now + timedelta(minutes=20),
        external_id="pre",
        impact_tier="HIGH",
        severity="HIGH",
        novelty="UPDATE",
    )
    released = item(
        now + timedelta(minutes=20),
        external_id="released",
        impact_tier="CRITICAL",
        severity="CRITICAL",
        actual="2.7%",
        forecast="2.6%",
    )
    actions = select_customer_news_card_actions(
        [new_far_event, pre_event, released],
        now=now,
        limit=5,
    )
    stages = {x["event_key"]: x["event_phase"] for x in actions}
    assert any(x["event_phase"] == "NEW" and x["external_id"] == "new-far" for x in actions)
    assert any(x["event_phase"] == "PRE_EVENT" and x["external_id"] == "pre" for x in actions)
    assert any(x["event_phase"] == "RELEASED" and x["external_id"] == "released" for x in actions)


def test_medium_customer_news_is_not_an_instant_alert():
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    medium = item(
        now + timedelta(minutes=20),
        impact_tier="MEDIUM",
        severity="MEDIUM",
        novelty="NEW",
    )
    assert select_customer_news_card_actions([medium], now=now) == []


def test_customer_news_card_stage_is_suppressed_but_released_stage_can_fire():
    from src.news_event_memory import filter_unsent_actions, remember_sent_event

    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    pre_row = item(
        now + timedelta(minutes=20),
        external_id="same-event",
        impact_tier="HIGH",
        severity="HIGH",
        novelty="UPDATE",
    )
    first = select_customer_news_card_actions([pre_row], now=now)
    sent = {}
    remember_sent_event(first[0], sent, when=now)
    assert filter_unsent_actions(first, sent) == []

    released_row = dict(pre_row)
    released_row["actual"] = "2.7%"
    released = select_customer_news_card_actions([released_row], now=now)
    assert released[0]["event_phase"] == "RELEASED"
    assert filter_unsent_actions(released, sent) == released


def test_scheduled_event_identity_is_canonical_across_feed_sources():
    from intelligence.news.event_clock import canonical_event_id, event_key

    first = item(
        "2026-12-15T13:30:00Z",
        source="Forex Factory",
        external_id="provider-a-123",
        headline="USD — CPI",
    )
    second = item(
        datetime(2026, 12, 15, 13, 30, tzinfo=UTC),
        source="BLS Calendar",
        external_id="provider-b-456",
        headline="CPI",
        currency="USD",
    )

    assert canonical_event_id(first) == canonical_event_id(second)
    assert event_key(first, "PRE_T15") == event_key(second, "PRE_T15")
    assert event_key(first, "PRE_T15") != event_key(second, "RELEASE")


def test_canonical_scheduled_identity_changes_when_event_time_changes():
    from intelligence.news.event_clock import canonical_event_id

    first = item("2026-12-15T13:30:00Z", headline="USD — CPI")
    later = item("2026-12-15T13:31:00Z", headline="USD — CPI")
    assert canonical_event_id(first) != canonical_event_id(later)
