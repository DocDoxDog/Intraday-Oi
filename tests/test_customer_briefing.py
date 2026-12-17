from src.customer_briefing import render_market_commentary, render_trade_plan, render_macro_news
from src.decision_object import build_decision_object
from src.market_state import desk_note_schedule
from src.trade_plan_engine import build_trade_execution_plan


def _parsed():
    return {
        "observed_at": "2026-12-09T06:30:00+00:00",
        "cfd_price": 3754.40,
        "future_price": 3779.50,
        "basis_diff": 25.10,
        "vol": 37.03,
        "dte": 0.43,
        "news_context": [],
        "raw_series": {
            "market_state": {
                "levels": {
                    "support_current": 3749.90,
                    "resistance_current": 3764.90,
                },
                "gamma": {
                    "net_gex": 98530000,
                    "gamma_flip": 3760.00,
                    "call_wall": 3764.90,
                    "put_wall": 3749.90,
                },
                "volatility": {"iv": 37.03},
                "flow": {"oi_change_put": 762, "oi_change_call": 452},
                "technical": {
                    "h4": {"trend": "neutral"},
                    "h1": {"trend": "bullish"},
                    "m15": {"trend": "bearish"},
                    "m5": {"trend": "neutral"},
                },
            }
        },
    }


def test_customer_commentary_can_render_shared_decision_object():
    parsed = _parsed()
    parsed["raw_series"]["market_state"]["decision"] = {"structural_bias": "MIXED"}
    ai = {"trade_plan": {"execution_plan": {"state": "WAIT", "preferred_setup": "WAIT_RANGE"}}}
    decision = build_decision_object(parsed, ai)
    article = render_market_commentary(parsed, ai, decision=decision)
    assert "🏛️ <b>XAUUSD ANALYSIS" in article
    assert "<b>สถานะตลาด:</b>" in article and "บีบตัวในกรอบ" in article
    assert "<b>มุมมองตลาด:</b>" in article
    assert "<b>OI และ Options:</b>" in article
    assert "<b>ความคาดหวังหลัก:</b>" in article
    assert "OI เป็นยอดสะสมที่เผยแพร่" in article
    assert "Positive Gamma" in article or "Negative Gamma" in article
    assert "GOLD MARKET COMMENTARY" not in article


def test_customer_trade_plan_can_render_shared_decision_object():
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "state": "ARMED",
        "primary_setup": {
            "side": "LONG",
            "order_type": "BUY_STOP",
            "entry": 3764.90,
            "stop": 3757.40,
            "targets": [3774.90, 3784.90, 3794.90, 3804.90, 3814.90],
        },
    }
    decision = build_decision_object(parsed, {})
    text = render_trade_plan(parsed, {}, decision=decision)
    assert "TRADE TICKET" in text
    assert "Side: BUY" in text and "Order type: BUY_STOP" in text
    assert "Entry: 3,764.90" in text
    assert "SL: 3,757.40" in text
    assert "TP1: 3,774.90" in text and "TP5: 3,814.90" in text


def test_macro_news_only_emits_fresh_high_medium_items():
    parsed = _parsed()
    parsed["news_context"] = [
        {
            "headline": "US CPI",
            "impact_tier": "HIGH",
            "freshness": "FRESH",
            "gold_bias": "POTENTIALLY_NEGATIVE",
        },
        {
            "headline": "Old story",
            "impact_tier": "MEDIUM",
            "freshness": "STALE",
        },
    ]
    text = render_macro_news(parsed, {})
    assert "ดัชนีราคาผู้บริโภคสหรัฐฯ (CPI)" in text
    assert "ตัวเลขที่สูงกว่าคาด" in text
    assert "ผลตอบแทนพันธบัตรหลังข่าว" in text
    assert "ผลกระทบ:" not in text
    assert "แนวทาง:" not in text
    assert "Old story" not in text


def test_desk_note_validity_matches_confirmation_window():
    schedule = desk_note_schedule("2026-12-09T06:30:00+00:00")
    assert schedule["slot"] == "13:30"
    assert schedule["valid_until_label"] == "09 Dec 2026 14:15"


def test_breakout_pending_uses_midpoint_stop_and_skips_sub_one_r_tp():
    state = {
        "price": {"cfd": 3758.0},
        "levels": {"support_current": 3749.90, "resistance_current": 3764.90},
        "decision": {"structural_bias": "MIXED"},
        "technical": {"m5": {"trend": "neutral", "atr14": 8.0}},
        "market_map": {
            "long_reclaim_trigger": 3764.90,
            "long_reclaim_stop": 3749.90,
            "long_reclaim_trade_targets": [3769.90, 3774.90, 3784.90],
            "short_breakdown_trigger": 3749.90,
            "short_breakdown_stop": 3764.90,
            "short_breakdown_trade_targets": [3744.90, 3734.90],
        },
        "action_zones": {"setups": {}},
        "order_flow": {},
    }
    plan = build_trade_execution_plan(state)
    buy = next(x for x in plan["pending_orders"] if x["order_type"] == "BUY_STOP")
    assert buy["stop"] == 3757.40
    assert buy["targets"][0] == 3774.90
    assert buy["rr"][0] >= 1.0


def test_telegram_formatters_use_paragraph_market_report_language_layer():
    from src.telegram import _render_unified_customer_messages
    from src.decision_object import build_decision_object

    parsed = _parsed()
    ai = {
        "trade_plan": {
            "execution_plan": {
                "state": "WAIT",
                "trade_permission": "PLACE_PENDING_ORDERS",
                "pending_orders": [{
                    "side": "LONG",
                    "order_type": "BUY_STOP",
                    "entry": 3764.90,
                    "stop": 3757.40,
                    "targets": [3774.90, 3784.90, 3794.90, 3804.90, 3814.90],
                    "rr": [1.33],
                    "risk_status": "PASS",
                }],
            }
        }
    }
    decision = build_decision_object(parsed, ai)
    analysis, trade_plan, news = _render_unified_customer_messages(parsed, ai, decision)

    assert "<b>OI BOT:</b>" in analysis
    assert "🏛️ <b>XAUUSD ANALYSIS —" in analysis
    assert "CFD: 3,754.40 | Fut: 3,779.50 | Diff: +25.10" in analysis
    assert "Executive Thesis" not in analysis
    assert "Derivatives and Volatility Microstructure Analysis" not in analysis
    assert "TRADE TICKET" in trade_plan
    assert "Side: BUY" in trade_plan and "Order type: BUY_STOP" in trade_plan
    assert "TP5: 3,814.90" in trade_plan
    assert news == ""


def test_breakout_stop_cap_is_half_box_on_narrow_range():
    state = {
        "price": {"cfd": 100.0},
        "levels": {"support_current": 97.0, "resistance_current": 103.0},
        "decision": {"structural_bias": "MIXED"},
        "technical": {"m5": {"trend": "neutral", "atr14": 5.0}},
        "market_map": {
            "long_reclaim_trigger": 103.0,
            "long_reclaim_stop": 97.0,
            "long_reclaim_trade_targets": [109.0],
            "short_breakdown_trigger": 97.0,
            "short_breakdown_stop": 103.0,
            "short_breakdown_trade_targets": [91.0],
        },
        "action_zones": {"setups": {}},
        "order_flow": {},
    }
    plan = build_trade_execution_plan(state)
    buy = next(x for x in plan["pending_orders"] if x["order_type"] == "BUY_STOP")
    assert buy["stop"] >= 100.0
    assert 103.0 - buy["stop"] <= 3.0


def test_macro_news_renders_forecast_previous_and_speech_without_fake_numbers():
    parsed = _parsed()
    parsed["news_context"] = [
        {
            "headline": "US CPI",
            "impact_tier": "HIGH",
            "freshness": "FRESH",
            "forecast": "2.7%",
            "previous": "2.9%",
        },
        {
            "headline": "Bessent Speaks",
            "impact_tier": "MEDIUM",
            "freshness": "FRESH",
            "forecast": None,
            "previous": None,
        },
    ]
    text = render_macro_news(parsed, {})
    assert "คาดการณ์: 2.7%" in text
    assert "ครั้งก่อน: 2.9%" in text
    assert "ถ้อยแถลงจากธนาคารกลางสหรัฐฯ (Fed)" in text
    assert "ประกาศจริง:" not in text


def test_commentary_contains_institutional_microstructure_causality_without_legacy_monologue():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state.update(
        {
            "range": {"low": 3761.12, "high": 3781.12},
            "decision": {"structural_bias": "BULLISH"},
            "liquidity": {"gate": "SWEEP_DETECTED", "preferred_event": "SELL_SIDE_SWEEP"},
        }
    )
    state["gamma"].update(
        {
            "net_gex": 109830000,
            "gamma_flip": 3725.03,
            "put_wall": 3761.12,
            "call_wall": 3801.12,
        }
    )
    state["flow"].update({"oi_change_put": 492, "oi_change_call": 304})
    parsed["cfd_price"] = 3780.72
    parsed["future_price"] = 3804.60
    parsed["basis_diff"] = 23.88
    parsed["vol"] = 30.56
    parsed["dte"] = 0.37
    parsed["raw_series"]["market_state"]["technical"] = {
        "h4": {"trend": "neutral"},
        "h1": {"trend": "bullish"},
        "m15": {"trend": "bullish"},
        "m5": {"trend": "bullish"},
    }

    ai = {
        "trade_plan": {
            "execution_plan": {
                "state": "WAIT",
                "route_bias": "BULLISH",
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "LONG",
                    "state": "ARMED",
                    "execution_ready": False,
                    "trigger": 3781.12,
                    "risk_status": "RR_BELOW_MIN",
                    "risk_warning": "TP1 reward/risk below minimum; wait for a pullback or retest before committing full risk.",
                },
            }
        }
    }
    text = render_market_commentary(parsed, ai)

    assert "โครงสร้างราคาและโมเมนตัม" in text
    assert "มุมมองออปชันและสถานะคงค้าง (OI)" in text
    assert "กลยุทธ์" in text
    assert "กลยุทธ์" in text
    assert "reaction" in text or "ยืนได้" in text
    assert "กวาดสภาพคล่องฝั่งขาย" in text
    assert "Positive Gamma" in text
    assert "Gamma Flip 3,725.03" in text
    assert "Put Wall 3,761.12" in text
    assert "Call Wall 3,801.12" in text
    assert "Put +492" in text
    assert "Call +304" in text
    assert "ยืนเหนือ 3,781.12" in text
    assert "RR_BELOW_MIN" not in text
    assert "สิ่งที่ผมให้น้ำหนักที่สุด" not in text
    assert "inventory ของ dealer" not in text
    assert "1H:" not in text
    assert "TODAY:" not in text


def test_commentary_does_not_infer_dealer_direction_from_oi_or_gamma():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state.update({
        "range": {"low": 3749.90, "high": 3764.90},
        "decision": {"structural_bias": "BEARISH"},
        "liquidity": {},
    })
    state["gamma"].update({
        "net_gex": -50000000,
        "gamma_flip": 3760.00,
        "put_wall": 3749.90,
        "call_wall": 3764.90,
    })
    state["flow"].update({"oi_change_put": 100, "oi_change_call": 200})
    text = render_market_commentary(parsed, {})
    assert "Negative Gamma" in text
    assert "dealer ถือสถานะฝั่งใด" not in text
    assert "ข้อมูล OI เป็นยอดสะสมที่เผยแพร่ ใช้ประเมินแนวปะทะร่วมกับพฤติกรรมราคาเท่านั้น" in text


def test_commentary_copy_filter_preserves_intended_paragraphs():
    from src.customer_briefing import _customer_copy_filter

    rendered = _customer_copy_filter("หัวข้อ\n\nย่อหน้าแรก  พร้อมข้อมูล\n\nย่อหน้าที่สอง")
    assert rendered == "หัวข้อ\n\nย่อหน้าแรก พร้อมข้อมูล\n\nย่อหน้าที่สอง"


def test_commentary_strips_raw_state_and_basis_fragments():
    parsed = _parsed()
    parsed["raw_series"]["market_state"]["range"] = {"low": 3749.9, "high": 3764.9}
    parsed["raw_series"]["market_state"]["decision"] = {"structural_bias": "MIXED"}
    text = render_market_commentary(parsed, {"trade_plan": {"execution_plan": {"state": "WAIT"}}})
    assert "สถานะตลาด:" not in text
    assert "ส่วนต่าง Futures-CFD" not in text


def test_macro_news_dedupes_same_currency_and_headline():
    parsed = _parsed()
    parsed["news_context"] = [
        {
            "currency": "USD",
            "headline": "ADP Weekly Employment Change",
            "impact_tier": "HIGH",
            "freshness": "FRESH",
            "previous": "16.5K",
        },
        {
            "currency": "USD",
            "headline": "ADP Weekly Employment Change",
            "impact_tier": "HIGH",
            "freshness": "FRESH",
            "previous": "21.0K",
        },
    ]
    text = render_macro_news(parsed, {})
    assert text.count("ตัวเลขการจ้างงานภาคเอกชน ADP") == 1
    assert text.count("ครั้งก่อน") == 1


def test_commentary_never_leaks_raw_dicts_or_rollover_debug_logs():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state.update({
        "thesis": {"version": "regime-v2", "regime": "TRANSITION", "bias": "MIXED"},
        "psychology": {
            "players": {
                "strongest": {
                    "hypothesis": {"version": "flow-v1", "read": {"state": "TRAPPED_BUYERS"}}
                }
            }
        },
    })
    parsed["expiration_rollover"] = True
    parsed["primary_expiration_code"] = "G2RZ6"
    text = render_market_commentary(
        parsed,
        {"thesis": {"summary": {"bad": "dict"}}, "risks": [{"raw": "dict"}]},
    )
    assert "{" not in text
    assert "}" not in text
    assert "Wyckoff" not in text
    assert "สัญญาหลักถูกสลับไป" not in text
    assert "regime-v2" not in text


def test_card1_renders_fe_metrics_naturally():
    parsed = _parsed()
    parsed["raw_series"]["fe_metrics"] = {
        "volatility_surface": {
            "term_regime": "BACKWARDATION",
            "skew_regime": "CALL_SKEW_DEMAND",
        },
        "basis": {"basis_zscore": 2.4},
        "regimes": {"vanna": "VANNA_TAILWIND", "charm": "CHARM_PINNING"},
    }
    text = render_market_commentary(parsed, {})
    assert "IV ระยะสั้นตึงกว่าสัญญาถัดไป" in text
    assert "25Δ Call skew เด่น" in text
    assert "Basis Z +2.40" in text
    assert "Vanna" in text
    assert "Charm" in text


def test_card1_has_exact_three_sections_and_no_chart_jargon():
    parsed = _parsed()
    text = render_market_commentary(parsed, {})
    assert text.count("<b>โครงสร้างราคาและโมเมนตัม</b>") == 1
    assert text.count("<b>มุมมองออปชันและสถานะคงค้าง (OI)</b>") == 1
    assert text.count("<b>กลยุทธ์</b>") == 1
    for banned in ("SMC", "Wyckoff", "CRT", "Elliott", "MSNR", "CISD", "BSL", "SSL", "FVG"):
        assert banned.lower() not in text.lower()
    assert "{" not in text
    assert "}" not in text


def test_card1_uses_nearby_delta_oi_when_source_strikes_exist():
    parsed = _parsed()
    parsed["future_price"] = 3779.50
    parsed["cfd_price"] = 3754.40
    parsed["raw_series"]["strike_rows"] = [
        {"strike": 3779.50, "oiPut": 1000, "oiCall": 1200, "oiPutChange": 15, "oiCallChange": 42},
        {"strike": 3794.50, "oiPut": 900, "oiCall": 1100, "oiPutChange": -10, "oiCallChange": 31},
        {"strike": 3749.50, "oiPut": 1500, "oiCall": 800, "oiPutChange": 27, "oiCallChange": -8},
    ]
    text = render_market_commentary(parsed, {})
    assert "ΔOI" in text
    assert "เหนือราคา" in text or "ใต้ราคา" in text


def test_card1_falls_back_to_source_walls_when_canonical_wall_missing():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state["gamma"]["call_wall"] = None
    state["gamma"]["put_wall"] = None
    parsed["raw_series"]["strike_rows"] = [
        {"strike": 3789.50, "oiCall": 2200, "oiPut": 500},
        {"strike": 3759.50, "oiCall": 400, "oiPut": 2600},
    ]
    text = render_market_commentary(parsed, {})
    assert "Call Wall 3,764.90" not in text
    assert "Call Wall" in text
    assert "Put Wall" in text


def test_card1_rejects_zero_or_wrong_side_walls():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state["gamma"]["call_wall"] = 0
    state["gamma"]["put_wall"] = 9999
    parsed["raw_series"]["strike_rows"] = [
        {"strike": 3794.50, "oiCall": 2400, "oiPut": 300},
        {"strike": 3749.50, "oiCall": 300, "oiPut": 2600},
    ]
    text = render_market_commentary(parsed, {})
    assert "Call Wall 3,769.40" in text
    assert "Put Wall 3,724.40" in text
    assert "Call Wall 0.00" not in text
    assert "Put Wall 9,999.00" not in text


def test_customer_card_labels_nearby_strike_values_as_delta_oi_not_distance():
    parsed = _parsed()
    parsed["raw_series"]["oi_positioning_rows"] = [
        {"strike": 3750.0, "oiCallChange": 40, "oiPutChange": 10},
        {"strike": 3745.0, "oiCallChange": 20, "oiPutChange": 39},
    ]
    parsed["cfd_price"] = 3754.4
    parsed["future_price"] = 3779.5
    decision = build_decision_object(parsed, {})
    from src.decision_object import render_market_analysis_card
    report = render_market_analysis_card(decision)
    assert "ΔOI ตาม Strike" in report
    assert "ไม่ใช่ระยะห่างจากราคาปัจจุบัน" in report
    assert "ระดับใกล้ราคา:" not in report


def test_macro_news_uses_thai_headline_and_clean_field_layout():
    parsed = _parsed()
    parsed["news_context"] = [{
        "headline": "US CPI YoY",
        "impact_tier": "HIGH",
        "freshness": "FRESH",
        "event_phase": "RELEASED",
        "time_ict": "19:30",
        "actual": "3.2%",
        "forecast": "3.0%",
        "previous": "2.9%",
    }]
    rendered = render_macro_news(parsed, {})
    assert "ดัชนีราคาผู้บริโภคสหรัฐฯ (CPI)" in rendered
    assert "19:30 น." in rendered
    assert "ผลจริง: 3.2%" in rendered
    assert "คาดการณ์: 3.0%" in rendered
    assert "ครั้งก่อน: 2.9%" in rendered
    assert "US CPI YoY" not in rendered
    assert "ผลต่อทองคำ:" in rendered


def test_macro_news_prefers_explicit_thai_translation_for_unmapped_headline():
    parsed = _parsed()
    parsed["news_context"] = [{
        "headline": "A newly named US macro release",
        "headline_th": "รายงานเศรษฐกิจสหรัฐฯ ฉบับใหม่",
        "impact_tier": "MEDIUM",
        "freshness": "FRESH",
    }]
    rendered = render_macro_news(parsed, {})
    assert "รายงานเศรษฐกิจสหรัฐฯ ฉบับใหม่" in rendered
    assert "A newly named US macro release" not in rendered


def test_unified_customer_report_includes_localized_fresh_macro_news():
    from src.market_analyst_v4 import render_customer_report

    parsed = _parsed()
    parsed["news_context"] = [{
        "headline": "US CPI",
        "impact_tier": "HIGH",
        "freshness": "FRESH",
        "event_phase": "RELEASED",
        "actual": "3.2%",
        "forecast": "3.0%",
        "previous": "2.9%",
    }]
    ai = {"_market_analyst_v3": {"narrative": {"market_analysis": "ภาพรวมตลาดยังรอการยืนยันจากระดับราคาสำคัญ"}}}
    decision = build_decision_object(parsed, ai)
    analysis, _trade_plan = render_customer_report(parsed, ai, decision)
    assert "ข่าวเศรษฐกิจที่มีผลต่อทองคำ" in analysis
    assert "ดัชนีราคาผู้บริโภคสหรัฐฯ (CPI)" in analysis
    assert "ผลจริง: 3.2%" in analysis
