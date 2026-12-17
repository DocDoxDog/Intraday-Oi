from src.decision_object import build_decision_object
from src.market_analyst_v4 import (
    build_v4_scenarios,
    render_customer_report,
    render_v4_bundle,
)


def _parsed(*, truth="FRESH", cfd=4142.0):
    market_state = {
        "range": {"low": 4136.0, "high": 4146.0},
        "levels": {
            "support_current": 4136.0,
            "resistance_current": 4146.0,
            "support_deep": 4130.0,
            "resistance_far": 4195.0,
        },
        "gamma": {
            "net_gex": -27_000_000,
            "gamma_mean": 4140.0,
            "positive_gamma_zone": 4160.0,
            "negative_gamma_zone": 4100.0,
            "call_wall": 4180.0,
            "put_wall": 4080.0,
        },
        "data_health": {"status": "OK"},
        "analysis_audit": {"status": "PASS"},
        "decision_framework": {
            "steps": {"1_market_state": {"htf_structure": "bullish"}}
        },
        "technical": {
            "h4": {"trend": "bullish", "swing_low": 4130.0},
            "h1": {"trend": "bullish", "swing_low": 4130.0},
            "m15": {"trend": "bullish"},
            "m5": {"trend": "bullish", "bos": "bullish"},
        },
        "market_map": {
            "long_trigger": 4141.0,
            "short_trigger": 4076.0,
            "long_invalidation": 4130.0,
            "short_invalidation": 4195.0,
            "structural_resistance_nodes": [4146.0, 4161.0, 4176.0],
            "structural_support_nodes": [4060.0, 4040.0],
            "call_wall": 4180.0,
            "put_wall": 4080.0,
            "pivot": 4140.0,
            "source": "QUIKSTRIKE_GEX_STRIKES_NORMALIZED_TO_CFD",
            "roles": {"long_trigger": "CALL_WALL_RECLAIM", "short_trigger": "PUT_WALL_BREAKDOWN"},
        },
    }
    if truth != "FRESH":
        market_state["data_truth"] = truth
    return {
        "observed_at": "2026-12-14T00:45:00+00:00",
        "cfd_price": cfd,
        "future_price": cfd + 14.64,
        "basis_diff": 14.64,
        "vol": 21.69,
        "dte": 0.99,
        "delivery_price_snapshot": {
            "price": 4139.50,
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-14T00:44:30+00:00",
            "received_at": "2026-12-14T00:44:35+00:00",
            "snapshot_id": "snap-fresh-001",
            "quality_status": "FRESH",
        },
        "raw_series": {
            "data_truth": truth,
            "market_state": market_state,
            "canonical_execution_plan": {
                "state": "CONFIRMED",
                "trade_permission": "ENTER_CONDITION_SATISFIED",
                "risk_status": "PASS",
                "primary_setup": {
                    "side": "LONG",
                    "order_type": "BUY_STOP",
                    "trade_permission": "ENTER_CONDITION_SATISFIED",
                    "risk_status": "PASS",
                    "execution_ready": True,
                },
            },
        },
        "news_context": [],
    }


def test_v4_bundle_is_three_cards_and_does_not_emit_legacy_sections():
    parsed = _parsed()
    decision = build_decision_object(parsed, {})
    read, market_map, scenario = render_v4_bundle(parsed, {}, decision)

    assert "MARKET READ · V4" in read
    assert "MARKET MAP · V4" in market_map
    assert "SCENARIO / TRADE PLAN · V4" in scenario
    assert "Expectation:" in read
    assert "STRUCTURAL RESISTANCE" in market_map
    assert "GAMMA CONTEXT — NOT EXECUTION TARGETS" in market_map
    assert "LONG SCENARIO" in scenario and "SHORT SCENARIO" in scenario
    assert "Executive Thesis" not in read
    assert "Derivatives and Volatility Microstructure Analysis" not in read
    assert "Entry:" not in scenario and "SL:" not in scenario and "TP1:" not in scenario


def test_v4_scenario_requires_all_gates_before_entry_permission():
    parsed = _parsed()
    decision = build_decision_object(parsed, {})
    result = build_v4_scenarios(parsed, {}, decision)
    long = result["scenarios"]["long"]

    assert long["status"] == "CONFIRMED"
    assert long["execution_eligible"] is True
    assert long["risk_gate"]["entry_permitted"] is True
    assert long["risk_gate"]["reason"] == "ALL_GATES_PASSED"


def test_v4_stale_reference_blocks_entry_even_when_structure_is_confirmed():
    parsed = _parsed()
    parsed["delivery_price_snapshot"]["quality_status"] = "STALE"
    decision = build_decision_object(parsed, {})
    result = build_v4_scenarios(parsed, {}, decision)
    long = result["scenarios"]["long"]

    assert long["status"] == "CONFIRMED"
    assert long["risk_gate"]["source_quality_ok"] is False
    assert long["risk_gate"]["entry_permitted"] is False


def test_v4_invalidated_scenario_does_not_remain_armed():
    parsed = _parsed(cfd=4125.0)
    result = build_v4_scenarios(parsed, {}, build_decision_object(parsed, {}))

    assert result["scenarios"]["long"]["status"] == "INVALIDATED"


def test_v4_fallback_does_not_reuse_or_duplicate_legacy_narrative():
    parsed = _parsed(truth="STALE")
    parsed["delivery_price_snapshot"]["quality_status"] = "STALE"
    legacy_story = (
        "ข้อความ legacy ที่มีคำอธิบายตลาด OI และ Gamma แบบยาว "
        "ซึ่งไม่ควรถูกนำมาใส่ซ้ำใน V4"
    )
    ai_result = {
        "market_overview": legacy_story,
        "final_trade_idea": legacy_story,
        "data_limitations": [
            "LLM output unavailable or rejected: LLM_TASK_FAILED:market.analyst_v3:GEMINI_HTTP_ERROR:HTTP_400",
            "Quant risk flags: NEAR_EXPIRY",
        ],
    }
    decision = build_decision_object(parsed, ai_result)
    read, market_map, scenario = render_v4_bundle(parsed, ai_result, decision)

    assert legacy_story not in read
    assert "ANALYST STATUS" in read
    assert "AI narrative unavailable" in read
    assert "LLM_TASK_FAILED" not in read
    assert "GEMINI_HTTP_ERROR" not in read
    assert "Quant risk flags: NEAR_EXPIRY" in read
    assert "MARKET MAP · V4" in market_map
    assert "SCENARIO / TRADE PLAN · V4" in scenario
    assert "ENTRY PERMISSION: BLOCKED" in scenario


def test_v4_deduplicates_repeated_v3_narrative_sections():
    parsed = _parsed()
    repeated = "ราคายังอยู่ในกรอบและรอ confirmation ที่ขอบกรอบ"
    ai_result = {
        "_market_analyst_v3": {
            "narrative": {
                "now": repeated,
                "change": "ยังไม่มี baseline เปรียบเทียบที่ผ่านเกณฑ์",
                "why": "Negative gamma เป็น volatility context ไม่ใช่ทิศทางอัตโนมัติ",
                "conflict": "H4 bearish แต่ intraday ยังเป็นกลาง",
                "action": repeated,
            }
        }
    }
    decision = build_decision_object(parsed, ai_result)
    read, _, _ = render_v4_bundle(parsed, ai_result, decision)

    assert read.count(repeated) == 1

def test_customer_report_restores_paragraph_layout_and_integrates_v3_narrative():
    parsed = _parsed()
    ai_result = {
        "_market_analyst_v3": {
            "narrative": {
                "now": "ราคากำลังทดสอบขอบบนของกรอบจากข้อมูลรอบล่าสุด",
                "change": "เมื่อเทียบกับ snapshot ก่อนหน้า แรงซื้อเริ่มชะลอลง",
                "why": "Gamma เชิงลบทำให้การเคลื่อนไหวหลังหลุดระดับสำคัญมีโอกาสขยายตัว",
                "conflict": "โครงสร้าง H4 ยังเป็นขาขึ้น แต่แรงส่งระยะสั้นอ่อนลง",
                "action": "รอการยืนยันจากราคาแทนการไล่ตามการเคลื่อนไหว",
                "macro": "ตลาดกำลังติดตามข้อมูลเศรษฐกิจสหรัฐฯ และทิศทาง Treasury yields",
                "derivatives": "IV ระยะสั้นสะท้อนความไม่แน่นอนที่สูงขึ้นใกล้วันหมดอายุ",
                "positioning": "การกระจุกตัวของ OI เป็นเพียงบริบท ไม่ใช่หลักฐานยืนยัน Inventory ของ Dealer",
            }
        }
    }
    decision = build_decision_object(parsed, ai_result)
    analysis, trade_plan = render_customer_report(parsed, ai_result, decision)

    assert "🏛️ <b>XAUUSD ANALYSIS —" in analysis
    assert "CFD: 4,142.00 | Fut: 4,156.64 | Diff: +14.64" in analysis
    assert "IV: 21.69% | DTE: 0.99 วัน" in analysis
    assert "ค่า GEX:" in analysis and "Gamma:" in analysis
    assert "Put Wall:" in analysis and "Call Wall:" in analysis
    assert "<b>มุมมองตลาด:</b>" in analysis
    assert "<b>OI และ Options:</b>" in analysis
    assert "<b>ความคาดหวังหลัก:</b>" in analysis
    assert "ราคากำลังทดสอบขอบบนของกรอบ" not in analysis
    assert "IV ระยะสั้นสะท้อนความไม่แน่นอน" not in analysis
    assert "Executive Thesis" not in analysis
    assert "Derivatives and Volatility Microstructure Analysis" not in analysis
    assert "ข่าวและปัจจัยวันนี้" not in analysis
    assert "XAUUSD TRADE PLAN" in trade_plan
    assert "NO TRADE — TICKET VALIDATION FAILED" in trade_plan
    assert "Entry:" not in trade_plan and "SL:" not in trade_plan and "TP1:" not in trade_plan





def test_customer_report_replaces_thin_llm_story_with_source_bound_integrated_fallback():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state["flow"] = {"oi_change_put": 120.0, "oi_change_call": 95.0}
    state["volatility"] = {"iv": 22.5}
    state["liquidity"] = {"gate": "WAITING", "preferred_event": "BUY_SIDE_SWEEP"}
    parsed["raw_series"]["market_psychology"] = {
        "squeeze": {"status": "DEVELOPING", "score": 3, "direction": "DOWN"},
        "price_journey": {
            "timeframes": {
                "m15": {"origin_close": 4138.0, "move_from_origin": 4.0}
            }
        },
    }
    ai_result = {
        "_market_analyst_v3": {
            "narrative": {
                "market_analysis": "โครงสร้างราคายังเป็นขาลงและรอสัญญาณยืนยัน"
            }
        }
    }

    decision = build_decision_object(parsed, ai_result)
    analysis, _ = render_customer_report(parsed, ai_result, decision)

    assert "โครงสร้างราคายังเป็นขาลงและรอสัญญาณยืนยัน" not in analysis
    for token in ("H4", "H1", "M15", "M5", "OI", "Gamma", "IV", "สภาพคล่อง"):
        assert token in analysis
    assert "<b>มุมมองตลาด:</b>" in analysis
    assert "<b>OI และ Options:</b>" in analysis
    assert "<b>ความคาดหวังหลัก:</b>" in analysis


def test_customer_report_never_falls_back_to_legacy_fragmented_analysis():
    parsed = _parsed()
    ai_result = {
        "_market_analyst_v3": {
            "narrative": {
                "change": "LEGACY CHANGE SECTION",
                "why": "LEGACY WHY SECTION",
                "macro": "LEGACY MACRO SECTION",
                "derivatives": "LEGACY DERIVATIVES SECTION",
                "positioning": "LEGACY POSITIONING SECTION",
                "action": "LEGACY ACTION SECTION",
            }
        }
    }
    decision = build_decision_object(parsed, ai_result)
    analysis, _ = render_customer_report(parsed, ai_result, decision)

    assert "LEGACY CHANGE SECTION" not in analysis
    assert "LEGACY WHY SECTION" not in analysis
    assert "LEGACY MACRO SECTION" not in analysis
    assert "LEGACY DERIVATIVES SECTION" not in analysis
    assert "LEGACY POSITIONING SECTION" not in analysis
    assert "LEGACY ACTION SECTION" not in analysis
    assert "<b>มุมมองตลาด:</b>" in analysis
    assert "<b>OI และ Options:</b>" in analysis
    assert "<b>ความคาดหวังหลัก:</b>" in analysis


def test_customer_report_uses_one_integrated_macro_aware_story():
    parsed = _parsed()
    parsed["news_context"] = [{
        "headline": "US CPI",
        "actual": "3.1%",
        "forecast": "2.9%",
        "previous": "2.8%",
        "impact_tier": "HIGH",
        "freshness": "FRESH",
        "event_phase": "RELEASED",
    }]
    story = (
        "ราคาทองยังแกว่งในกรอบและยังไม่มีแรงยืนยันให้เลือกทาง "
        "ตัวเลข CPI ออกมาสูงกว่าคาดเมื่อเทียบ Actual 3.1% กับ Forecast 2.9% "
        "แต่ Previous ที่ปรับแก้แล้วต้องใช้ค่าจากแหล่งข้อมูลจริง "
        "จึงต้องดู USD และ Treasury yields พร้อมปฏิกิริยาทองคำก่อนให้น้ำหนักฝั่งขาย "
        "ตอนนี้ WAIT จนกว่าจะมีการยืนยันที่ขอบกรอบ"
    )
    ai_result = {
        "_market_analyst_v3": {
            "narrative": {
                "now": story,
                "change": "ข้อมูล baseline ยังไม่ครบ",
                "why": "ข้อความสนับสนุนภายในที่ไม่ควรแสดงซ้ำ",
                "macro": "ข้อความ macro ซ้ำที่ไม่ควรแสดงเป็น section แยก",
            }
        }
    }
    decision = build_decision_object(parsed, ai_result)
    analysis, _ = render_customer_report(parsed, ai_result, decision)

    assert story not in analysis
    assert "ดัชนีราคาผู้บริโภคสหรัฐฯ (CPI)" in analysis
    assert "ผลจริง: 3.1%" in analysis
    assert "คาดการณ์: 2.9%" in analysis
    assert "baseline ยังไม่ครบ" not in analysis
    assert "ข้อความ macro ซ้ำ" not in analysis
    assert analysis.count("🏛️ <b>XAUUSD ANALYSIS") == 1
    assert "<b>มุมมองตลาด:</b>" in analysis
    assert "<b>OI และ Options:</b>" in analysis
    assert "<b>ความคาดหวังหลัก:</b>" in analysis



def test_customer_report_uses_deterministic_unified_narrative_when_gemini_fails():
    from src.deterministic_analyst import build_deterministic_fallback

    parsed = _parsed()
    fallback = build_deterministic_fallback(
        parsed,
        {},
        error="LLM_TASK_FAILED:market.analyst_v3:GEMINI_HTTP_ERROR:HTTP_429",
    )
    decision = build_decision_object(parsed, fallback)
    analysis, _ = render_customer_report(parsed, fallback, decision)

    expected = fallback["_market_analyst_v3"]["narrative"]["market_analysis"]
    assert expected not in analysis
    assert "<b>มุมมองตลาด:</b>" in analysis
    assert "<b>OI และ Options:</b>" in analysis
    assert "<b>ความคาดหวังหลัก:</b>" in analysis
    assert "ยังไม่ส่งบทวิเคราะห์แบบรวมชุดเดียว" not in analysis
    assert "NOW" not in analysis
    assert "CHANGE" not in analysis


def test_customer_report_restores_three_distinct_analysis_sections_and_header_labels():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state["flow"] = {"oi_change_put": 173.0, "oi_change_call": 175.0}
    state["volatility"] = {"iv": 36.28}
    state["liquidity"] = {"gate": "WAITING", "preferred_event": "SELL_SIDE_SWEEP"}
    parsed["raw_series"]["market_psychology"] = {
        "squeeze": {"status": "DEVELOPING", "score": 2, "direction": "DOWN"}
    }
    ai_result = {"_market_analyst_v3": {"narrative": {
        "market_analysis": "ราคาทองอยู่ในโครงสร้างขาลงและกำลังทดสอบแนวรับสำคัญ โดยแรงขายจะได้เปรียบต่อเมื่อราคายืนยันการหลุดระดับและไม่สามารถกลับขึ้นมายืนได้ ขณะที่ความผันผวนและสภาพคล่องอาจทำให้การเคลื่อนไหวขยายตัวเร็วขึ้น จึงต้องติดตามการตอบสนองของราคาและข่าวเศรษฐกิจประกอบกัน"
    }}}
    decision = build_decision_object(parsed, ai_result)
    analysis, _ = render_customer_report(parsed, ai_result, decision)
    assert "CFD:" in analysis and "Fut:" in analysis and "Diff:" in analysis
    assert "ระดับ Max Pain:" in analysis and "ค่า GEX:" in analysis
    assert "Put Wall:" in analysis and "Call Wall:" in analysis
    assert analysis.count("<b>มุมมองตลาด:</b>") == 1
    assert analysis.count("<b>OI และ Options:</b>") == 1
    assert analysis.count("<b>ความคาดหวังหลัก:</b>") == 1


def test_customer_report_explains_stale_spot_reference_inside_market_view():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "snapshot_id": "spot-stale-1320",
        "symbol": "XAU/USD",
        "source": "twelve_data",
        "quality_status": "MOVED_AFTER_ANALYSIS",
        "price": 3680.89,
        "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
    }
    ai_result = {"price_refresh": {"status": "PRICE_MOVED", "new_entries_allowed": False}}
    decision = build_decision_object(parsed, ai_result)
    analysis, _ = render_customer_report(parsed, ai_result, decision)

    assert "<b>มุมมองตลาด:</b>" in analysis
    assert "Spot Reference รอบส่งอยู่ในสถานะ MOVED_AFTER_ANALYSIS" in analysis
    assert "ไม่ใช่ราคา execution ของ Exness XAUUSDm" in analysis
    assert "<b>ความคาดหวังหลัก:</b>" in analysis
