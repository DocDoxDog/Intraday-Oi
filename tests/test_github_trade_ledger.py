from __future__ import annotations

import json


def test_active_trade_ledger_recovers_pending_sell_limit_with_five_targets(tmp_path):
    from src.github_trade_ledger import load_active_trade_state

    ledger = tmp_path / "active_order.json"
    ledger.write_text(json.dumps({
        "plan_id": "pending-sell-1320",
        "status": "PENDING",
        "order_type": "SELL_LIMIT",
        "created_at_ict": "2099-12-17T06:32:00+00:00",
        "expires_at_utc": "2099-12-17T07:15:00+00:00",
        "expires_at_ict": "17 Dec 2099 14:15",
        "entry": 3690.77,
        "original_sl": 3695.77,
        "active_sl": 3695.77,
        "targets": [
            {"level": "TP1", "price": 3685.77, "r": 1.0},
            {"level": "TP2", "price": 3680.77, "r": 2.0},
            {"level": "TP3", "price": 3677.02, "r": 2.75},
            {"level": "TP4", "price": 3675.77, "r": 3.0},
            {"level": "TP5", "price": 3665.77, "r": 5.0},
        ],
    }), encoding="utf-8")

    state = load_active_trade_state(ledger)

    assert state is not None
    assert state["status"] == "PENDING"
    assert state["side"] == "SHORT"
    assert state["entry"] == 3690.77
    assert state["original_stop"] == 3695.77
    assert state["targets"] == [3685.77, 3680.77, 3677.02, 3675.77, 3665.77]
    assert state["expires_at_ict"] == "17 Dec 2099 14:15"


def test_active_trade_ledger_marks_expired_pending_plan_without_entry_as_expired(tmp_path):
    from src.github_trade_ledger import load_active_trade_state

    ledger = tmp_path / "active_order.json"
    ledger.write_text(json.dumps({
        "plan_id": "old-pending",
        "status": "PENDING",
        "order_type": "SELL_LIMIT",
        "created_at_ict": "2020-12-17T06:32:00+00:00",
        "expires_at_utc": "2020-12-17T07:15:00+00:00",
        "entry": 100.0,
        "original_sl": 105.0,
        "targets": [{"level": "TP1", "price": 95.0}],
    }), encoding="utf-8")

    state = load_active_trade_state(ledger)

    assert state is not None
    assert state["status"] == "EXPIRED"
