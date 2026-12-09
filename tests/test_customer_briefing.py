from src.customer_briefing import render_market_commentary, render_trade_plan, render_macro_news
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


def test_commentary_uses_institutional_three_section_language():
    parsed = _parsed()
    parsed["raw_series"]["market_state"]["decision"] = {"structural_bias": "MIXED"}
    article = render_market_commentary(
        parsed,
        {"trade_plan": {"execution_plan": {"state": "WAIT", "preferred_setup": "WAIT_RANGE"}}},
    )
    assert "GOLD MARKET COMMENTARY" in article
    assert "โครงสร้างราคาและสภาพคล่อง" in article
    assert "มุมมองออปชันและภาวะ Gamma" in article
    assert "<b>กลยุทธ์:</b>" in article
    assert "รอบนี้ OI เปลี่ยน Put +762 · Call +452" in article
    assert "\n\n<b>โครงสร้างราคาและสภาพคล่อง</b>" in article
    assert "\n\n<b>มุมมองออปชันและภาวะ Gamma</b>" in article
    assert "Positive Gamma" in article
    assert "สิ่งที่ผมให้น้ำหนักที่สุด" not in article
    assert "inventory ของ dealer" not in article
    assert "แผนหลัก: Pending" not in article


def test_trade_plan_is_deterministic_and_reads_canonical_pending_order():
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
                    "targets": [3774.90, 3784.90],
                    "rr": [1.33, 2.67],
                    "risk_status": "PASS",
                }],
            }
        }
    }
    text = render_trade_plan(parsed, ai)
    assert "BUY STOP : <code>3,764.90</code>" in text
    assert "SL : <code>3,757.40</code> (7.5 จุด)" in text
    assert "TP1 : <code>3,774.90</code> (1.33R)" in text
    assert "ใช้ได้ถึง: 09 Dec 2026 13:15" not in text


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
    assert "US CPI" in text
    assert "ผลกระทบ:" in text
    assert "แนวทาง:" in text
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


def test_telegram_formatters_use_same_three_card_language_layer():
    from src.telegram import _format_analysis_message, _format_trade_plan_message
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
                    "targets": [3774.90],
                    "rr": [1.33],
                    "risk_status": "PASS",
                }],
            }
        }
    }
    commentary = _format_analysis_message(parsed, ai)
    plan = _format_trade_plan_message(parsed, ai)
    assert "GOLD MARKET COMMENTARY" in commentary
    assert "🎯 TRADE PLAN — XAUUSD" in plan
    assert "ใช้ได้ถึง: 09 Dec 2026 14:15" in plan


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
    assert "ก่อนหน้า: 2.9%" in text
    assert "ประเภท: ถ้อยแถลง/รายงาน ไม่มีตัวเลขคาดการณ์ล่วงหน้า" in text


def test_commentary_contains_institutional_microstructure_causality_without_legacy_monologue():
    parsed = _parsed()
    state = parsed["raw_series"]["market_state"]
    state.update(
        {
            "range": {"low": 3761.12, "high": 3781.12},
            "decision": {"structural_bias": "BULLISH"},
            "liquidity": {"gate": "WAITING", "preferred_event": "SELL_SIDE_SWEEP"},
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

    assert "\n\n<b>โครงสร้างราคาและสภาพคล่อง</b>" in text
    assert "\n\n<b>มุมมองออปชันและภาวะ Gamma</b>" in text
    assert "\n\n<b>กลยุทธ์การเข้าทำและเงื่อนไขความเสี่ยง</b>" in text
    assert "Range Acceptance" in text
    assert "Liquidity Sweep" in text
    assert "Positive Gamma" in text
    assert "Gamma Flip 3,725.03" in text
    assert "Put Wall 3,761.12" in text
    assert "Call Wall 3,801.12" in text
    assert "Put +492" in text
    assert "Call +304" in text
    assert "M15 ปิดเหนือ 3,781.12" in text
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
    assert text.count("ADP Weekly Employment Change") == 1
    assert text.count("ก่อนหน้า:") == 1

def test_trade_plan_active_order_uses_tracker_and_performance_stats():
    parsed = _parsed()
    parsed["raw_series"]["active_trade_state"] = {
        "status": "RUNNING",
        "side": "LONG",
        "entry": 3750.0,
        "current_price": 3756.0,
        "original_stop": 3742.0,
        "active_stop": 3742.0,
        "targets": [3760.0, 3770.0],
        "rr": [1.25, 2.5],
        "hit_tps": [],
        "performance": {
            "total": 10,
            "win_rate": 60.0,
            "net_r": 8.0,
            "expectancy_r": 0.8,
        },
    }
    ai = {
        "trade_plan": {
            "execution_plan": {
                "active_trade_state": parsed["raw_series"]["active_trade_state"],
                "performance": parsed["raw_series"]["active_trade_state"]["performance"],
            }
        }
    }
    text = render_trade_plan(parsed, ai)
    assert "🔄 ACTIVE ORDER TRACKER — XAUUSD" in text
    assert "Win Rate 60.0%" in text
    assert "Net +8.0R (10 เทรด)" in text
    assert "Expectancy +0.80R" in text


def test_macro_news_formats_home_sales_millions_and_distinguishes_inventory():
    parsed = _parsed()
    parsed["news_context"] = [
        {
            "currency": "USD",
            "headline": "Existing Home Sales",
            "impact_tier": "MEDIUM",
            "freshness": "FRESH",
            "forecast": "3.65B",
            "previous": "3.75M",
        },
        {
            "currency": "USD",
            "headline": "Final Wholesale Inventories m/m",
            "impact_tier": "MEDIUM",
            "freshness": "FRESH",
            "forecast": "0.8",
            "previous": "0.9%",
        },
    ]
    text = render_macro_news(parsed, {})
    assert "3.65M" in text
    assert "3.65B" not in text
    assert "0.8%" in text
    assert "สต็อกสินค้า" in text
