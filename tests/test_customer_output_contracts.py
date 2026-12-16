from dataclasses import replace

from src.decision_object import (
    build_decision_object,
    render_market_analysis_card,
    render_trade_plan_card,
)
from src.market_analyst_v4 import render_customer_report


def _parsed():
    return {
        "observed_at": "2026-12-15T10:00:00+00:00",
        "cfd_price": 4300.0,
        "future_price": 4302.0,
        "raw_series": {
            "data_truth": "FRESH",
            "market_state": {
                "range": {"low": 4280.0, "high": 4320.0},
                "levels": {"support_current": 4280.0, "resistance_current": 4320.0},
                "gamma": {
                    "net_gex": 120000.0,
                    "gamma_flip": 4290.0,
                    "call_wall": 4320.0,
                    "put_wall": 4280.0,
                },
                "volatility": {"iv": 18.0, "rv_state": "NORMAL", "vol_regime": "NORMAL"},
                "data_health": {"status": "OK"},
                "analysis_audit": {"status": "PASS"},
            },
            "canonical_execution_plan": {
                "state": "WAIT",
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "LONG",
                    "order_type": "BUY_STOP",
                    "trigger": 4320.0,
                    "stop": 4290.0,
                    "targets": [4350.0, 4360.0, 4370.0, 4380.0, 4390.0],
                    "execution_ready": False,
                },
            },
        },
    }


def test_analysis_head_is_preserved_and_contains_no_execution_language():
    decision = build_decision_object(_parsed(), {})
    analysis = render_market_analysis_card(decision)

    assert "<b>OI BOT:</b>" in analysis
    assert f"📊 <b>XAUUSD MARKET ANALYSIS — {decision.as_of_ict} น.</b>" in analysis
    assert "คำสั่งตอนนี้" not in analysis
    assert "ความมั่นใจ" not in analysis
    for token in ("Entry:", "SL:", "TP1:", "TP2:", "TP3:", "TP4:", "TP5:", "TRIGGER", "BUY STOP", "SELL STOP"):
        assert token.lower() not in analysis.lower()


def test_trade_ticket_contains_only_validated_execution_fields_and_short_lived_metadata():
    decision = build_decision_object(_parsed(), {})
    ticket = render_trade_plan_card(decision)

    assert "TRADE TICKET" in ticket
    assert "Side: BUY" in ticket
    assert "Order type: BUY_STOP" in ticket
    assert "Entry: 4,320.00" in ticket
    assert "SL: 4,290.00" in ticket
    assert "TP1: 4,350.00" in ticket
    assert "TP5: 4,390.00" in ticket
    assert "Issued:" in ticket and "Expires:" in ticket
    for forbidden in ("เงื่อนไขเข้า", "ยกเลิก", "watch", "risk gate", "RR", "gamma", "OI"):
        assert forbidden.lower() not in ticket.lower()


def test_invalid_primary_geometry_emits_no_ticket():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"]["primary_setup"]["stop"] = 4330.0
    decision = build_decision_object(parsed, {})
    ticket = render_trade_plan_card(decision)
    assert "NO TRADE — TICKET VALIDATION FAILED" in ticket
    assert "Entry:" not in ticket and "SL:" not in ticket and "TP1:" not in ticket


def test_no_trade_or_degraded_data_emits_no_ticket():
    parsed = _parsed()
    parsed["raw_series"]["data_truth"] = "STALE"
    decision = build_decision_object(parsed, {})
    ticket = render_trade_plan_card(decision)
    assert "NO TRADE — DATA STALE" in ticket
    assert "Entry:" not in ticket and "SL:" not in ticket and "TP1:" not in ticket


def test_backup_is_omitted_unless_explicitly_ready_with_five_valid_targets():
    decision = build_decision_object(_parsed(), {})
    placeholder = {
        "is_ready": False,
        "direction": "SELL",
        "order_type": "SELL_STOP",
        "entry_price": 4280.0,
        "sl": 4310.0,
        "tp1": 4250.0,
        "tp2": 4240.0,
        "tp3": 4230.0,
        "tp4": 4220.0,
        "tp5": 4210.0,
    }
    no_backup = render_trade_plan_card(replace(decision, contingency_plan=placeholder))
    assert "BACKUP" not in no_backup

    ready = {**placeholder, "is_ready": True}
    with_backup = render_trade_plan_card(replace(decision, contingency_plan=ready))
    assert "BACKUP — CONTINGENCY ONLY" in with_backup
    assert "Side: SELL" in with_backup
    assert "TP5: 4,210.00" in with_backup


def test_live_customer_report_uses_safe_analysis_and_separate_ticket():
    decision = build_decision_object(_parsed(), {})
    parsed = _parsed()
    ai = {
        "_market_analyst_v3": {
            "narrative": {
                "market_analysis": (
                    "ภาพตลาดมีแนวโน้มแกว่งในกรอบและควรรอข้อมูลยืนยัน "
                    "Entry: 4320 SL: 4290 TP1: 4350 BUY STOP"
                )
            }
        }
    }
    analysis, ticket = render_customer_report(parsed, ai, decision)

    assert "<b>OI BOT:</b>" in analysis
    assert f"📊 <b>XAUUSD MARKET ANALYSIS — {decision.as_of_ict} น.</b>" in analysis
    assert "Entry:" not in analysis and "BUY STOP" not in analysis
    assert "TRADE TICKET" in ticket
    assert "Entry: 4,320.00" in ticket
