from datetime import datetime, timezone
from src.run_policy import load_run_policy

def test_15m_heartbeat_defaults_to_rolling_quarter_and_customer_delivery():
    policy = load_run_policy({}, datetime(2026, 12, 4, 10, 17, tzinfo=timezone.utc))
    assert policy.mode == "desk"
    assert policy.slot == "17:15"
    assert policy.notify is True
    assert policy.persist_chain is False
    assert policy.daily_checkpoint is False

def test_2330_heartbeat_automatically_persists_daily_oi_checkpoint():
    policy = load_run_policy({}, datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc))
    # 23:30 ICT = 16:30 UTC.
    assert policy.slot == "23:30"
    assert policy.notify is True
    assert policy.persist_chain is True
    assert policy.daily_checkpoint is True


def test_2330_checkpoint_accepts_delayed_heartbeat_but_not_next_slot():
    delayed = load_run_policy({}, datetime(2026, 12, 4, 16, 31, tzinfo=timezone.utc))
    last_minute = load_run_policy({}, datetime(2026, 12, 4, 16, 44, tzinfo=timezone.utc))
    next_slot = load_run_policy({}, datetime(2026, 12, 4, 16, 45, tzinfo=timezone.utc))

    assert delayed.daily_checkpoint is True
    assert last_minute.daily_checkpoint is True
    assert next_slot.daily_checkpoint is False

def test_explicit_reconcile_still_works():
    policy = load_run_policy(
        {"OI_RUN_MODE": "reconcile", "OI_REPORT_SLOT": "manual"},
        datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc),
    )
    assert policy.mode == "reconcile"
    assert policy.notify is True
    assert policy.persist_chain is True
    assert policy.daily_checkpoint is True

def test_scheduler_can_override_persistence_without_slot_payload():
    policy = load_run_policy(
        {"OI_RUN_MODE": "desk", "OI_PERSIST_CHAIN": "1", "OI_NOTIFY": "0"},
        datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc),
    )
    assert policy.notify is False
    assert policy.persist_chain is True

def test_weekly_recap_mode_is_normalized():
    policy = load_run_policy({"OI_RUN_MODE": "saturday_recap"}, datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc))
    assert policy.mode == "weekly_recap"
    assert policy.slot == "WEEKLY_RECAP"
    assert policy.persist_chain is False


def test_weekly_plan_mode_is_normalized():
    policy = load_run_policy({"OI_RUN_MODE": "sunday_plan"}, datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc))
    assert policy.mode == "weekly_plan"
    assert policy.slot == "WEEKLY_PLAN"
    assert policy.persist_chain is False


def test_daily_plan_mode_is_supported():
    policy = load_run_policy(
        {"OI_RUN_MODE": "daily_plan", "OI_REPORT_SLOT": "DAILY_PLAN"},
        datetime(2026, 12, 6, 1, 30, tzinfo=timezone.utc),
    )
    assert policy.mode == "daily_plan"
    assert policy.slot == "DAILY_PLAN"
    assert policy.notify is True
    assert policy.persist_chain is False



def test_malformed_daily_checkpoint_env_falls_back_to_safe_defaults():
    policy = load_run_policy(
        {
            "OI_DAILY_RECONCILE_HOUR": "oops",
            "OI_DAILY_RECONCILE_MINUTE": "nope",
        },
        datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc),
    )
    assert policy.persist_chain is True
    assert policy.daily_checkpoint is True


def test_chart_images_are_never_archived_even_when_environment_enables_it():
    policy = load_run_policy(
        {"OI_ARCHIVE_IMAGES": "1", "OI_RUN_MODE": "manual"},
        datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc),
    )
    assert policy.archive_images is False
    assert policy.as_dict()["image_archive"] == "IN_MEMORY_DELIVERY"
