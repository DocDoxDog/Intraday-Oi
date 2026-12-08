from src.telegram import _format_trade_plan_message


def _wait_range_ai():
    return {
        "valid_until_label": "08 Dec 2026 07:45",
        "trade_plan": {
            "execution_plan": {
                "preferred_setup": "WAIT_RANGE",
                "trade_permission": "PLACE_PENDING_ORDERS",
                "primary_setup": {"route": "WAIT_RANGE", "side": "WAIT", "state": "WAIT"},
                "pending_orders": [
                    {"route": "BUY_SUPPORT", "side": "LONG_SUPPORT", "order_type": "BUY_LIMIT",
                     "entry": 3770.24, "stop": 3760.24, "targets": [3790.24, 3810.24],
                     "rr": [2.0], "risk_status": "PASS"},
                    {"route": "SELL_REJECTION", "side": "SHORT", "order_type": "SELL_LIMIT",
                     "entry": 3790.24, "stop": 3800.24, "targets": [3770.24, 3750.24],
                     "rr": [2.0], "risk_status": "PASS"},
                    {"route": "BUY_BREAKOUT", "side": "LONG", "order_type": "BUY_STOP",
                     "entry": 3790.24, "stop": 3770.24, "targets": [3810.24, 3830.24],
                     "rr": [2.0], "risk_status": "PASS"},
                    {"route": "SELL_BREAKDOWN", "side": "SHORT", "order_type": "SELL_STOP",
                     "entry": 3770.24, "stop": 3790.24, "targets": [3750.24, 3730.24],
                     "rr": [2.0], "risk_status": "PASS"},
                ],
            }
        },
    }


def test_telegram_wait_range_renders_all_conditional_routes():
    text = _format_trade_plan_message({}, _wait_range_ai())
    assert "WAIT RANGE" in text
    for order_type in ("BUY_LIMIT", "SELL_LIMIT", "BUY_STOP", "SELL_STOP"):
        assert order_type in text
    assert "ยังไม่เลือก BUY/SELL เป็นทิศทางหลัก" in text
    assert "เงื่อนไข:" in text


def test_telegram_wait_range_never_falls_back_to_single_direction():
    ai = _wait_range_ai()
    ai["trade_plan"]["execution_plan"]["pending_orders"] = []
    text = _format_trade_plan_message({}, ai)
    assert "WAIT RANGE" in text
    assert "ยังไม่มี geometry สำหรับ pending order" in text
    assert "SELL — ต้านไม่ผ่าน" not in text
