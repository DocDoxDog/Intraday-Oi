from datetime import datetime, timezone
from src.run_policy import load_run_policy

def test_desk_defaults():
    policy = load_run_policy({"OI_RUN_MODE": "desk", "OI_REPORT_SLOT": "19:00"}, datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc))
    assert policy.mode == "desk"
    assert policy.slot == "19:00"
    assert policy.notify is True
    assert policy.persist_chain is False
    assert policy.archive_images is False

def test_reconcile_defaults():
    policy = load_run_policy({"OI_RUN_MODE": "reconcile", "OI_REPORT_SLOT": "23:30"}, datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc))
    assert policy.mode == "reconcile"
    assert policy.slot == "23:30"
    assert policy.notify is False
    assert policy.persist_chain is True
    assert policy.archive_images is False

def test_scheduler_can_override_flags():
    policy = load_run_policy({
        "OI_RUN_MODE": "desk", "OI_REPORT_SLOT": "22:30",
        "OI_NOTIFY": "0", "OI_PERSIST_CHAIN": "1", "OI_ARCHIVE_IMAGES": "1"
    })
    assert policy.notify is False
    assert policy.persist_chain is True
    assert policy.archive_images is True