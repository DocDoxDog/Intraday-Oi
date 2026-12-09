def _parsed():
    return {
        "observed_at": "2026-12-09T14:18:00+00:00",
        "cfd_price": 3795.12,
        "future_price": 3804.00,
        "basis_diff": 8.88,
        "vol": 29.69,
        "dte": 0.19,
        "raw_series": {
            "market_state": {
                "levels": {"support_current": 3761.12, "resistance_current": 3786.12},
                "decision": {"structural_bias": "BULLISH"},
                "liquidity": {"gate": "WAITING", "preferred_event": "SELL_SIDE_SWEEP"},
                "gamma": {
                    "net_gex": 134_470_000,
                    "gamma_flip": 3722.87,
                    "put_wall": 3761.12,
                    "call_wall": 3801.12,
                },
                "flow": {"oi_change_put": 407, "oi_change_call": 297},
            },
            "market_psychology": {
                "state": "BREAK_ACCEPT_UP",
                "players": {
                    "strongest": {
                        "hypothesis": "CALL_POSITIONING_VALIDATED",
                        "read": "ราคาเริ่มรับเหนือ Call Wall",
                        "confirm_with": "รีเทสต์แล้วไม่หลุด",
                        "invalidate_with": "กลับต่ำกว่า Call Wall",
                    },
                    "market_game": {
                        "read": "Call และ Put ยังเพิ่มพร้อมกัน",
                        "our_action": "รอ price + IV + wall response",
                    },
                },
            },
        },
    }


def test_card1_is_four_section_synthesis_with_psychology():
    from src.customer_briefing import render_market_commentary

    text = render_market_commentary(_parsed(), {})
    assert "<b>โครงสร้างราคาและสภาพคล่อง</b>" in text
    assert "<b>มุมมองออปชันและภาวะ Gamma</b>" in text
    assert "<b>จิตวิทยาตลาดและกับดักรายย่อย</b>" in text
    assert "<b>กลยุทธ์การเข้าทำและเงื่อนไขความเสี่ยง</b>" in text
    assert "ข้อมูล OI เป็นยอดสะสมที่เผยแพร่ ใช้ประเมินแนวปะทะร่วมกับพฤติกรรมราคาเท่านั้น" in text
    assert "inventory ของ dealer" not in text


def test_active_card2_is_management_update_not_new_pending_plan():
    from src.customer_briefing import render_trade_plan

    parsed = _parsed()
    parsed["raw_series"]["active_trade_state"] = {
        "plan_id": "plan-1",
        "status": "TP1_SECURED",
        "side": "LONG",
        "entry": 3786.12,
        "original_stop": 3773.62,
        "active_stop": 3786.12,
        "targets": [3791.12, 3796.12, 3801.12, 3806.12],
        "rr": [0.4, 0.8, 1.2, 1.6],
        "hit_tps": [1],
        "current_price": 3795.12,
        "unrealized_points": 9.0,
        "unrealized_r": 0.72,
    }
    text = render_trade_plan(parsed, {"trade_plan": {"execution_plan": {"active_trade_state": parsed["raw_series"]["active_trade_state"]}}})
    assert "🔄 ACTIVE TRADE UPDATE — XAUUSD" in text
    assert "Original SL" in text
    assert "Updated SL" in text
    assert "TP1" in text and "✅ HIT" in text
    assert "BUY STOP" not in text
