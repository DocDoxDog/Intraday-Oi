from datetime import datetime, timezone

import pytest

from src.execution_monitor import (
    ExecutionEventError,
    aggregate_order_events,
    aggregate_position_events,
    normalize_execution_event,
)


def _event(event_id, event_type, **kwargs):
    payload = {
        "broker": "MT5",
        "account_alias": "exness-demo",
        "broker_event_id": event_id,
        "event_type": event_type,
        "occurred_at": "2026-12-26T10:00:00+07:00",
        "instrument": "XAUUSDm",
        **kwargs,
    }
    return normalize_execution_event(payload)


def test_broker_event_requires_explicit_id_and_timezone():
    base = {
        "broker": "MT5",
        "account_alias": "exness-demo",
        "event_type": "ORDER_ACCEPTED",
        "occurred_at": "2026-12-26T10:00:00+07:00",
        "instrument": "XAUUSDm",
        "broker_order_id": "1001",
    }
    with pytest.raises(ExecutionEventError, match="broker_event_id"):
        normalize_execution_event(base)
    with pytest.raises(ExecutionEventError, match="timezone"):
        normalize_execution_event({**base, "broker_event_id": "e1", "occurred_at": "2026-12-26T10:00:00"})


def test_order_fill_average_and_partial_to_full_progression():
    events = [
        _event("submitted-1", "ORDER_SUBMITTED", broker_order_id="1001", requested_volume=1.0, side="LONG", order_type="BUY_LIMIT"),
        _event("accepted-1", "ORDER_ACCEPTED", broker_order_id="1001", requested_volume=1.0, side="LONG", order_type="BUY_LIMIT"),
        _event("deal-1", "DEAL", broker_order_id="1001", broker_position_id="5001", broker_deal_id="d1",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=0.4, price=2650.0),
        _event("deal-2", "DEAL", broker_order_id="1001", broker_position_id="5001", broker_deal_id="d2",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=0.6, price=2652.0,
               occurred_at="2026-12-26T10:01:00+07:00"),
    ]
    state = aggregate_order_events(events)
    assert state["status"] == "FILLED"
    assert state["filled_volume"] == pytest.approx(1.0)
    assert state["avg_fill_price"] == pytest.approx(2651.2)
    assert state["first_fill_at"] == "2026-12-26T03:00:00+00:00"
    assert state["broker_confirmed"] is True


def test_partial_exit_uses_broker_deal_volume_and_does_not_guess_tp():
    events = [
        _event("d-in-1", "DEAL", broker_order_id="1001", broker_position_id="5001", broker_deal_id="in1",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=1.0, price=2650.0),
        _event("d-out-1", "DEAL", broker_order_id="1002", broker_position_id="5001", broker_deal_id="out1",
               side="LONG", deal_side="SELL", deal_entry="OUT", volume=0.4, price=2660.0,
               reason="CLIENT", realized_profit=40.0, commission=-0.5),
    ]
    state = aggregate_position_events(events, targets=[2660.0, 2670.0], tick_size=0.01)
    assert state["status"] == "PARTIALLY_CLOSED"
    assert state["initial_volume"] == pytest.approx(1.0)
    assert state["open_volume"] == pytest.approx(0.6)
    assert state["closed_volume"] == pytest.approx(0.4)
    assert state["avg_entry_price"] == pytest.approx(2650.0)
    assert state["avg_exit_price"] == pytest.approx(2660.0)
    assert state["realized_net_pnl"] == pytest.approx(39.5)
    assert state["executed_targets"] == []


def test_tp_stage_requires_a_broker_tp_exit_near_a_planned_target():
    events = [
        _event("d-in", "DEAL", broker_order_id="1001", broker_position_id="5001", broker_deal_id="in",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=1.0, price=2650.0),
        _event("d-out-tp1", "DEAL", broker_order_id="1002", broker_position_id="5001", broker_deal_id="out",
               side="LONG", deal_side="SELL", deal_entry="OUT", volume=0.25, price=2660.01,
               reason="TP", realized_profit=25.0),
    ]
    state = aggregate_position_events(events, targets=[2660.0, 2670.0], tick_size=0.01)
    assert state["status"] == "PARTIALLY_CLOSED"
    assert state["executed_targets"][0]["target_index"] == 1
    assert state["executed_targets"][0]["executed_volume"] == pytest.approx(0.25)


def test_position_snapshot_is_broker_evidence_but_does_not_invent_fill_time():
    snapshot = _event(
        "snapshot-1",
        "POSITION_SNAPSHOT",
        broker_position_id="5001",
        side="SHORT",
        position_volume=0.5,
        avg_entry_price=2665.0,
        floating_pnl=12.0,
    )
    state = aggregate_position_events([snapshot])
    assert state["status"] == "OPEN"
    assert state["broker_confirmed"] is True
    assert state["avg_entry_price"] == pytest.approx(2665.0)
    assert state["first_fill_at"] is None


def test_order_with_partial_fill_then_cancel_keeps_partial_cancel_state():
    events = [
        _event("accepted", "ORDER_ACCEPTED", broker_order_id="2001", requested_volume=1.0, side="LONG"),
        _event("partial-in", "DEAL", broker_order_id="2001", broker_position_id="6001", broker_deal_id="p1",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=0.4, price=2650.0),
        _event("cancel", "ORDER_CANCELLED", broker_order_id="2001", requested_volume=1.0, side="LONG",
               occurred_at="2026-12-26T10:02:00+07:00"),
    ]
    state = aggregate_order_events(events)
    assert state["status"] == "PARTIALLY_FILLED_CANCELLED"
    assert state["filled_volume"] == pytest.approx(0.4)
    assert state["remaining_volume"] == pytest.approx(0.6)


def test_order_submission_can_be_recorded_before_broker_assigns_order_id():
    event = _event(
        "submit-client-only",
        "ORDER_SUBMITTED",
        client_order_id="client-plan-77",
        requested_volume=0.25,
        side="LONG",
        order_type="BUY_LIMIT",
    )
    assert event["broker_order_id"] is None
    assert event["client_order_id"] == "client-plan-77"
    assert event["event_type"] == "ORDER_SUBMITTED"


def test_order_acceptance_still_requires_a_broker_order_id():
    with pytest.raises(ExecutionEventError, match="requires broker_order_id"):
        _event(
            "accepted-without-id",
            "ORDER_ACCEPTED",
            client_order_id="client-plan-77",
            requested_volume=0.25,
            side="LONG",
        )


def test_stop_out_reason_is_not_mislabeled_as_planned_stop_loss():
    event = _event(
        "deal-stop-out",
        "DEAL",
        broker_order_id="4001",
        broker_position_id="9001",
        broker_deal_id="deal-so",
        side="LONG",
        deal_side="SELL",
        deal_entry="OUT",
        volume=0.25,
        price=2600.0,
        reason="SO",
    )
    assert event["reason"] == "STOP_OUT"


def test_fill_without_requested_total_does_not_claim_partial_or_full():
    events = [
        _event("deal-unknown-total", "DEAL", broker_order_id="2002", broker_position_id="6002", broker_deal_id="p1",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=0.4, price=2650.0),
    ]
    state = aggregate_order_events(events)
    assert state["status"] == "FILL_REPORTED_TOTAL_UNKNOWN"
    assert state["filled_volume"] == pytest.approx(0.4)
    assert state["remaining_volume"] is None


def test_multiple_broker_tp_deals_aggregate_one_target_without_losing_deal_count():
    events = [
        _event("in", "DEAL", broker_order_id="3001", broker_position_id="7001", broker_deal_id="in",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=1.0, price=2650.0),
        _event("tp-a", "DEAL", broker_order_id="3002", broker_position_id="7001", broker_deal_id="out-a",
               side="LONG", deal_side="SELL", deal_entry="OUT", volume=0.2, price=2660.0,
               reason="TAKE_PROFIT", realized_profit=20.0),
        _event("tp-b", "DEAL", broker_order_id="3003", broker_position_id="7001", broker_deal_id="out-b",
               side="LONG", deal_side="SELL", deal_entry="OUT", volume=0.3, price=2660.01,
               reason="DEAL_REASON_TP", realized_profit=30.0,
               occurred_at="2026-12-26T10:02:00+07:00"),
    ]
    state = aggregate_position_events(events, targets=[2660.0, 2670.0], tick_size=0.01)
    tp1 = state["executed_targets"][0]
    assert tp1["target_index"] == 1
    assert tp1["executed_volume"] == pytest.approx(0.5)
    assert tp1["deal_count"] == 2
    assert tp1["broker_deal_ids"] == ["out-a", "out-b"]


def test_exit_volume_over_recorded_entry_is_flagged_not_silently_clamped_as_valid():
    events = [
        _event("d-in", "DEAL", broker_order_id="1001", broker_position_id="5001", broker_deal_id="in",
               side="LONG", deal_side="BUY", deal_entry="IN", volume=0.2, price=2650.0),
        _event("d-out", "DEAL", broker_order_id="1002", broker_position_id="5001", broker_deal_id="out",
               side="LONG", deal_side="SELL", deal_entry="OUT", volume=0.5, price=2640.0),
    ]
    state = aggregate_position_events(events)
    assert "EXIT_VOLUME_EXCEEDS_RECORDED_ENTRY_VOLUME" in state["reconciliation_flags"]
    assert state["status"] == "RECONCILIATION_REQUIRED"
