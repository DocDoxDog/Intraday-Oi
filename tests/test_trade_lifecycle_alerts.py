from __future__ import annotations


def test_lifecycle_alerts_emit_stable_entry_tp5_and_terminal_event_ids():
    from src.main import _trade_lifecycle_alerts

    state = {
        "plan_id": "sell-limit-1320",
        "status": "TP5",
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "entry": 3690.77,
        "original_stop": 3695.77,
        "active_stop": 3690.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "entry_hit_at": "2026-12-17T07:00:00+00:00",
        "hit_tps": [1, 5],
        "tp_hit_times": {
            "1": "2026-12-17T07:05:00+00:00",
            "5": "2026-12-17T07:20:00+00:00",
        },
        "expires_at_ict": "17 Dec 2026 14:15",
    }

    first = _trade_lifecycle_alerts(state)
    second = _trade_lifecycle_alerts(state)

    ids = [item["event_id"] for item in first]
    assert ids == [
        "trade-plan:sell-limit-1320:ENTRY_TRIGGERED",
        "trade-plan:sell-limit-1320:TP1",
        "trade-plan:sell-limit-1320:TP5",
        "trade-plan:sell-limit-1320:CLOSED:TP5",
    ]
    assert [item["event_id"] for item in second] == ids
    assert "trigger proxy" in first[0]["message"]
    assert "Fill" in first[0]["message"]
    assert "17 Dec 2026 14:15" in first[-1]["message"]


def test_lifecycle_alerts_include_expiry_for_never_triggered_pending_plan():
    from src.main import _trade_lifecycle_alerts

    state = {
        "plan_id": "expired-sell-limit",
        "status": "EXPIRED",
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "entry": 3690.77,
        "original_stop": 3695.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "expires_at_ict": "17 Dec 2026 14:15",
    }

    alerts = _trade_lifecycle_alerts(state)

    assert len(alerts) == 1
    assert alerts[0]["event_id"] == "trade-plan:expired-sell-limit:CLOSED:EXPIRED"
    assert "แผนหมดอายุโดยยังไม่ถูกใช้" in alerts[0]["message"]
