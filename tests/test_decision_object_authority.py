from decimal import Decimal

from src.decision_object import ImmutableDecisionObject


def test_immutable_authority_captures_five_targets_and_source_price_allowlist():
    lock = ImmutableDecisionObject.from_execution_plan(
        {
            "state": "ARMED",
            "trade_permission": "WAIT_CONFIRMATION",
            "primary_setup": {
                "side": "LONG",
                "route": "LONG_RECLAIM",
                "order_type": "BUY_LIMIT",
                "state": "ARMED",
                "entry": "4,290.00",
                "stop": "4270",
                "targets": [4310, 4320, 4330, 4340, 4350],
                "risk": {"status": "PASS"},
                "rr": [1, 1.5, 2, 2.5, 3],
            },
        },
        allowed_price_levels=[4280, 4320, "NaN", float("inf")],
    )

    assert lock.direction == "LONG"
    assert lock.order_type == "BUY_LIMIT"
    assert lock.entry_price == Decimal("4290")
    assert lock.stop_loss == Decimal("4270")
    assert lock.targets == tuple(Decimal(str(value)) for value in [4310, 4320, 4330, 4340, 4350])
    assert lock.risk_gate_status == "PASS"
    assert lock.execution_ready is False
    payload = lock.to_dict()
    assert payload["targets"] == ["4310", "4320", "4330", "4340", "4350"]
    assert payload["execution_ready"] is False
    assert "NaN" not in payload["allowed_price_levels"]
    assert "Infinity" not in payload["allowed_price_levels"]


def test_immutable_authority_does_not_promote_pending_risk_or_incomplete_plan():
    lock = ImmutableDecisionObject.from_execution_plan(
        {
            "trade_permission": "WAIT_RISK",
            "primary_setup": {
                "side": "SHORT",
                "order_type": "SELL_STOP",
                "state": "ARMED",
                "entry": 4300,
                "stop": 4320,
                "targets": [4280, 4270],
                "risk": {"status": "PENDING"},
            },
        }
    )

    assert lock.direction == "SHORT"
    assert lock.risk_gate_status == "BLOCKED"
    assert lock.execution_ready is False
    assert lock.targets[2:] == (None, None, None)


def test_immutable_authority_is_frozen():
    from dataclasses import FrozenInstanceError
    import pytest

    lock = ImmutableDecisionObject.from_execution_plan({})
    with pytest.raises(FrozenInstanceError):
        lock.direction = "LONG"
