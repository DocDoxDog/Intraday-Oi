from src.execution_lifecycle import arm_paper_order, fill_paper_order
from src.paper_execution import Quote


def _route(**extra):
    route = {
        "execution_ready": True,
        "risk": {"status": "PASS"},
        "side": "LONG",
        "entry_reference": 3980.0,
        "stop": 3977.0,
        "targets": [3986.0],
    }
    route.update(extra)
    return route


def test_paper_order_requires_execution_and_risk_gate():
    bad = arm_paper_order(
        {"execution_ready": True, "risk": {"status": "NO_TRADE"}},
        symbol="XAUUSD",
        order_id="1",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert bad.status == "REJECTED"
    assert bad.reason == "RISK_GATE_NOT_PASS"


def test_explicit_wait_trade_permission_blocks_paper_order():
    blocked = arm_paper_order(
        _route(trade_permission="WAIT_CONFIRMATION"),
        symbol="XAUUSD",
        order_id="2",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert blocked.status == "REJECTED"
    assert blocked.reason == "TRADE_PERMISSION_NOT_ALLOWED"


def test_pending_order_permission_can_arm_only_a_paper_order():
    armed = arm_paper_order(
        _route(trade_permission="PLACE_PENDING_ORDERS"),
        symbol="XAUUSD",
        order_id="3",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert armed.status == "ARMED"
    assert armed.order is not None


def test_legacy_route_without_permission_keeps_paper_only_fallback():
    armed = arm_paper_order(
        _route(),
        symbol="XAUUSD",
        order_id="4",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert armed.status == "ARMED"


def test_unmarketable_limit_is_reported_as_no_fill():
    route = _route(limit_price=3979.5)
    armed = arm_paper_order(
        route,
        symbol="XAUUSD",
        order_id="5",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert armed.order is not None

    result = fill_paper_order(
        armed.order,
        Quote("2026-11-20T10:00:00.200Z", 3979.9, 3980.1),
        latency_ms=200,
    )
    assert result["status"] == "NO_FILL"
    assert result["reason"] == "LIMIT_NOT_MARKETABLE"


def test_paper_order_can_fill_when_marketable_and_gates_pass():
    armed = arm_paper_order(
        _route(),
        symbol="XAUUSD",
        order_id="6",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert armed.status == "ARMED"
    result = fill_paper_order(
        armed.order,
        Quote("2026-11-20T10:00:00.200Z", 3979.9, 3980.1),
        latency_ms=200,
    )
    assert result["status"] == "FILLED"
    assert result["fill_price"] >= 3980.1


def test_paper_order_rejects_invalid_stop_target_geometry():
    blocked = arm_paper_order(
        _route(stop=3982.0, targets=[3986.0]),
        symbol="XAUUSD",
        order_id="7",
        quantity=0.1,
        submitted_at="2026-11-20T10:00:00Z",
    )
    assert blocked.status == "REJECTED"
    assert blocked.reason == "INVALID_ENTRY_STOP_TARGET_GEOMETRY"
