from datetime import datetime, timedelta, timezone

from src.scheduler_health import assess_external_scheduler


def test_external_scheduler_is_healthy_within_grace_window():
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    latest = (now - timedelta(minutes=15)).isoformat()

    result = assess_external_scheduler(latest, now=now)

    assert result.state == "HEALTHY"
    assert result.run_live is False
    assert result.age_minutes == 15.0


def test_external_scheduler_falls_back_after_grace_window():
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    latest = (now - timedelta(minutes=21)).isoformat()

    result = assess_external_scheduler(latest, now=now)

    assert result.state == "STALE"
    assert result.run_live is True
    assert result.age_minutes == 21.0


def test_external_scheduler_at_exact_grace_boundary_is_still_healthy():
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    latest = (now - timedelta(minutes=20)).isoformat()

    result = assess_external_scheduler(latest, now=now)

    assert result.state == "HEALTHY"
    assert result.run_live is False


def test_missing_external_dispatch_history_fails_over():
    result = assess_external_scheduler(None)

    assert result.state == "NO_HISTORY"
    assert result.run_live is True
    assert result.age_minutes is None


def test_invalid_or_timezone_naive_dispatch_timestamp_fails_over():
    invalid = assess_external_scheduler("not-a-timestamp")
    naive = assess_external_scheduler("2026-12-27T12:00:00")

    assert invalid.state == "INVALID_TIMESTAMP"
    assert invalid.run_live is True
    assert naive.state == "INVALID_TIMESTAMP"
    assert naive.run_live is True


def test_future_dispatch_timestamp_is_clamped_to_zero_age():
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    latest = (now + timedelta(minutes=2)).isoformat()

    result = assess_external_scheduler(latest, now=now)

    assert result.state == "HEALTHY"
    assert result.run_live is False
    assert result.age_minutes == 0.0
