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
    assert "<b>สถานะตลาด:</b>" in analysis and "บีบตัวในกรอบ" in analysis
    assert "<b>สถานะ:</b> รอ" in trade
    assert "\n\n<b>1. Executive Thesis" in analysis
    assert "\n\n<b>2. Derivatives and Volatility Microstructure Analysis</b>" in analysis
    assert "<b>Entry:</b>" in trade and "<b>SL:</b>" in trade and "<b>TP1:</b>" in trade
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
    )
    for token in forbidden:
        assert token.lower() not in text.lower()
    assert "positive gamma" in text.lower() or "negative gamma" in text.lower()


def test_card_two_is_concise_and_does_not_duplicate_analysis():
    decision = build_decision_object(_parsed(), {})
    text = render_trade_plan_card(decision)

    assert "🎯 <b>XAUUSD TRADE PLAN" in text
    assert "โครงสร้าง Options / OI / Volatility" not in text
    assert "โครงสร้างราคาและโมเมนตัม" not in text
    assert "SL:" in text
    assert "TP1:" in text
    assert "แผนหลัก — BUY STOP" in text
    assert "{ " not in text


def test_stale_data_fails_closed_and_suppresses_execution():
    parsed = _parsed(truth="STALE")
    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)
    trade = render_trade_plan_card(decision)

    assert decision.action == "NO TRADE"
    assert "<b>สถานะตลาด:</b> ข้อมูลยังไม่พร้อม" in analysis
    assert "<b>สถานะ:</b> งดเปิดสถานะใหม่" in trade
    assert "WAIT — รอสัญญาณ" not in trade
    assert "Entry:" not in trade
    assert "SL:" not in trade
    assert "TP1:" not in trade


def test_invalid_data_fails_closed():
    parsed = _parsed(truth="INVALID")
    decision = build_decision_object(parsed, {})

    assert decision.action == "NO TRADE"
    assert "<b>สถานะ:</b> งดเปิดสถานะใหม่" in render_trade_plan_card(decision)
    assert "WAIT — รอสัญญาณ" not in render_trade_plan_card(decision)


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


def test_telegram_bundle_order_is_two_reports_then_four_charts(monkeypatch):
    import src.telegram as telegram
    import src.market_analyst_v4 as v4

    order: list[str] = []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(telegram, "build_decision_object", lambda parsed, ai: build_decision_object(parsed, ai))
    monkeypatch.setattr(v4, "render_customer_report", lambda parsed, ai, decision: ("ANALYSIS", "TRADE_PLAN"))
    monkeypatch.setattr(telegram, "render_macro_news", lambda parsed, ai: "NEWS")
    monkeypatch.setattr(telegram, "_post_with_retry", lambda url, payload, **kwargs: order.append(payload["text"]))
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
        gamma_table_full_bytes=b"2",
        screenshot_bytes=b"oi",
        market_story_bytes=b"story",
        market_story_h1_bytes=b"h1",
        smc_chart_bytes=b"structure",
    )

    assert order == ["ANALYSIS", "TRADE_PLAN", "CHART", "CHART", "CHART", "CHART"]



def test_customer_card_sanitizer_preserves_paragraphs_and_collapses_excess_blank_lines():
    from src.decision_object import sanitize_customer_card

    rendered = sanitize_customer_card(
        "Header   with   spaces\n\nMarket  paragraph\n\n\nTrade\tlevels",
        card="trade",
    )
    assert rendered == "Header with spaces\n\nMarket paragraph\n\nTrade levels"


def test_telegram_routine_bundle_can_skip_triggered_news_card(monkeypatch):
    import src.telegram as telegram
    import src.market_analyst_v4 as v4

    order = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(telegram, "build_decision_object", lambda parsed, ai: build_decision_object(parsed, ai))
    monkeypatch.setattr(v4, "render_customer_report", lambda parsed, ai, decision: ("ANALYSIS", "TRADE_PLAN"))
    monkeypatch.setattr(telegram, "render_macro_news", lambda parsed, ai: "NEWS")
    monkeypatch.setattr(telegram, "_post_with_retry", lambda url, payload, **kwargs: order.append(payload["text"]))

    parsed = _parsed()
    parsed["raw_series"]["news_event"] = {
        "customer_card_alert_actions": [{"headline": "Critical event"}]
    }
    telegram.send(parsed, {}, chat_ids=["123"], include_news=False)

    assert order == ["ANALYSIS", "TRADE_PLAN"]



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


def test_runtime_stale_overrides_explicit_fresh_truth():
    parsed = _parsed()
    parsed["data_truth"] = "FRESH"
    parsed["raw_series"]["runtime_quality"] = {
        "status": "PASS",
        "issues": ["MARKET_STATE_STALE"],
        "critical_fields": {"future_price": True, "cfd_price": True, "observed_at": True},
    }
    decision = build_decision_object(parsed, {})

    assert decision.data_truth == "STALE"
    assert decision.action == "NO TRADE"


def test_canonical_execution_wins_over_conflicting_ai_execution():
    parsed = _parsed()
    ai = {
        "trade_plan": {
            "execution_plan": {
                "state": "CONFIRMED",
                "trade_permission": "EXECUTE_ALLOWED",
                "primary_setup": {
                    "side": "SHORT",
                    "trigger": 3770.0,
                    "stop": 3780.0,
                    "targets": [3760.0],
                    "execution_ready": True,
                },
            }
        }
    }
    decision = build_decision_object(parsed, ai)

    assert decision.action == "WAIT"
    assert decision.primary_scenario["direction"] == "BUY"
    assert decision.primary_scenario["entry_price"] == 3791.33


def test_wall_values_do_not_create_a_fake_price_range():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state.pop("range")
    state.pop("range_low", None)
    state.pop("range_high", None)
    state["levels"].pop("support_current")
    state["levels"].pop("resistance_current")
    state["gamma"]["call_wall"] = 3776.33
    state["gamma"]["put_wall"] = 3776.33

    decision = build_decision_object(parsed, {})

    assert decision.price_structure["range_low"] is None
    assert decision.price_structure["range_high"] is None
    analysis = render_market_analysis_card(decision)
    assert "ยังไม่มีกรอบระยะสั้น" in analysis


def test_limit_order_gets_touch_and_hold_conditions_not_breakout_conditions():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "ARMED",
        "primary_setup": {
            "side": "LONG",
            "order_type": "BUY_LIMIT",
            "entry": 3782.0,
            "stop": 3776.0,
            "targets": [3790.0, 3800.0],
        },
    }
    decision = build_decision_object(parsed, {})

    conditions = list(decision.primary_scenario["conditions"])
    assert "ราคาลงมาถึง 3,782.00" in conditions
    assert "M15 ยังยืนเหนือ 3,782.00" in conditions
    assert all("ราคาผ่าน" not in item for item in conditions)


def test_active_trade_is_preserved_when_new_entry_is_blocked():
    parsed = _parsed(truth="STALE")
    parsed["raw_series"]["active_trade_state"] = {
        "status": "RUNNING",
        "side": "LONG",
        "entry": 3788.0,
        "active_stop": 3789.0,
        "targets": [3800.0],
        "hit_tps": [],
    }
    decision = build_decision_object(parsed, {})
    text = render_trade_plan_card(decision)

    assert decision.action == "NO TRADE"
    assert "<b>สถานะ:</b> ถือ BUY อยู่" in text
    assert "<b>Entry:</b> 3,788.00" in text
    assert "ให้รอจนกว่าข้อมูลสำคัญจะกลับมาใช้งานได้" not in text


def test_partial_data_fails_closed_and_has_low_confidence():
    parsed = _parsed()
    parsed["raw_series"]["data_truth"] = "PARTIAL"
    decision = build_decision_object(parsed, {})

    assert decision.action == "NO TRADE"
    assert decision.confidence == "LOW"
    assert "งดเปิดสถานะใหม่" in render_market_analysis_card(decision)


def test_buy_stop_without_side_infers_long_direction():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "ARMED",
        "primary_setup": {
            "order_type": "BUY_STOP",
            "entry": 3791.33,
            "stop": 3786.33,
            "targets": [3801.33],
        },
    }
    decision = build_decision_object(parsed, {})

    assert decision.primary_scenario["direction"] == "BUY"
    assert decision.primary_scenario["entry_price"] == 3791.33


def test_gamma_flip_relation_uses_one_canonical_price_comparison():
    parsed = _parsed()
    parsed["cfd_price"] = 3835.88
    parsed["raw_series"]["market_state"]["gamma"]["gamma_flip"] = 3799.44

    decision = build_decision_object(parsed, {})

    assert decision.options["gamma_flip_relation"] == "ใต้ราคา"
    assert "Gamma Flip 3,799.44 ใต้ราคา" in decision.options["summary"]


def test_nearby_delta_oi_uses_signed_integer_not_scientific_notation():
    parsed = _parsed()
    parsed["raw_series"]["oi_positioning_rows"] = [
        {
            "strike": 3810.0,
            "oiCallChange": 10.0,
            "oiPutChange": 1.0,
        },
        {
            "strike": 3820.0,
            "oiCallChange": -25.0,
            "oiPutChange": -2.0,
        },
    ]

    decision = build_decision_object(parsed, {})

    assert "+10" in decision.oi["nearby_strikes_context"]
    assert "-25" in decision.oi["nearby_strikes_context"]
    assert "e+" not in decision.oi["nearby_strikes_context"]
    assert "e-" not in decision.oi["nearby_strikes_context"]


def test_wide_explicit_range_yields_to_nearest_current_boundaries():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state["range"] = {"low": 3777.08, "high": 4002.08}
    state["levels"]["support_current"] = 3787.08
    state["levels"]["resistance_current"] = 3847.08
    parsed["cfd_price"] = 3835.88

    decision = build_decision_object(parsed, {})

    assert decision.price_structure["range_low"] == 3787.08
    assert decision.price_structure["range_high"] == 3847.08


def test_armed_incomplete_route_is_described_but_does_not_publish_partial_levels():
    parsed = _parsed()
    parsed["raw_series"].pop("canonical_execution_plan", None)
    ai = {
        "structural_bias": "BULLISH",
        "trade_plan": {
            "execution_plan": {
                "state": "WAIT",
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "LONG",
                    "state": "ARMED",
                    "order_type": "BUY_STOP",
                    "trigger": 3791.33,
                    "stop": 3786.33,
                    "targets": [],
                },
            }
        },
    }

    decision = build_decision_object(parsed, ai)
    card = render_trade_plan_card(decision)

    assert decision.action == "WAIT"
    assert decision.primary_scenario["execution_state"] == "ARMED"
    assert decision.primary_scenario["plan_complete"] is False
    assert "เข้าใกล้จุดเข้า — ยังไม่ครบเงื่อนไข" in card
    assert "ระดับ Entry / SL / TP ยังไม่ครบจากข้อมูลที่ยืนยันได้" in card
    assert "Entry:" not in card
    assert "SL:" not in card
    assert "TP1:" not in card


def test_confirmed_primary_setup_requires_permission_before_action():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "CONFIRMED",
        "trade_permission": "WAIT_CONFIRMATION",
        "primary_setup": {
            "side": "LONG",
            "state": "CONFIRMED",
            "execution_ready": True,
            "trigger": 3791.33,
            "stop": 3786.33,
            "targets": [3801.33],
        },
    }

    blocked = build_decision_object(parsed, {})
    assert blocked.action == "WAIT"

    parsed["raw_series"]["canonical_execution_plan"]["trade_permission"] = "ENTER_CONDITION_SATISFIED"
    allowed = build_decision_object(parsed, {})
    assert allowed.action == "BUY"


def test_no_trade_setup_suppresses_partial_entry_stop_and_target_values():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "NO_TRADE",
        "trade_permission": "WAIT_RISK",
        "primary_setup": {
            "side": "SHORT",
            "state": "NO_TRADE",
            "trigger": 3780.0,
            "stop": 3790.0,
            "targets": [3760.0],
            "risk_warning": "R:R ต่ำกว่าเกณฑ์",
        },
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.action == "NO TRADE"
    assert "งดเปิดสถานะใหม่" in card
    assert "WAIT — รอสัญญาณ" not in card
    assert "3,780.00" not in card
    assert "3,790.00" not in card
    assert "3,760.00" not in card
    assert "Entry:" not in card and "SL:" not in card and "TP1:" not in card


def test_route_only_execution_selects_route_matching_structural_bias():
    parsed = _parsed()
    parsed["raw_series"].pop("canonical_execution_plan", None)
    ai = {
        "structural_bias": "BEARISH",
        "trade_plan": {
            "execution_plan": {
                "state": "WAIT",
                "trade_permission": "WAIT_CONFIRMATION",
                "routes": [
                    {
                        "route": "LEGACY_DUPLICATE",
                        "side": "LONG",
                        "state": "ARMED",
                        "trigger": 100.0,
                        "stop": 98.0,
                        "targets": [104.0],
                    },
                    {
                        "route": "SELL_REJECTION",
                        "side": "SHORT",
                        "state": "ARMED",
                        "trigger": 105.0,
                        "stop": 108.0,
                        "targets": [99.0],
                    },
                ],
            }
        },
    }

    decision = build_decision_object(parsed, ai)

    assert decision.action == "WAIT"
    assert decision.primary_scenario["direction"] == "SELL"
    assert decision.primary_scenario["route"] == "SELL_REJECTION"
    assert decision.primary_scenario["order_type"] == "SELL_LIMIT"
    assert decision.primary_scenario["entry_price"] == 105.0
    assert decision.primary_scenario["sl"] == 108.0
    assert decision.primary_scenario["tp1"] == 99.0
    card = render_trade_plan_card(decision)
    assert "เข้าใกล้จุดเข้า — ยังไม่ครบเงื่อนไข" in card
    assert "<b>Entry:</b> 105.00" in card
    assert "<b>SL:</b> 108.00" in card
    assert "<b>TP1:</b> 99.00" in card


def test_only_structured_liquidity_sweep_is_rendered_as_observed_evidence():
    parsed = _parsed()
    parsed["raw_series"]["market_state"]["liquidity"] = {
        "gate": "SWEEP_DETECTED",
        "preferred_event": "BUY_SIDE_SWEEP",
    }
    observed = render_market_analysis_card(build_decision_object(parsed, {}))
    assert "พบการกวาดสภาพคล่องฝั่งซื้อ" in observed

    parsed["raw_series"]["market_state"].pop("liquidity")
    unstructured_ai = {
        "liquidity_story": "เกิด Buy-side Sweep บริเวณ UNKNOWN แล้ว"
    }
    unverified = render_market_analysis_card(build_decision_object(parsed, unstructured_ai))
    assert "กวาดสภาพคล่องฝั่งซื้อ" not in unverified
    assert "UNKNOWN" not in unverified

def test_spot_snapshot_is_shared_by_analysis_and_trade_cards_and_lowers_confidence():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "snapshot_id": "abcdef1234567890",
        "symbol": "XAU/USD",
        "source": "twelve_data",
        "source_endpoint": "quote",
        "price": 3802.5,
        "analysis_cfd_price": parsed["cfd_price"],
        "market_timestamp": "2026-12-12T04:00:00+00:00",
        "received_at": "2026-12-12T04:00:05+00:00",
        "quality_status": "MOVED_AFTER_ANALYSIS",
        "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
    }

    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)
    trade = render_trade_plan_card(decision)

    assert decision.price_reference["snapshot_id"] == "abcdef1234567890"
    assert decision.confidence == "LOW"
    assert "3,802.50" in analysis
    assert "abcdef1234" in analysis
    assert "รับข้อมูล 11:00 ICT" in analysis
    assert "XAU/USD" in analysis
    assert "not Exness XAUUSDm execution price" in analysis
    assert "3,802.50" not in trade and "abcdef1234" not in trade
    assert "รับข้อมูล" not in trade and "Snapshot:" not in trade
    assert "Entry:" not in trade and "SL:" not in trade and "TP1:" not in trade


def test_failed_delivery_quote_is_labelled_stale_and_hides_new_entry_levels():
    parsed = _parsed()
    decision = build_decision_object(parsed, {"price_refresh": {"status": "FAILED"}})

    analysis = render_market_analysis_card(decision)
    trade = render_trade_plan_card(decision)

    assert decision.price_reference["quality_status"] == "STALE"
    assert decision.confidence == "LOW"
    assert "unavailable" in analysis
    assert "STALE" not in trade
    assert "WAIT — รอสัญญาณ BUY" in trade
    assert "Entry:" not in trade and "SL:" not in trade and "TP1:" not in trade
    assert "unavailable" not in trade
    assert "Snapshot:" not in trade
    assert "not Exness XAUUSDm execution price" not in trade




def test_stale_price_plan_keeps_sell_trigger_condition_not_refresh_diagnostic():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "price": 3802.5,
        "symbol": "XAU/USD",
        "source": "twelve_data",
        "quality_status": "MOVED_AFTER_ANALYSIS",
    }
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "WAIT",
        "trade_permission": "WAIT_PRICE_REVALIDATION",
        "primary_setup": {
            "side": "SHORT",
            "route": "SHORT_BREAKDOWN",
            "trigger": 3780.0,
            "stop": 3790.0,
            "targets": [3770.0, 3760.0],
            "conditions": ["waiting_for_buy_side_sweep"],
            "preferred_liquidity_event": "BUY_SIDE_SWEEP",
            "execution_ready": False,
        },
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert "WAIT — รอสัญญาณ SELL" in card
    assert "รอให้ราคากวาดสภาพคล่องฝั่งซื้อ แล้วเกิดแรงปฏิเสธกลับลง" in card
    assert "ราคาเปลี่ยนหลังวิเคราะห์" not in card
    assert "ราคาอ้างอิงรอบส่งไม่ผ่านการตรวจสอบ" not in card
    assert "Entry:" not in card and "SL:" not in card and "TP1:" not in card


def test_trade_plan_card_keeps_opposite_side_as_contingency_without_simultaneous_orders():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"]["trade_permission"] = "WAIT_CONFIRMATION"
    parsed["raw_series"]["canonical_execution_plan"]["primary_setup"].update({
        "route": "LONG_RECLAIM",
        "side": "LONG",
        "trigger": 3791.33,
        "stop": 3786.33,
        "targets": [3801.33, 3806.33],
        "conditions": ["M15 ปิดเหนือ 3,791.33"],
    })
    parsed["raw_series"]["canonical_execution_plan"]["alternative_setup"] = {
        "route": "SHORT_REJECTION",
        "side": "SHORT",
        "state": "ARMED",
        "trigger": 3776.33,
        "stop": 3782.33,
        "targets": [3766.33, 3761.33],
        "conditions": ["ราคารีเจกต์แนวต้าน", "M15 ปิดกลับใต้โซน"],
        "execution_ready": False,
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.primary_scenario["direction"] == "BUY"
    assert decision.alternative_scenario["direction"] == "SELL"
    assert decision.alternative_scenario["trade_permission"] == "CONTINGENCY_ONLY"
    assert "แผนหลัก — BUY STOP" in card
    assert "แผนทางเลือก" not in card
    assert "ระดับเข้าและจุดออกยังไม่ครบ" not in card
    assert "Entry: 3,776.33" not in card
    assert "SL: 3,782.33" not in card
    assert "TP1: 3,766.33" not in card
    assert "ไม่ใช่คำสั่งเปิดสองฝั่งพร้อมกัน" not in card


def test_gamma_regime_prefers_spot_side_of_flip_when_net_gex_conflicts():
    parsed = _parsed()
    parsed["raw_series"]["market_state"]["gamma"]["gamma_flip"] = 3790.0
    parsed["raw_series"]["market_state"]["gamma"]["net_gex"] = 30_000_000

    below_flip = build_decision_object(parsed, {})
    assert below_flip.options["gamma_regime"] == "เร่งการแกว่ง"
    assert "อยู่ใต้ Gamma Flip" in below_flip.options["summary"]

    parsed["cfd_price"] = 3800.0
    parsed["raw_series"]["market_state"]["gamma"]["net_gex"] = -30_000_000
    above_flip = build_decision_object(parsed, {})
    assert above_flip.options["gamma_regime"] == "หน่วงการแกว่ง"
    assert "อยู่เหนือ Gamma Flip" in above_flip.options["summary"]


def test_options_card_exposes_greeks_moneyness_max_pain_and_same_day_news():
    parsed = _parsed()
    raw = parsed["raw_series"]
    state = raw["market_state"]
    state["gamma"]["net_gex"] = 1250000.0
    state["gamma"]["gamma_flip"] = 3800.0
    state["dex"] = {
        "modeled_dealer_dex_units": 28.5,
        "modeled_dealer_dex_usd": 108500.0,
    }
    state["fe_metrics"] = {
        "greeks": {
            "near_spot_vanna_exposure": 1250.5,
            "near_spot_charm_exposure": -640.25,
        },
        "volatility_surface": {
            "term_regime": "BACKWARDATION",
            "skew_regime": "PUT_SKEW_DEMAND",
        },
        "regimes": {"vanna": "VANNA_TAILWIND", "charm": "CHARM_PINNING"},
    }
    state["psychology"] = {
        "dealer": {"regime": "POSITIVE_GAMMA"},
        "squeeze": {"status": "DEVELOPING", "direction": "UP"},
    }
    raw["strike_rows"] = [
        {"strike": 3790.0, "oiCall": 120, "oiPut": 80, "vol": 22.0, "callDelta": 0.62, "putDelta": -0.38},
        {"strike": 3800.0, "oiCall": 240, "oiPut": 160, "vol": 22.3, "callDelta": 0.53, "putDelta": -0.47},
        {"strike": 3810.0, "oiCall": 300, "oiPut": 220, "vol": 22.6, "callDelta": 0.49, "putDelta": -0.51},
        {"strike": 3820.0, "oiCall": 190, "oiPut": 260, "vol": 22.9, "callDelta": 0.41, "putDelta": -0.59},
        {"strike": 3830.0, "oiCall": 100, "oiPut": 320, "vol": 23.2, "callDelta": 0.34, "putDelta": -0.66},
    ]
    parsed["news_context"] = [
        {
            "headline": "US Inflation Surprise Today",
            "source": "BLS",
            "impact_tier": "CRITICAL",
            "freshness": "FRESH",
            "published_at": "2026-12-09T18:30:00+00:00",
            "actual": "2.8%",
            "forecast": "2.6%",
            "previous": "2.7%",
            "gold_bias": "USD/yields supportive for USD",
        },
        {
            "headline": "Yesterday's stale inflation preview",
            "source": "Archive",
            "impact_tier": "CRITICAL",
            "freshness": "FRESH",
            "published_at": "2026-12-09T12:30:00+00:00",
        },
    ]

    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)

    for token in (
        "1. Executive Thesis (ภาพรวมและกลยุทธ์)",
        "2. Derivatives and Volatility Microstructure Analysis",
        "Delta/DEX", "Gamma/GEX", "Vega", "Theta", "Vanna", "Charm",
        "Gamma Flip", "Dealer Hedge", "Squeeze", "ATM", "ITM", "OTM",
        "Max Pain", "Pinning Watch", "Volatility Surface and Greeks",
    ):
        assert token in analysis
    assert "<b>สถานะตลาด:</b>" in analysis
    assert "<b>CFD:</b>" in analysis
    assert "+$1.25M" in analysis
    assert "\n\n<b>2. Derivatives" in analysis
    assert "US Inflation Surprise Today" in analysis
    assert "Actual 2.8% เทียบ Forecast 2.6%" in analysis
    assert "Yesterday's stale inflation preview" not in analysis
    assert "not a command" not in analysis.lower()


def test_trade_plan_uses_order_type_five_targets_stop_distance_and_rr():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "ARMED",
        "trade_permission": "WAIT_CONFIRMATION",
        "primary_setup": {
            "side": "SHORT",
            "order_type": "SELL_LIMIT",
            "state": "ARMED",
            "entry": 3790.0,
            "stop": 3798.0,
            "targets": [3780.0, 3775.0, 3770.0, 3765.0, 3760.0],
            "conditions": ["ราคาขึ้นทดสอบแนวต้าน", "M15 ปิดกลับต่ำกว่าโซน"],
        },
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert "แผนหลัก — SELL LIMIT" in card
    assert "<b>Entry:</b> 3,790.00" in card
    assert "<b>SL:</b> 3,798.00 (8.00 $)" in card
    assert "<b>TP1:</b> 3,780.00 (1.25 RR)" in card
    assert "<b>TP5:</b> 3,760.00 (3.75 RR)" in card


def test_contingency_plan_requires_five_source_derived_targets_and_renders_full_ladder():
    parsed = _parsed()
    execution = parsed["raw_series"]["canonical_execution_plan"]
    execution["primary_setup"].update({
        "route": "BUY_BREAKOUT",
        "side": "LONG",
        "order_type": "BUY STOP",
        "trigger": 3791.33,
        "entry": 3791.33,
        "stop": 3786.33,
        "targets": [3801.33, 3806.33, 3811.33, 3816.33, 3821.33],
    })
    execution["alternative_setup"] = {
        "route": "SELL_REJECTION",
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "state": "ARMED",
        "trigger": 3796.00,
        "stop": 3802.00,
        "targets": [3786.00, 3781.00, 3776.00, 3771.00, 3766.00],
        "conditions": ["ราคาขึ้นทดสอบแนวต้าน", "M15 ปิดกลับต่ำกว่าโซน"],
    }
    execution["contingency_plan"] = {
        "is_ready": True,
        "reason": "READY",
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.contingency_plan["is_ready"] is True
    assert "ระดับแผนทางเลือก" in card
    assert "<b>Entry:</b> 3,796.00" in card
    assert "<b>TP5:</b> 3,766.00" in card


def test_contingency_explicit_false_suppresses_all_alternative_numeric_levels():
    parsed = _parsed()
    execution = parsed["raw_series"]["canonical_execution_plan"]
    execution["primary_setup"]["targets"] = [
        3801.33, 3806.33, 3811.33, 3816.33, 3821.33,
    ]
    execution["alternative_setup"] = {
        "route": "SELL_REJECTION",
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "state": "ARMED",
        "trigger": 3796.00,
        "stop": 3802.00,
        "targets": [3786.00, 3781.00, 3776.00, 3771.00, 3766.00],
        "conditions": ["ราคาขึ้นทดสอบแนวต้าน"],
    }
    execution["contingency_plan"] = {"is_ready": False}

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.contingency_plan["is_ready"] is False
    assert "แผนทางเลือก" not in card
    assert "ระดับเข้าและจุดออกยังไม่ครบ" not in card
    assert "3,796.00" not in card
    assert "SL: 3,802.00" not in card
    assert "3,786.00" not in card


def test_contingency_rejects_wrong_side_stop_and_hides_partial_condition_prices():
    parsed = _parsed()
    execution = parsed["raw_series"]["canonical_execution_plan"]
    execution["alternative_setup"] = {
        "route": "SELL_REJECTION",
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "state": "ARMED",
        "trigger": 3796.00,
        "stop": 3790.00,
        "targets": [3786.00, 3781.00, 3776.00, 3771.00, 3766.00],
        "conditions": ["M15 ปฏิเสธระดับ 3,796.00"],
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.contingency_plan["is_ready"] is False
    assert "แผนทางเลือก" not in card
    assert "ระดับเข้าและจุดออกยังไม่ครบ" not in card
    for value in ("3,796.00", "3,790.00", "3,786.00", "3,781.00", "3,776.00", "3,771.00", "3,766.00"):
        assert value not in card


def test_contingency_placeholder_is_omitted_when_no_alternative_route_exists():
    parsed = _parsed()
    execution = parsed["raw_series"]["canonical_execution_plan"]
    execution["contingency_plan"] = {
        "is_ready": False,
        "reason": "ALTERNATIVE_ROUTE_NOT_READY",
    }
    execution.pop("alternative_setup", None)

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.contingency_plan["is_ready"] is False
    assert "แผนทางเลือก" not in card
    assert "ระดับเข้าและจุดออกยังไม่ครบ" not in card
    assert "Entry: -" not in card
    assert "SL: -" not in card


def test_confirmed_execution_is_rendered_as_buy_now_not_pending_order():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "CONFIRMED",
        "trade_permission": "EXECUTE_ALLOWED",
        "primary_setup": {
            "side": "LONG",
            "order_type": "BUY_STOP",
            "state": "CONFIRMED",
            "entry": 3791.33,
            "stop": 3786.33,
            "targets": [3801.33, 3806.33, 3811.33, 3816.33, 3821.33],
        },
    }

    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.action == "BUY"
    assert "แผนหลัก — BUY NOW" in card
    assert "แผนหลัก — BUY STOP" not in card
    assert "<b>TP5:</b> 3,821.33" in card


def test_fresh_spot_reference_is_not_repeated_in_standard_customer_cards():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "snapshot_id": "fresh123456789",
        "symbol": "XAU/USD",
        "source": "twelve_data",
        "price": 3785.6,
        "market_timestamp": "2026-12-09T17:04:00+00:00",
        "received_at": "2026-12-09T17:04:05+00:00",
        "quality_status": "FRESH",
        "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
    }

    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)
    trade = render_trade_plan_card(decision)

    assert "ราคาอ้างอิง XAU/USD" not in analysis
    assert "ราคาอ้างอิง XAU/USD" not in trade
    assert "<b>CFD:</b> 3,785.53 | <b>Futures:</b> 3,809.20" in analysis



def test_stale_spot_quote_hides_complete_pending_plan_but_not_active_trade():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "snapshot_id": "stale-pending-plan",
        "symbol": "XAU/USD",
        "source": "twelve_data",
        "price": 3785.0,
        "market_timestamp": "2026-12-09T16:00:00+00:00",
        "received_at": "2026-12-09T16:00:05+00:00",
        "quality_status": "STALE",
    }
    parsed["raw_series"]["canonical_execution_plan"]["primary_setup"].update({
        "side": "SHORT",
        "conditions": [
            "Buy-side Liquidity Sweep",
            "Bearish Reaction",
            "M15 ปิดต่ำกว่า 3,700.00",
        ],
    })
    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.action == "NO TRADE"
    assert "WAIT — รอสัญญาณ SELL" in card
    assert "Buy-side Liquidity Sweep จากนั้น Bearish Reaction" in card
    assert "3,700.00" not in card
    assert "STALE" not in card and "Snapshot:" not in card
    for token in ("BUY STOP", "SELL STOP", "BUY LIMIT", "SELL LIMIT", "Entry:", "SL:", "TP1:"):
        assert token not in card

    parsed["raw_series"]["active_trade_state"] = {
        "status": "RUNNING",
        "side": "LONG",
        "entry": 3788.0,
        "active_stop": 3789.0,
        "targets": [3800.0],
        "hit_tps": [],
    }
    active = build_decision_object(parsed, {})
    active_card = render_trade_plan_card(active)
    assert "ถือ BUY อยู่" in active_card
    assert "<b>Entry:</b> 3,788.00" in active_card


def test_renderer_rejects_contingency_placeholder_even_when_flagged_ready():
    from dataclasses import replace

    decision = build_decision_object(_parsed(), {})
    malformed = {
        "is_ready": True,
        "direction": "SELL",
        "order_type": "Sel/buy limit stop",
        "route": "UNVALIDATED",
        "entry_price": None,
        "sl": None,
        "tp1": None,
        "tp2": None,
        "tp3": None,
        "tp4": None,
        "tp5": None,
        "conditions": ["placeholder"],
    }
    decision = replace(decision, contingency_plan=malformed, alternative_scenario={})
    card = render_trade_plan_card(decision)

    assert "แผนทางเลือก" not in card
    assert "Sel/buy limit stop" not in card
    assert "Entry: -" not in card
    assert "SL: -" not in card
    assert "placeholder" not in card


def test_primary_plan_with_invalid_stop_or_target_geometry_is_incomplete():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"]["primary_setup"] = {
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "entry": 3790.0,
        "stop": 3780.0,
        "targets": [3785.0, 3784.0],
    }
    decision = build_decision_object(parsed, {})
    card = render_trade_plan_card(decision)

    assert decision.primary_scenario["plan_complete"] is False
    assert "ระดับ Entry / SL / TP ยังไม่ครบ" in card
    assert "Entry: 3,790.00" not in card
    assert "SL: 3,780.00" not in card



def test_trade_plan_card_keeps_only_actionable_plan_details_without_repeated_risk_advice():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"]["primary_setup"].update({
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "state": "ARMED",
        "entry": 3790.0,
        "stop": 3798.0,
        "targets": [3780.0, 3775.0, 3770.0, 3765.0, 3760.0],
        "conditions": ["ราคาทดสอบแนวต้าน", "M15 ปิดกลับลง"],
    })

    card = render_trade_plan_card(build_decision_object(parsed, {}))

    assert "แผนหลัก — SELL LIMIT" in card
    assert "Entry:" in card and "SL:" in card and "TP1:" in card
    assert "เงื่อนไขเข้า:" in card
    assert "ยกเลิกแผนเมื่อ:" in card
    assert "หมดอายุ:" in card
    assert "ตั้ง Stop Loss ทันที" not in card
    assert "Stop Loss ตามกฎของระบบ" not in card
