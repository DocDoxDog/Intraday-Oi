from src.plan_lifecycle_delivery import (
    render_telegram_lifecycle_update,
    render_discord_lifecycle_update,
    build_discord_lifecycle_payload,
)


def test_paper_path_lifecycle_never_claims_a_broker_fill_or_tp_close():
    state = {
        "plan_id": "plan-abcdef123456",
        "status": "RUNNING",
        "execution_mode": "OHLC_TRIGGER_PROXY",
        "broker_confirmed": False,
        "entry": 2650.0,
        "entry_hit_at": "2026-12-26T03:00:00+00:00",
        "current_price": 2660.0,
        "hit_tps": [1],
        "lifecycle_event": {
            "plan_id": "plan-abcdef123456",
            "event_type": "TP1_HIT",
            "event_key": "TP1_HIT:paper",
            "previous_status": "RUNNING",
            "new_status": "TP1_HIT",
            "evidence": {"execution_mode": "OHLC_TRIGGER_PROXY", "broker_confirmed": False},
        },
    }
    message = render_telegram_lifecycle_update(state)
    payload = build_discord_lifecycle_payload(state)

    assert "PAPER PATH ONLY" in message
    assert "ยังไม่ยืนยันการปิดจริง" in message
    assert "ไม่มี Broker Order ID" in message
    assert "BROKER_CONFIRMED" not in payload["execution_mode"]
    assert payload["broker_confirmed"] is False


def test_broker_confirmed_lifecycle_shows_fill_reference_and_actual_ids():
    state = {
        "plan_id": "plan-abcdef123456",
        "status": "RUNNING",
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": True,
        "entry": 2650.0,
        "avg_fill_price": 2651.25,
        "first_fill_at": "2026-12-26T03:01:12+00:00",
        "filled_volume": 0.5,
        "broker_order_id": "10001",
        "broker_position_id": "50001",
        "current_price": 2658.0,
        "r_multiple": None,
        "lifecycle_event": {
            "plan_id": "plan-abcdef123456",
            "event_type": "ENTRY_CONFIRMED",
            "event_key": "ENTRY_CONFIRMED:broker",
            "previous_status": "PENDING",
            "new_status": "RUNNING",
            "evidence": {"execution_mode": "BROKER_CONFIRMED", "broker_confirmed": True},
        },
    }
    message = render_telegram_lifecycle_update(state)
    payload = build_discord_lifecycle_payload(state)

    assert "Broker ยืนยันการ Fill" in message
    assert "Fill เฉลี่ย 2,651.25" in message
    assert "10001" in message and "50001" in message
    assert "BROKER_CONFIRMED" in message
    assert payload["avg_fill_price"] == 2651.25
    assert payload["broker_confirmed"] is True


def test_broker_tp_message_requires_a_matched_broker_tp_deal():
    state = {
        "plan_id": "plan-abcdef123456",
        "status": "PARTIALLY_CLOSED",
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": True,
        "side": "LONG",
        "broker_order_id": "10002",
        "broker_position_id": "50002",
        "avg_entry_price": 2651.25,
        "avg_exit_price": 2660.00,
        "first_fill_at": "2026-12-26T03:01:12+00:00",
        "initial_volume": 1.0,
        "closed_volume": 0.25,
        "open_volume": 0.75,
        "realized_net_pnl": 21.50,
        "currency": "USD",
        "executed_targets": [],
        "lifecycle_event": {
            "plan_id": "plan-abcdef123456",
            "event_type": "TP1_HIT",
            "event_key": "TP1_HIT:unmatched",
            "previous_status": "RUNNING",
            "new_status": "PARTIALLY_CLOSED",
            "evidence": {"execution_mode": "BROKER_CONFIRMED", "broker_confirmed": True},
        },
    }
    message = render_telegram_lifecycle_update(state)
    assert "ยังจับคู่กับ TP ตามแผนไม่ได้" in message
    assert "Realized Net P&L 21.50 USD" in message
    assert "ปิดสะสม 0.25 lot" in message


def test_broker_tp_message_shows_confirmed_deal_and_remaining_volume():
    state = {
        "plan_id": "plan-abcdef123456",
        "status": "PARTIALLY_CLOSED",
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": True,
        "side": "LONG",
        "broker_order_id": "10003",
        "broker_position_id": "50003",
        "avg_entry_price": 2651.25,
        "avg_exit_price": 2660.01,
        "first_fill_at": "2026-12-26T03:01:12+00:00",
        "initial_volume": 1.0,
        "closed_volume": 0.25,
        "open_volume": 0.75,
        "realized_net_pnl": 21.50,
        "currency": "USD",
        "executed_targets": [{
            "target_index": 1,
            "avg_executed_price": 2660.01,
            "executed_volume": 0.25,
            "deal_count": 1,
            "first_executed_at": "2026-12-26T03:15:01+00:00",
            "broker_deal_ids": ["deal-tp1"],
        }],
        "lifecycle_event": {
            "plan_id": "plan-abcdef123456",
            "event_type": "TP1_HIT",
            "event_key": "TP1_HIT:matched",
            "previous_status": "RUNNING",
            "new_status": "PARTIALLY_CLOSED",
            "evidence": {"execution_mode": "BROKER_CONFIRMED", "broker_confirmed": True},
        },
    }
    message = render_telegram_lifecycle_update(state)
    payload = build_discord_lifecycle_payload(state)

    assert "Broker ยืนยันการปิดที่ TP1" in message
    assert "TP1: 2,660.01" in message
    assert "ปิด 0.25 lot" in message
    assert "คงเหลือ 0.75 lot" in message
    assert payload["executed_targets"][0]["broker_deal_ids"] == ["deal-tp1"]



def test_discord_renderer_distinguishes_broker_order_ack_without_fill():
    state = {
        "plan_id": "plan-order-123456",
        "status": "WORKING",
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": False,
        "broker_order_reported": True,
        "broker_order_id": "order-7001",
        "client_order_id": "client-plan-1",
        "requested_volume": 0.5,
        "filled_volume": 0.0,
        "remaining_volume": 0.5,
        "lifecycle_event": {
            "plan_id": "plan-order-123456",
            "event_type": "ORDER_ACCEPTED",
            "event_key": "ORDER_ACCEPTED:7001",
            "previous_status": "SUBMITTED",
            "new_status": "WORKING",
            "evidence": {"execution_mode": "BROKER_CONFIRMED", "broker_confirmed": False},
        },
    }
    message = render_discord_lifecycle_update(state)
    assert "BROKER ORDER REPORTED" in message
    assert "Awaiting Fill" in message
    assert "order-7001" in message
    assert "Filled: 0.0" in message
    assert "PAPER PATH ONLY" not in message
    assert "Position Fill: NOT CONFIRMED" in message


def test_discord_renderer_does_not_claim_tp_without_matching_deal():
    state = {
        "plan_id": "plan-order-123456",
        "status": "PARTIALLY_CLOSED",
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": True,
        "broker_order_id": "order-7002",
        "broker_position_id": "position-8001",
        "avg_entry_price": 2650.0,
        "initial_volume": 1.0,
        "closed_volume": 0.25,
        "open_volume": 0.75,
        "realized_net_pnl": 21.5,
        "currency": "USD",
        "executed_targets": [],
        "lifecycle_event": {
            "plan_id": "plan-order-123456",
            "event_type": "TP1_HIT",
            "event_key": "TP1_HIT:unmatched",
            "previous_status": "OPEN",
            "new_status": "PARTIALLY_CLOSED",
            "evidence": {"execution_mode": "BROKER_CONFIRMED", "broker_confirmed": True},
        },
    }
    message = render_discord_lifecycle_update(state)
    assert "Could not match planned TP" in message
    assert "order-7002" in message
    assert "position-8001" in message
    assert "Realized net P&L: 21.5 USD" in message



def test_position_snapshot_without_deal_history_does_not_invent_fill_time():
    state = {
        "plan_id": "plan-snapshot-123456",
        "status": "OPEN",
        "execution_mode": "BROKER_CONFIRMED",
        "broker_confirmed": True,
        "fill_deal_confirmed": False,
        "snapshot_confirmed": True,
        "fill_time_status": "POSITION_SNAPSHOT_ONLY",
        "broker_position_id": "position-9001",
        "avg_entry_price": 2642.5,
        "initial_volume": 0.3,
        "open_volume": 0.3,
        "floating_pnl": 5.0,
        "currency": "USD",
        "lifecycle_event": {
            "plan_id": "plan-snapshot-123456",
            "event_type": "POSITION_SNAPSHOT",
            "event_key": "POSITION_SNAPSHOT:9001",
            "previous_status": "UNKNOWN",
            "new_status": "OPEN",
            "evidence": {"execution_mode": "BROKER_CONFIRMED", "broker_confirmed": True},
        },
    }

    telegram_message = render_telegram_lifecycle_update(state)
    discord_message = render_discord_lifecycle_update(state)

    assert "ยังไม่มีเวลา Fill จาก Deal" in telegram_message
    assert "ไม่พบประวัติ Deal เข้า" in telegram_message
    assert "BROKER SNAPSHOT CONFIRMED" in discord_message
    assert "first deal fill: NOT IN EVENT HISTORY" in discord_message
    assert "no realized trade outcome inferred" in discord_message
    assert "Avg entry: 2,642.50 | first fill:" not in discord_message
