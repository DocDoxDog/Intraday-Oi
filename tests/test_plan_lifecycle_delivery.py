from src.plan_lifecycle_delivery import render_telegram_lifecycle_update, build_discord_lifecycle_payload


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
    assert "Fill 2,651.25" in message
    assert "10001" in message and "50001" in message
    assert "BROKER_CONFIRMED" in message
    assert payload["avg_fill_price"] == 2651.25
    assert payload["broker_confirmed"] is True
