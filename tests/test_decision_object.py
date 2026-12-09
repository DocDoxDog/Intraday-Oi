from __future__ import annotations

from src.decision_object import (
    DecisionObject,
    build_decision_object,
    render_market_analysis_card,
    render_trade_plan_card,
)


def _parsed(*, truth: str | None = None) -> dict:
    raw = {
        "market_state": {
            "range": {"low": 3781.33, "high": 3791.33},
            "levels": {
                "support_current": 3781.33,
                "resistance_current": 3791.33,
                "support_deep": 3775.00,
                "resistance_far": 3816.33,
            },
            "gamma": {
                "net_gex": 30_380_000,
                "gamma_flip": 3511.33,
                "call_wall": 3796.00,
                "put_wall": 3776.33,
            },
            "volatility": {
                "iv": 43.20,
                "rv_state": "NORMAL",
                "vol_regime": "CONTRACTION",
            },
            "data_health": {"status": "OK"},
            "analysis_audit": {"status": "PASS"},
        },
        "canonical_execution_plan": {
            "state": "WAIT",
            "trade_permission": "WAIT_CONFIRMATION",
            "primary_setup": {
                "side": "LONG",
                "trigger": 3791.33,
                "stop": 3786.33,
                "targets": [3801.33, 3806.33, 3811.33, 3816.33],
                "max_chase": 3792.80,
                "execution_ready": False,
            },
            "hard_invalidation": 3775.00,
        },
    }
    if truth:
        raw["data_truth"] = truth
    return {
        "observed_at": "2026-12-09T17:04:00+00:00",
        "cfd_price": 3785.53,
        "future_price": 3809.20,
        "basis_diff": 23.67,
        "vol": 43.20,
        "dte": 1.06,
        "raw_series": raw,
        "news_context": [],
    }


def test_one_decision_object_drives_both_cards_without_contradiction():
    parsed = _parsed()
    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)
    trade = render_trade_plan_card(decision)

    assert decision.action == "WAIT"
    assert "คำสั่งระบบ: WAIT" in analysis
    assert "สถานะ: WAIT" in trade
    assert "/100" not in analysis
    assert "SL:" not in analysis
    assert "TP1:" not in analysis
    assert "BUY STOP" not in analysis
    assert "SELL STOP" not in analysis
    assert "ห้ามไล่ราคา" not in analysis


def test_card_one_contains_no_execution_fields_or_raw_state():
    decision = build_decision_object(_parsed(), {})
    text = render_market_analysis_card(decision)

    forbidden = (
        "SL:", "TP1:", "TP2:", "TP3:", "TP4:",
        "BUY STOP", "SELL STOP", "ห้ามไล่ราคา",
        "{", "}", "version=", "regime=", "bias=", "53/100",
        "SMC", "Wyckoff", "CRT", "Elliott", "MSNR", "ORB",
        "CISD", "BSL/SSL", "FVG", "BOS", "CHoCH",
        "Positive Gamma", "Negative Gamma",
    )
    for token in forbidden:
        assert token.lower() not in text.lower()


def test_card_two_is_concise_and_does_not_duplicate_analysis():
    decision = build_decision_object(_parsed(), {})
    text = render_trade_plan_card(decision)

    assert "🎯 XAUUSD TRADE PLAN" in text
    assert "โครงสร้าง Options / OI / Volatility" not in text
    assert "โครงสร้างราคาและโมเมนตัม" not in text
    assert "SL:" in text
    assert "TP1:" in text
    assert "BUY STOP" not in text
    assert "{ " not in text


def test_stale_data_fails_closed_and_suppresses_execution():
    parsed = _parsed(truth="STALE")
    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)
    trade = render_trade_plan_card(decision)

    assert decision.action == "NO TRADE"
    assert "NO TRADE" in analysis
    assert "NO TRADE" in trade
    assert "Entry:" not in trade
    assert "SL:" not in trade
    assert "TP1:" not in trade


def test_invalid_data_fails_closed():
    parsed = _parsed(truth="INVALID")
    decision = build_decision_object(parsed, {})

    assert decision.action == "NO TRADE"
    assert render_trade_plan_card(decision).count("NO TRADE") >= 1


def test_combined_wall_is_preserved_as_one_structural_zone():
    parsed = _parsed()
    parsed["raw_series"]["market_state"]["gamma"]["call_wall"] = 3776.33
    parsed["raw_series"]["market_state"]["gamma"]["put_wall"] = 3776.33

    decision = build_decision_object(parsed, {})

    assert decision.options["walls_combined"] is True
    assert any(
        item["role"] == "OI_ZONE" and item["label"] == "Call/Put Wall ซ้อนกัน"
        for item in decision.key_levels
    )


def test_no_trade_does_not_leak_raw_execution_fields_even_when_execution_exists():
    parsed = _parsed(truth="INVALID")
    decision = build_decision_object(parsed, {})
    text = render_trade_plan_card(decision)

    for token in ("BUY STOP", "SELL STOP", "Entry:", "SL:", "TP1:", "TP2:"):
        assert token not in text


def test_telegram_bundle_order_is_analysis_trade_news_then_charts(monkeypatch):
    import src.telegram as telegram

    order: list[str] = []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(telegram, "build_decision_object", lambda parsed, ai: build_decision_object(parsed, ai))
    monkeypatch.setattr(telegram, "render_market_analysis_card", lambda decision: "ANALYSIS")
    monkeypatch.setattr(telegram, "render_trade_plan_card", lambda decision: "TRADE")
    monkeypatch.setattr(telegram, "render_macro_news", lambda parsed, ai: "NEWS")
    monkeypatch.setattr(telegram, "_post_with_retry", lambda *args, **kwargs: order.append(kwargs["payload"]["text"]))
    monkeypatch.setattr(telegram, "_send_photo_with_fallback", lambda *args, **kwargs: order.append("CHART"))
    monkeypatch.setattr(telegram, "_prepare_telegram_photo", lambda value: (value, "x.png", "image/png"))

    parsed = _parsed()
    parsed["raw_series"]["news_event"] = {
        "customer_card_alert_actions": [{"headline": "Test event"}]
    }

    telegram.send(
        parsed,
        {},
        chat_ids=["123"],
        gamma_table_bytes=b"1",
    )

    assert order[:4] == ["ANALYSIS", "TRADE", "NEWS", "CHART"]


def test_runtime_quality_stale_issue_fails_closed_even_when_status_is_pass():
    parsed = _parsed()
    parsed["raw_series"]["runtime_quality"] = {
        "status": "PASS",
        "issues": ["MARKET_STATE_STALE"],
        "critical_fields": {
            "future_price": True,
            "cfd_price": True,
            "observed_at": True,
        },
    }
    decision = build_decision_object(parsed, {})

    assert decision.data_truth == "STALE"
    assert decision.action == "NO TRADE"
