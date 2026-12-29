from src.telegram import format_message
from src.line import format_message as format_line_message


def test_telegram_renders_canonical_v2_without_creating_trade_levels():
    parsed={"future_price":4300,"cfd_price":4297,"dte":1.38}
    ai={"market_overview":"ราคายังอยู่ใกล้ระดับสำคัญและหลักฐาน GEX ชี้ไปที่โซนเดิม","bias":"WAIT"}
    message=format_message(parsed,ai)
    assert "GOLD MARKET" in message
    assert "CFD 4,297.00" in message
    assert "DTE 1.38" in message
    
    assert "ราคายังอยู่ใกล้ระดับสำคัญ" not in message
    assert "ตอนนี้เกิดอะไรขึ้น" not in message
def test_telegram_requires_explicit_authorized_chat_ids(monkeypatch):
    import pytest
    from src import telegram
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    with pytest.raises(RuntimeError, match="chat_ids"):
        telegram.send({}, {"market_overview": "x"}, chat_ids=None)


def test_product_identity_does_not_default_unknown_to_gc():
    import pytest
    from src.supabot_llm import _product
    with pytest.raises(Exception, match="PRODUCT_UNRESOLVED"):
        _product({"contract": "UNKNOWN PRODUCT 2030"})


def test_telegram_renders_three_text_message_sections():
    from src import telegram
    parsed={"future_price":4214.1,"cfd_price":4186.58736,"dte":0.34}
    ai={"market_overview":"WHAT text","trade_plan":{"execution_plan":{
        "trade_permission":"ENTER_CONDITION_SATISFIED",
        "primary_setup":{"side":"LONG","state":"CONFIRMED","execution_ready":True,"entry":4197.48736,"trigger":4197.48736,"stop":4172.48736,"targets":[4232.48736]}
    }}}
    m3=telegram._format_analysis_message(parsed,ai)
    m5=telegram._format_trade_plan_message(parsed,ai)
    assert "GOLD MARKET" in m3
    assert "WHAT text" not in m3
    assert "🎯 TRADE PLAN — XAUUSD" in m5
    assert "BUY STOP" in m5 and "SL" in m5 and "TP1" in m5
    assert "Trigger" not in m5 and "Confirmation" not in m5
def test_line_renders_canonical_analysis_without_local_trade_plan():
    parsed = {
        "future_price": 4300, "cfd_price": 4297, "dte": 1.38, "vol": 15.2,
        "raw_series": {"totals": {"open_interest_view_put": 100, "open_interest_view_call": 200}}
    }
    ai = {
        "market_overview": "หลักฐานยังไม่ยืนยันการเปิดสถานะ", "bias": "WAIT",
        "resistance_far": "4400", "resistance_main": "4350", "resistance_current": "4300",
        "support_current": "4250", "support_main": "4200", "support_deep": "4100",
        "bull_case": "ยืนเหนือ 4300", "bear_case": "หลุด 4250", "sideway_case": "อยู่ในกรอบ",
    }
    message = format_line_message(parsed, ai)
    assert "TRADE PLAN" not in message
    assert "Entry" not in message
    assert "TP1" not in message
    assert "SL" not in message


def test_degraded_v2_has_no_trade_levels():
    parsed = {"future_price": 4300, "raw_series": {"gex": {"call_wall": 4400, "put_wall": 4200}}}
    ai = {
        "analysis_status": "DEGRADED", "bias": "WAIT",
        "what": "ไม่มี analyst output ที่ผ่าน verification",
        "why": "จึงไม่ควรสร้างระดับเพิ่ม", "positioning": "UNKNOWN",
        "levels": {"resistance_far": None, "resistance_main": 4400, "resistance_current": None, "support_current": None, "support_main": 4200, "support_deep": None},
        "scenarios": {"bull": "รอ confirmation", "bear": "รอ confirmation", "sideway": "ข้อมูลไม่พอ"},
        "trade_plan": {"status": "NO_TRADE", "setup": "ไม่มี", "confirmation": "ไม่มี", "invalidation": "ไม่มี", "risk_note": "ห้ามสร้าง Entry/SL/TP จาก OI เพียงอย่างเดียว"},
        "evidence_refs": ["itb:oi:deterministic"], "data_limitations": ["LLM rejected"],
    }
    message = format_message(parsed, ai)
    assert "GOLD MARKET" in message
    assert "GOLD OI UPDATE" not in message
    assert "GOLD MARKET" in message


def test_telegram_escapes_dynamic_trade_level_text():
    from src import telegram
    ai={"trade_plan":{"execution_plan":{
        "trade_permission":"ENTER_CONDITION_SATISFIED",
        "primary_setup":{"side":"LONG","state":"CONFIRMED","execution_ready":True,"entry":"<4180","trigger":"<4180","stop":4100,"targets":[4200]}
    }}}
    message=telegram._format_trade_plan_message({},ai)
    assert "<code>&lt;4180</code>" in message
    assert "TRADE PLAN" in message

def test_trade_plan_ladders_are_directionally_monotonic():
    from src.market_state import normalize_analyst_output

    parsed = {
        "future_price": 4162.30,
        "cfd_price": 4137.63829,
        "basis_diff": 24.66171,
        "raw_series": {
            "gex": {
                "rows": [{"strike": x, "net_gex": 1.0} for x in (4060, 4080, 4100, 4115, 4120, 4125, 4130, 4135, 4140, 4145, 4150, 4155, 4160, 4175, 4190, 4210, 4230)],
                "call_wall": 4170,
                "put_wall": 4155,
                "net_gex": 8.0,
            },
            "multi_expiry_gamma_zones": {
                "highest_positive_gamma": 4175,
                "highest_negative_gamma": 4150,
                "resistance_nodes": [4170, 4180, 4200],
                "support_nodes": [4150, 4125, 4100],
            },
        },
    }
    parsed["raw_series"]["market_state"] = {
        "levels": {
            "resistance_far": 4162.73829,
            "resistance_main": 4145.33829,
            "resistance_current": 4140.33829,
            "support_current": 4132.33829,
            "support_main": 4130.33829,
            "support_deep": 4120.33829,
        },
        "gamma": {"gamma_mean": 4137.63829, "negative_zone": 4125.0, "positive_zone": 4150.0},
        "history": {},
        "cfd_complete": True,
    }
    ai = normalize_analyst_output(parsed, {}, {"bias": "SELL", "analysis_status": "CONFIRMED"})
    from src.market_state import _deterministic_trade_levels, _valid_trade_ladder
    det = _deterministic_trade_levels(parsed, parsed["raw_series"]["market_state"]["levels"], parsed["raw_series"]["market_state"]["gamma"])
    trade = ai["trade_plan"]
    long_values = [trade.get(f"long_tp{i}") for i in range(1, 6) if trade.get(f"long_tp{i}") is not None]
    short_values = [trade.get(f"short_tp{i}") for i in range(1, 6) if trade.get(f"short_tp{i}") is not None]
    assert trade["long_stop"] < trade["long_trigger"]
    assert trade["short_trigger"] < trade["short_stop"]
    assert long_values and short_values
    assert all(trade["long_trigger"] < x for x in long_values)
    assert all(trade["short_trigger"] > x for x in short_values)
    assert all(a < b for a, b in zip(long_values, long_values[1:]))
    assert all(a > b for a, b in zip(short_values, short_values[1:]))


def test_invalid_trade_plan_fails_closed_instead_of_swapping_levels():
    from src.market_state import _validate_or_clear_trade_plan

    plan = {
        "long_trigger": 4140.28, "long_stop": 4130.28,
        "long_tp1": 4130.45, "long_tp2": 4130.28, "long_tp3": 4125.28,
        "short_trigger": 4130.28, "short_stop": 4140.28,
        "short_tp1": 4130.45, "short_tp2": 4130.28, "short_tp3": 4125.28,
        "status": "CONDITIONAL", "direction": "SELL",
    }
    out = _validate_or_clear_trade_plan(plan)
    assert out["status"] == "NO_TRADE"
    assert out["direction"] == "WAIT"
    assert out["long_tp1"] is None and out["short_tp1"] is None


def test_trade_targets_use_source_strikes_not_gamma_mean():
    from src.market_state import normalize_analyst_output

    parsed = {
        "future_price": 4162.30,
        "cfd_price": 4137.63829,
        "basis_diff": 24.66171,
        "raw_series": {
            "gex": {
                "rows": [{"strike": x, "net_gex": 1.0} for x in (4060, 4080, 4100, 4105, 4110, 4115, 4120, 4125, 4130, 4135, 4140, 4145, 4150, 4155, 4160, 4165, 4170, 4175, 4180, 4185, 4190, 4210, 4230)],
                "call_wall": 4170,
                "put_wall": 4155,
                "net_gex": 8.0,
            },
            "multi_expiry_gamma_zones": {
                "highest_positive_gamma": 4175,
                "highest_negative_gamma": 4150,
            },
        },
    }
    parsed["raw_series"]["market_state"] = {
        "levels": {
            "resistance_far": 4162.73829,
            "resistance_main": 4145.33829,
            "resistance_current": 4140.33829,
            "support_current": 4132.33829,
            "support_main": 4130.33829,
            "support_deep": 4120.33829,
        },
        "gamma": {"gamma_mean": 4137.63829, "negative_zone": 4125.0, "positive_zone": 4150.0},
        "history": {},
        "cfd_complete": True,
    }
    ai = normalize_analyst_output(parsed, {}, {"bias": "WAIT", "analysis_status": "CONFIRMED"})
    trade = ai["trade_plan"]

    # Triggers come from structural GEX walls, normalized to CFD.
    assert trade["long_trigger"] == 4145.33829
    assert trade["short_trigger"] == 4130.33829
    # Execution targets must be real source strikes with structural spacing;
    # Gamma Mean / gamma zones are context only.
    assert trade["long_tp1"] == 4150.33829
    assert trade["long_tp2"] in {4155.33829, 4160.33829}
    assert trade["long_tp3"] is not None
    # This fixture has no negative-GEX structural nodes below the trigger.
    # The engine must leave the short targets unknown instead of treating
    # every observed strike as an executable target.
    assert trade["short_tp1"] is None
    assert trade["short_tp2"] is None
    assert trade["short_tp3"] is None
    assert trade["long_tp1"] != 4137.63829
    assert trade["short_tp1"] != 4137.63829


def test_telegram_renders_support_reaction_long_setup():
    from src import telegram
    ai={"trade_plan":{"execution_plan":{
        "trade_permission":"ENTER_CONDITION_SATISFIED",
        "primary_setup":{"side":"LONG","state":"CONFIRMED","execution_ready":True,"entry":4072.88,"trigger":4072.88,"stop":4067.88,"targets":[4082.88]}
    }}}
    message=telegram._format_trade_plan_message({},ai)
    assert "BUY STOP : <code>4,072.88</code>" in message
    assert "<code>4,067.88</code>" in message
    assert "TP1 : <code>4,082.88</code>" in message
def test_trade_execution_plan_exposes_primary_alternative_and_non_fill_trigger():
    from src.trade_plan_engine import build_trade_execution_plan

    state = {
        "price": {"cfd": 4120},
        "technical": {
            "h4": {"trend": "bearish"},
            "h1": {"trend": "bearish"},
            "m15": {"trend": "neutral"},
            "m5": {"trend": "neutral"},
        },
        "market_map": {
            "long_reclaim_trigger": 4135,
            "long_reclaim_stop": 4130,
            "long_reclaim_trade_targets": [4175],
            "long_support_trigger": 4100,
            "long_support_invalidation": 4095,
            "long_support_trade_targets": [4120],
            "short_rejection_trigger": 4135,
            "short_rejection_stop": 4140,
            "short_rejection_trade_targets": [4100],
            "short_breakdown_trigger": 4100,
            "short_breakdown_stop": 4105,
            "short_breakdown_trade_targets": [4075],
        },
        "action_zones": {
            "setups": {
                "breakout_retest_long": {"setup_type": "BREAKOUT_RETEST", "side": "LONG", "zone_price": 4135, "state": "APPROACHING"},
                "reversal_long": {"setup_type": "REVERSAL", "side": "LONG", "zone_price": 4100, "state": "WAIT"},
                "reversal_short": {"setup_type": "REVERSAL", "side": "SHORT", "zone_price": 4135, "state": "APPROACHING"},
                "breakout_retest_short": {"setup_type": "BREAKOUT_RETEST", "side": "SHORT", "zone_price": 4100, "state": "WAIT"},
            }
        },
        "decision": {"structural_bias": "BEARISH"},
        "order_flow": {},
    }
    plan = build_trade_execution_plan(state)

    assert plan["preferred_setup"] == "SELL_REJECTION"
    assert plan["primary_setup"]["route"] == "SELL_REJECTION"
    assert plan["alternative_setup"]["route"] == "BUY_BREAKOUT"
    assert plan["primary_setup"]["entry_mode"] == "PENDING_ORDER"
    assert plan["primary_setup"]["entry_reference_role"] == "TRIGGER_ZONE_NOT_FILL"
    assert plan["trade_permission"] in {"PLACE_PENDING_ORDERS", "WAIT_CONFIRMATION", "WAIT_RISK"}
    # Regression: canonical market_map uses *_trade_targets lists; they must
    # reach the execution routes instead of becoming empty TP fields.
    assert plan["primary_setup"]["targets"] == [4100.0]
    assert plan["alternative_setup"]["targets"] == [4175.0]


def test_telegram_does_not_borrow_generic_targets_for_a_route_without_tp():
    from src import telegram
    ai={"trade_plan":{"execution_plan":{"primary_setup":{"side":"LONG","state":"ARMED","trigger":4119.86,"stop":4114.86,"targets":[]}}}}
    message=telegram._format_trade_plan_message({},ai)
    assert "สถานะ: เข้าใกล้จุดเข้า" in message
    assert "Entry <b>" not in message
    assert "TP1" not in message
    assert "4,139.86" not in message

def test_telegram_uses_route_specific_targets_only():
    from src import telegram
    ai={"trade_plan":{"execution_plan":{"primary_setup":{"side":"LONG","state":"ARMED","trigger":4140,"stop":4130,"targets":[]}}}}
    message=telegram._format_trade_plan_message({},ai)
    assert "สถานะ: เข้าใกล้จุดเข้า" in message
    assert "Entry <b>" not in message
    assert "TP1" not in message
    assert "4,150.00" not in message and "4,050.00" not in message

def test_customer_narrative_is_plain_language_and_uses_evidence_relationships():
    from src import telegram
    parsed={"future_price":4136.70,"cfd_price":4134.78,"basis_diff":1.92,"dte":0.55,"vol":29.17}
    ai={"market_overview":"ราคายังแกว่งใกล้ระดับสำคัญและยังไม่มีการยืนยันทางใด"}
    message=telegram._format_analysis_message(parsed,ai)
    assert "GOLD MARKET" in message
    assert "ราคายังแกว่งใกล้ระดับสำคัญ" not in message
    assert "ตอนนี้เกิดอะไรขึ้น" not in message
def test_telegram_never_restores_rejected_targets_from_market_map():
    from src import telegram
    ai={"market_map":{"long_reclaim_trade_targets":[4119.86,4124.86,4129.86]},
        "trade_plan":{"execution_plan":{"routes":[{"side":"LONG","state":"NO_TRADE","entry":4119.86,"stop":4114.86,"targets":[]}]}}}
    message=telegram._format_trade_plan_message({},ai)
    assert "สถานะ: พร้อมวาง Pending แต่ยังไม่ควรเข้าเทรด" in message
    assert "Entry <b>" not in message
    assert "TP1" not in message
    assert "4,119.86" not in message



def test_telegram_renders_canonical_pending_trade_levels():
    from src import telegram
    ai={"trade_plan":{"execution_plan":{
        "trade_permission":"WAIT_CONFIRMATION",
        "primary_setup":{
            "side":"SHORT",
            "route":"SELL_REJECTION",
            "state":"PENDING_LIQUIDITY_SWEEP",
            "execution_ready":False,
            "trigger":3900,
            "stop":3910,
            "targets":[3850,3800],
            "preferred_liquidity_event":"BUY_SIDE_SWEEP",
        }
    }}}
    message=telegram._format_trade_plan_message({},ai)
    assert "สถานะ: รอการกวาดสภาพคล่อง" in message
    assert "กวาดสภาพคล่องฝั่งซื้อ" in message
    assert "SELL LIMIT : <code>3,900.00</code>" in message
    assert "SL : <code>3,910.00</code>" in message
    assert "TP1 : <code>3,850.00</code>" in message
    assert "ก่อนเข้า: ต้องเห็นกวาดสภาพคล่องฝั่งซื้อ" in message
    assert "ยังไม่เข้าออเดอร์" not in message

def test_telegram_legacy_routes_render_one_primary_only():
    from src import telegram

    ai = {
        "strategy_candidates": [
            {"route": "FVG_M5", "strategy": "ICT FVG", "side": "LONG",
             "entry": 100, "stop": 98, "targets": [104], "score": 90},
            {"route": "FIB_M15", "strategy": "Fibonacci OTE", "side": "LONG",
             "entry": 100, "stop": 98, "targets": [104], "score": 85},
            {"route": "BOS_H1", "strategy": "BOS Continuation", "side": "SHORT",
             "entry": 105, "stop": 108, "targets": [99], "score": 80},
        ],
        "structural_bias": "BEARISH",
        "trade_plan": {
            "execution_plan": {
                "routes": [
                    {"route": "LEGACY_DUPLICATE", "side": "LONG",
                     "trigger": 100, "stop": 98, "targets": [104]},
                    {"route": "SELL_REJECTION", "side": "SHORT",
                     "trigger": 105, "stop": 108, "targets": [99]},
                ]
            }
        },
    }
    message = telegram._format_trade_plan_message({}, ai)
    assert "SELL LIMIT : <code>105.00</code>" in message
    assert "รอยืนยันกรอบ" in message
    assert "BUY STOP" not in message
    assert "ICT FVG" not in message



def test_telegram_customer_story_does_not_render_telemetry_or_unknown_sweep():
    from src import telegram

    parsed = {
        "future_price": 3875.0,
        "cfd_price": 3876.67,
        "basis_diff": -1.67,
        "vol": 33.82,
        "dte": 0.63,
        "raw_series": {
            "market_state": {
                "decision": {"structural_bias": "BEARISH"},
                "liquidity": {
                    "gate": "SWEEP_DETECTED",
                    "preferred_event": "BUY_SIDE_SWEEP",
                },
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "bearish"},
                    "m5": {"trend": "bullish"},
                    "m1": {"trend": "bullish"},
                },
                "gamma": {"net_gex": -100.0},
                "flow": {"oi_change_put": 265, "oi_change_call": 323},
            }
        },
    }
    ai = {
        "structural_bias": "BEARISH",
        "liquidity_story": (
            "ตอนนี้ทองอยู่แถว 3,876.67 และโครงสร้างหลักเป็นขาลง. "
            "เกิด Buy-side Sweep ที่ M15/M5 บริเวณ UNKNOWN แล้ว"
        ),
        "reference_selection": {"status": "UNKNOWN"},
        "why": "H4/H1 bearish ขณะที่ M5/M1 bullish",
        "trade_plan": {
            "execution_plan": {
                "primary_setup": {"side": "SHORT", "stop": 3881.67}
            }
        },
    }
    message = telegram._format_analysis_message(parsed, ai)
    assert "บริเวณ UNKNOWN" not in message
    assert "1H:" not in message
    assert "baseline" not in message.lower()
    assert "กวาดสภาพคล่องฝั่งซื้อ" in message
    assert "กวาดสภาพคล่องฝั่งซื้อ" in message


def test_customer_narrative_uses_canonical_gex_delta_without_double_subtraction():
    from src.customer_narrative import _gex_change_1h
    parsed = {
        "raw_series": {
            "market_state": {
                "gamma": {"net_gex": -11_830_066.8},
                "history": {"1h": {"gex": 8_360_000.0}},
            }
        }
    }
    assert _gex_change_1h(parsed) == 8_360_000.0


def test_customer_narrative_reads_negative_gamma_acceleration_after_break():
    from src.customer_narrative import build_customer_narrative
    parsed = {
        "cfd_price": 3788.50,
        "future_price": 3848.64,
        "basis_diff": 60.14,
        "dte": 0.62,
        "raw_series": {
            "market_state": {
                "decision": {"structural_bias": "BEARISH"},
                "gamma": {
                    "net_gex": -120_000_000.0,
                    "put_wall": 3790.0,
                    "call_wall": 3840.0,
                    "negative_zone": 3839.86,
                    "negative_concentrations": [
                        {"strike_cfd": 3789.86, "aggregate_gex": -107_230_000.0},
                        {"strike_cfd": 3839.86, "aggregate_gex": -220_700_000.0},
                    ],
                },
                "levels": {
                    "support_current": 3790.0,
                    "resistance_current": 3840.0,
                    "gamma_wall_down_next": 3739.86,
                },
                "history": {
                    "1h": {"gex": -8_360_000.0, "price": -12.30},
                },
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bearish"},
                    "m5": {"trend": "bearish"},
                },
                "liquidity": {},
            }
        },
    }
    story = build_customer_narrative(parsed, {})["market_read"]
    assert "Gamma รวมเป็นลบ" in story
    assert "แรงเร่งของ Gamma ฝั่งลง" in story
    assert "3,789.86" in story
    assert "3,739.86" in story


def test_analysis_formatter_uses_canonical_pending_plan_instead_of_wall_fallback():
    from src import telegram
    parsed = {
        "future_price": 3790,
        "cfd_price": 3760,
        "basis_diff": 30,
        "dte": 0.25,
        "vol": 22.0,
        "raw_series": {
            "market_state": {
                "gamma": {"call_wall": 3800, "put_wall": 3720},
                "levels": {"support_current": 3720, "resistance_current": 3800},
            }
        },
    }
    ai = {
        "market_overview": "ราคายังรอทางออกจากกรอบ",
        "trade_plan": {
            "execution_plan": {
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "SHORT",
                    "state": "ARMED",
                    "execution_ready": False,
                    "trigger": 3795,
                    "stop": 3810,
                    "targets": [3760],
                }
            }
        }
    }
    message = telegram._format_analysis_message(parsed, ai)
    assert "Pending SELL 3,795.00" not in message
    assert "SL 3,810.00" not in message
    assert "TP 3,760.00" not in message
    assert "รอขอบกรอบ" not in message


def test_telegram_marks_text_recipient_notified_on_partial_image_bundle(monkeypatch):
    from src import telegram

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(telegram, "_send_photo_with_fallback", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("photo failed")))
    monkeypatch.setattr(telegram, "_post_with_retry", lambda *args, **kwargs: None)
    notified = []
    audits = []
    telegram.send(
        {"cfd_price": 3800},
        {"market_overview": "test"},
        chat_ids=["123"],
        gamma_table_bytes=b"gamma",
        gamma_table_full_bytes=None,
        screenshot_bytes=b"oi",
        market_story_bytes=b"story",
        audit_callback=lambda status, cid, count, error: audits.append((status, cid, error)),
        recipient_success_callback=notified.append,
    )
    assert notified == ["123"]
    assert audits and audits[0][0] == "PARTIAL"


def test_telegram_renders_actionable_pending_orders():
    from src import telegram
    ai = {
        "valid_until_label": "08 Dec 2026 00:15",
        "trade_plan": {
            "execution_plan": {
                "trade_permission": "PLACE_PENDING_ORDERS",
                "pending_orders": [
                    {
                        "side": "LONG",
                        "order_type": "BUY_STOP",
                        "entry": 3768.34,
                        "stop": 3758.34,
                        "targets": [3778.34, 3788.34, 3798.34, 3808.34],
                        "rr": [1.0, 2.0, 3.0, 4.0],
                    },
                    {
                        "side": "SHORT",
                        "order_type": "SELL_STOP",
                        "entry": 3758.34,
                        "stop": 3768.34,
                        "targets": [3748.34, 3738.34, 3728.34, 3718.34],
                        "rr": [1.0, 2.0, 3.0, 4.0],
                    },
                ],
            }
        },
    }
    message = telegram._format_trade_plan_message({}, ai)
    assert "BUY STOP" in message
    assert "SELL STOP" in message
    assert "TP4" in message and "<code>3,808.34</code>" in message and "4.00R" in message


def test_telegram_sends_fail_closed_report_when_renderer_crashes(monkeypatch):
    from src import telegram
    from src import market_analyst_v4

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        market_analyst_v4,
        "render_customer_report",
        lambda *args, **kwargs: (_ for _ in ()).throw(NameError("_report_renderer")),
    )
    monkeypatch.setattr(telegram, "_send_photo_with_fallback", lambda *args, **kwargs: None)
    sent = []
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload: sent.append(payload["text"]),
    )
    telegram.send(
        {"cfd_price": 3800, "future_price": 3802, "basis_diff": 2, "vol": 20, "dte": 0.2},
        {"market_overview": "legacy fallback market story", "bias": "WAIT"},
        chat_ids=["123"],
        gamma_table_bytes=b"gamma",
    )
    assert len(sent) == 2
    assert "🏛️ <b>XAUUSD ANALYSIS" in sent[0]
    assert "NO TRADE" in sent[0]
    assert "🎯 <b>XAUUSD TRADE PLAN" in sent[1]
    assert "งดเปิดสถานะใหม่" in sent[1]
    assert all("legacy fallback market story" not in text for text in sent)


def test_telegram_fail_closed_trade_plan_never_reuses_legacy_orders_when_renderer_crashes(monkeypatch):
    from src import telegram
    from src import market_analyst_v4

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(telegram, "_send_photo_with_fallback", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        market_analyst_v4,
        "render_customer_report",
        lambda *args, **kwargs: (_ for _ in ()).throw(NameError("_report_renderer")),
    )
    sent = []
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload: sent.append(payload["text"]),
    )
    telegram.send(
        {},
        {"trade_plan": {"execution_plan": {
            "pending_orders": [{
                "order_type": "BUY_STOP",
                "entry": 3805,
                "stop": 3795,
                "targets": [3815],
            }]
        }}},
        chat_ids=["123"],
    )
    trade_plan = next(text for text in sent if "XAUUSD TRADE PLAN" in text)
    assert "งดเปิดสถานะใหม่" in trade_plan
    assert "3805" not in trade_plan
    assert "3795" not in trade_plan
    assert "3815" not in trade_plan


def test_empty_trade_plan_does_not_block_telegram_chart_delivery(monkeypatch):
    from src import telegram

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        telegram,
        "_render_unified_customer_messages",
        lambda *args, **kwargs: ("analysis report", "", ""),
    )
    sent_text = []
    sent_photos = []
    audits = []
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload: sent_text.append(payload["text"]),
    )
    monkeypatch.setattr(
        telegram,
        "_send_photo_with_fallback",
        lambda token, cid, photo_url, caption, image_bytes=None: sent_photos.append(
            (cid, caption, image_bytes)
        ),
    )

    telegram.send(
        {},
        {},
        chat_ids=["123"],
        screenshot_bytes=b"oi-source",
        market_story_bytes=b"market-story-m15",
        market_story_h1_bytes=b"market-story-h1",
        smc_chart_bytes=b"smc-structure",
        audit_callback=lambda status, cid, count, error: audits.append(
            (status, cid, count, error)
        ),
    )

    assert sent_text == ["analysis report"]
    assert [item[1] for item in sent_photos] == [
        "QUIKSTRIKE OI — Source Screenshot",
        "GOLD MARKET STORY — Price Journey & Positioning",
        "GOLD MARKET STORY H1 — Context & Positioning",
        "GOLD PRICE ACTION — MARKET STRUCTURE",
    ]
    assert len(sent_photos) == 4
    assert audits == [("SENT", "123", 1, None)]



def test_permanent_telegram_rejection_persists_cross_runner_quarantine(monkeypatch, tmp_path):
    from src import telegram
    from src.recipient_memory import load_quarantined_chat_ids

    cache_path = tmp_path / "recipients.json"
    quarantine_path = tmp_path / "telegram_recipient_quarantine.json"
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache_path))
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH", str(quarantine_path))

    from src.recipient_memory import save_authorized_chat_ids
    save_authorized_chat_ids(["123456789", "987654321"], path=cache_path)

    assert telegram._quarantine_recipient(
        "123456789", RuntimeError("Telegram API HTTP 400: Bad Request: chat not found")
    )

    assert quarantine_path.exists()
    assert "123456789" in load_quarantined_chat_ids(path=quarantine_path)
    assert "987654321" not in load_quarantined_chat_ids(path=quarantine_path)

    from src.recipient_memory import load_cached_chat_ids
    assert load_cached_chat_ids(path=cache_path, max_age_hours=168) == ["987654321"]
