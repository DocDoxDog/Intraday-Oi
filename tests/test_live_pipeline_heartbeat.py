from datetime import datetime, timedelta, timezone

from scripts.check_live_pipeline_heartbeat import assess_live_pipeline_runs


def _now():
    return datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def _run(age=5, *, status="completed", conclusion="success", persistence="success", run_id=10, code_outdated=False):
    return {
        "run_id": run_id,
        "created_at": (_now() - timedelta(minutes=age)).isoformat(),
        "scrape_status": status,
        "scrape_conclusion": conclusion,
        "persistence_conclusion": persistence,
        "code_outdated": code_outdated,
    }


def test_recent_scrape_and_persistence_success_is_healthy():
    result = assess_live_pipeline_runs([_run()], now=_now())
    assert result.state == "HEALTHY"
    assert result.dispatch_required is False
    assert result.run_id == 10


def test_recent_in_progress_scrape_is_not_duplicated():
    result = assess_live_pipeline_runs(
        [_run(age=12, status="in_progress", conclusion="", persistence="")],
        now=_now(),
    )
    assert result.state == "IN_PROGRESS"
    assert result.dispatch_required is False


def test_failed_scrape_requests_recovery_even_if_an_older_run_succeeded():
    result = assess_live_pipeline_runs([
        _run(age=3, conclusion="failure", persistence="failure", run_id=11),
        _run(age=8, run_id=10),
    ], now=_now())
    assert result.state == "SCRAPE_FAILED"
    assert result.dispatch_required is True


def test_persistence_gate_failure_requests_recovery():
    result = assess_live_pipeline_runs([
        _run(age=4, persistence="failure"),
    ], now=_now())
    assert result.state == "PERSISTENCE_DEGRADED"
    assert result.dispatch_required is True


def test_success_without_persistence_confirmation_is_not_healthy():
    result = assess_live_pipeline_runs([
        _run(age=4, persistence=""),
    ], now=_now())
    assert result.dispatch_required is True


def test_stale_last_success_requests_recovery():
    result = assess_live_pipeline_runs([_run(age=31)], now=_now())
    assert result.state == "STALE"
    assert result.dispatch_required is True


def test_skipped_scrape_jobs_are_ignored_when_original_heartbeat_skips():
    result = assess_live_pipeline_runs([
        {**_run(age=1), "scrape_status": "skipped", "scrape_conclusion": "skipped"},
    ], now=_now())
    assert result.state == "NO_HISTORY"
    assert result.dispatch_required is True


def test_missing_or_invalid_run_history_fails_closed():
    result = assess_live_pipeline_runs([{"created_at": "not-a-time"}], now=_now())
    assert result.state == "NO_HISTORY"
    assert result.dispatch_required is True



def test_recent_success_with_outdated_critical_code_requests_one_recovery():
    result = assess_live_pipeline_runs(
        [_run(age=4, code_outdated=True)],
        now=_now(),
    )
    assert result.state == "CODE_OUTDATED"
    assert result.dispatch_required is True
    assert result.run_id == 10


def test_current_pipeline_code_with_successful_persistence_is_healthy():
    result = assess_live_pipeline_runs(
        [_run(age=4, code_outdated=False)],
        now=_now(),
    )
    assert result.state == "HEALTHY"
    assert result.dispatch_required is False


def test_outdated_code_does_not_duplicate_an_active_scrape():
    result = assess_live_pipeline_runs(
        [_run(age=4, status="in_progress", conclusion="", persistence="", code_outdated=True)],
        now=_now(),
    )
    assert result.state == "IN_PROGRESS"
    assert result.dispatch_required is False
