from datetime import datetime, timezone

import pytest

from src.plan_lifecycle import (
    apply_transition,
    can_transition,
    event_key,
    make_transition,
    material_plan_change,
    outcome_bucket,
)


NOW = datetime(2026, 12, 21, 11, 47, tzinfo=timezone.utc)


def test_pending_to_triggered_is_deterministic_and_idempotent():
    plan = {"plan_id": "plan-1", "status": "PENDING"}
    first = make_transition(
        plan,
        "TRIGGERED",
        "TRIGGER_TOUCHED",
        NOW,
        price=3653.81,
        bar_time=NOW,
    )
    second = make_transition(
        plan,
        "TRIGGERED",
        "TRIGGER_TOUCHED",
        NOW,
        price=3653.81,
        bar_time=NOW,
    )

    assert first.event_key == second.event_key
    assert first.new_status == "TRIGGERED"
    updated = apply_transition(plan, first)
    assert updated["status"] == "TRIGGERED"
    assert updated["lifecycle_version"] == 2


def test_terminal_plan_cannot_transition_again():
    assert not can_transition("INVALIDATED", "PENDING")
    with pytest.raises(ValueError, match="invalid plan transition"):
        make_transition(
            {"plan_id": "plan-1", "status": "INVALIDATED"},
            "RUNNING",
            "ENTRY_CONFIRMED",
            NOW,
        )


def test_stale_transition_cannot_overwrite_projection():
    plan = {"plan_id": "plan-1", "status": "PENDING"}
    transition = make_transition(plan, "TRIGGERED", "TRIGGER_TOUCHED", NOW)
    current = {**plan, "status": "CONFIRMED"}
    with pytest.raises(ValueError, match="stale"):
        apply_transition(current, transition)


def test_event_key_changes_when_bar_evidence_changes():
    first = event_key("plan-1", "TP1_HIT", NOW, bar_time=NOW, price=3642.0)
    second = event_key("plan-1", "TP1_HIT", NOW, bar_time=NOW, price=3641.5)
    assert first != second


def test_material_change_does_not_create_new_plan_for_same_setup():
    current = {
        "side": "SELL",
        "route": "SHORT_BREAKDOWN",
        "order_type": "SELL_STOP",
        "entry": 3653.81,
        "stop": 3663.81,
        "targets": [3642.0, 3635.0],
    }
    same = {**current, "entry": 3653.815}
    changed = {**current, "entry": 3655.0}
    assert not material_plan_change(current, same)
    assert material_plan_change(current, changed)


def test_outcome_bucket_does_not_call_pre_entry_invalidation_a_loss():
    assert outcome_bucket("INVALIDATED", entry_hit=False) == "NO_TRADE"
    assert outcome_bucket("SL_HIT", entry_hit=True) == "LOSS"
    assert outcome_bucket("TP1_HIT", entry_hit=True) == "TARGET_REACHED"
    assert outcome_bucket("EXPIRED") == "NO_TRADE"
