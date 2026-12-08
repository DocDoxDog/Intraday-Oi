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
    assert "SL <b>3,760.24</b>" not in text
    assert "TP1 <b>3,790.24</b>" not in text


def test_telegram_wait_range_never_falls_back_to_single_direction():
    ai = _wait_range_ai()
    ai["trade_plan"]["execution_plan"]["pending_orders"] = []
    text = _format_trade_plan_message({}, ai)
    assert "WAIT RANGE" in text
    assert "ยังไม่มี geometry สำหรับ pending order" in text
    assert "SELL — ต้านไม่ผ่าน" not in text


def test_telegram_pending_plan_hides_sl_tp_until_execution_gate():
    ai = {
        "valid_until_label": "08 Dec 2026 09:30",
        "trade_plan": {
            "execution_plan": {
                "preferred_setup": "BUY_BREAKOUT",
                "trade_permission": "PLACE_PENDING_ORDERS",
                "pending_orders": [
                    {
                        "route": "BUY_BREAKOUT",
                        "side": "LONG",
                        "order_type": "BUY_STOP",
                        "entry": 3799.99,
                        "stop": 3784.99,
                        "targets": [3810.00, 3825.00],
                        "risk_status": "WARNING",
                        "execution_ready": False,
                        "action": "เบรกและยืนเหนือโซน → รีเทสต์ไม่หลุด → BUY",
                    }
                ],
            }
        },
    }
    text = _format_trade_plan_message({}, ai)
    assert "BUY — เบรกแนวต้าน → รีเทสต์แล้วยืนได้" in text
    assert "คำสั่งรอ: <b>BUY_STOP</b> ที่ <b>3,799.99</b>" in text
    assert "ทางเข้า: เบรกต้าน → รีเทสต์แล้วไม่หลุด → M5 ทำโครงสร้างขึ้นต่อ" in text
    assert "ยังไม่ส่ง Entry/SL/TP จนกว่าเงื่อนไขราคากับ Risk Gate จะผ่านครบ" in text
    assert "SL <b>3,784.99</b>" not in text
    assert "TP1 <b>3,810.00</b>" not in text
