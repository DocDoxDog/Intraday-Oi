from __future__ import annotations

from src.trade_plan_journal import _insert_pending_plan


class _InsertQuery:
    def __init__(self, client):
        self.client = client
        self.rows = None

    def insert(self, rows):
        self.rows = rows
        self.client.inserted = rows
        return self

    def execute(self):
        return type("Result", (), {"data": self.rows})()


class _Client:
    def __init__(self):
        self.inserted = None

    def table(self, _name):
        return _InsertQuery(self)


def _parsed(*, quality="FRESH"):
    return {
        "observed_at": "2026-12-17T06:32:00+00:00",
        "cfd_price": 3679.07,
        "future_price": 3698.30,
        "delivery_price_snapshot": {
            "quality_status": quality,
            "price": 3680.89,
        },
        "raw_series": {
            "late_price_refresh": {
                "new_entries_allowed": quality == "FRESH",
                "reason": None if quality == "FRESH" else "PRICE_MOVED_AFTER_ANALYSIS",
            },
            "market_state": {
                "decision": {"structural_bias": "BEARISH"},
                "regime": {"state": "RANGE"},
            },
        },
    }


def _execution(*, permission="PLACE_PENDING_ORDERS"):
    order = {
        "role": "PRIMARY",
        "side": "SHORT",
        "route": "SHORT_REJECTION",
        "order_type": "SELL_LIMIT",
        "entry": 3690.77,
        "stop": 3695.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "rr": [1.0, 2.0, 2.75, 3.0, 5.0],
    }
    return {
        "state": "WAIT",
        "trade_permission": permission,
        "primary_setup": {**order, "trade_permission": permission},
        "pending_orders": [order],
    }


def test_moved_spot_reference_cannot_create_new_pending_journal_plan():
    client = _Client()
    parsed = _parsed(quality="MOVED_AFTER_ANALYSIS")

    result = _insert_pending_plan(client, parsed, _execution())

    assert result is None
    assert client.inserted is None
    assert parsed["raw_series"]["trade_plan_insert_gate"]["reason"] == "SPOT_REFERENCE_NOT_FRESH"


def test_wait_price_revalidation_permission_cannot_create_new_pending_plan():
    client = _Client()
    parsed = _parsed()

    result = _insert_pending_plan(
        client, parsed, _execution(permission="WAIT_PRICE_REVALIDATION")
    )

    assert result is None
    assert client.inserted is None
    assert parsed["raw_series"]["trade_plan_insert_gate"]["reason"] == (
        "EXECUTION_PERMISSION_NOT_PLACE_PENDING_ORDERS"
    )


def test_missing_spot_snapshot_fails_closed_for_new_pending_plan():
    client = _Client()
    parsed = _parsed()
    parsed.pop("delivery_price_snapshot")

    result = _insert_pending_plan(client, parsed, _execution())

    assert result is None
    assert client.inserted is None
    assert parsed["raw_series"]["trade_plan_insert_gate"]["price_quality"] == "MISSING"


def test_fresh_spot_and_explicit_pending_permission_can_persist_five_targets():
    client = _Client()
    parsed = _parsed()

    result = _insert_pending_plan(client, parsed, _execution())

    assert result is not None
    assert client.inserted is not None
    assert result["status"] == "PENDING"
    assert len(result["targets"]) == 5
    assert result["outcome_snapshot"]["expires_at_ict"] == "17 Dec 2026 14:15"
