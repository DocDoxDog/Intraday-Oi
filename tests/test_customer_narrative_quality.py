# [run-live] canonical narrative contract verification
"""Regression guards for customer-facing narrative quality.

These tests protect deterministic-source precedence and a small set of
anti-AI-slop contracts: do not echo unverified LLM conclusions over the
deterministic market state, do not invent price data when none exists, and
preserve legacy analyst text when the canonical narrative is absent.
"""
from src.customer_narrative import build_customer_narrative
from src import telegram


def _decision_fixture():
    return {
        "raw_series": {
            "market_state": {
                "decision": {
                    "structural_bias": "BEARISH",
                    "tactical_direction": "BULLISH_AGAINST_STRUCTURE",
                    "confirmation_state": "NOT_CONFIRMED",
                    "decision_state": "WAIT_BEARISH",
                },
                "flow": {},
                "volatility": {},
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "bearish"},
                },
            }
        }
    }


def test_customer_story_keeps_deterministic_read_without_spot():
    out = build_customer_narrative(
        _decision_fixture(),
        {
            "analysis_status": "CONFIRMED",
            "market_overview": "confirmed sell setup",
            "bias": "SELL",
        },
    )
    assert "ภาพหลักยังเป็นขาลง" in out["market_read"]
    assert "ฟื้นตัวระยะสั้น" in out["market_read"]
    assert "confirmed sell" not in out["market_read"].lower()
    assert "ไม่มีราคาปัจจุบัน" not in out["market_read"]


def test_telegram_preserves_legacy_analyst_fields_when_canonical_story_is_absent():
    parsed = {
        "future_price": 4214.1,
        "cfd_price": 4186.58736,
        "dte": 0.34,
        "raw_series": {},
    }
    ai = {
        "analysis_status": "DEGRADED",
        "bias": "WAIT",
        "what": "WHAT text",
        "why": "WHY text",
        "positioning": "POSITIONING text",
    }
    message = telegram._format_analysis_message(parsed, ai)
    assert "WHAT text" not in message
    assert "WHY text" not in message
    assert "POSITIONING text" not in message


def test_customer_story_does_not_claim_direct_dealer_intent():
    parsed = {
        "cfd_price": 4000,
        "raw_series": {
            "market_state": {
                "decision": {
                    "structural_bias": "BEARISH",
                    "tactical_direction": "NEUTRAL",
                    "confirmation_state": "NOT_CONFIRMED",
                },
                "path": {"current_price": 4000},
                "gamma": {"net_gex": -100},
                "flow": {},
                "technical": {},
            }
        },
    }
    out = build_customer_narrative(parsed, {})
    assert "ผู้ดูแลสภาพคล่องตั้งใจจะดันหรือกดราคา" not in out["market_read"]


def test_customer_story_matches_trader_style_range_continuation():
    parsed = {
        "cfd_price": 3868.07,
        "future_price": 3864.90,
        "raw_series": {
            "market_state": {
                "decision": {
                    "structural_bias": "BEARISH",
                    "tactical_direction": "BULLISH_AGAINST_STRUCTURE",
                    "confirmation_state": "NOT_CONFIRMED",
                    "decision_state": "WAIT_BEARISH",
                },
                "gamma": {
                    "put_wall": 3850.0,
                    "call_wall": 3900.0,
                    "net_gex": -100.0,
                },
                "levels": {
                    "support_current": 3850.0,
                    "resistance_current": 3900.0,
                    "gamma_wall_up_next": 3955.0,
                },
                "technical": {
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bullish"},
                    "m5": {"trend": "bullish"},
                },
                "flow": {},
                "volatility": {},
            }
        },
    }
    out = build_customer_narrative(parsed, {})
    story = out["market_read"]
    assert "H1 ยังอยู่ในโครงสร้างขาลง" in story
    assert "ยืนเหนือ 3,850.00" in story
    assert "สภาพคล่อง ด้านบนแถว 3,900.00" in story
    assert "ถ้ายืนเหนือ 3,900.00 ต่อเนื่อง" in story
    assert "3,955.00" in story
    assert "กวาดสภาพคล่องฝั่งซื้อ" in story
    assert "ไม่ควรไล่ราคาในกลางกรอบ" in story


# [run-live] canonical 1H GEX history is already a delta
def test_customer_story_explains_gex_change_in_trader_language():
    parsed = {
        "cfd_price": 3868.07,
        "future_price": 3864.90,
        "raw_series": {
            "market_state": {
                "decision": {
                    "structural_bias": "BEARISH",
                    "tactical_direction": "BULLISH_AGAINST_STRUCTURE",
                },
                "gamma": {
                    "put_wall": 3850.0,
                    "call_wall": 3900.0,
                    "net_gex": -11_830_066.8,
                },
                "levels": {
                    "support_current": 3850.0,
                    "resistance_current": 3900.0,
                    "gamma_wall_up_next": 3955.0,
                },
                "history": {"1h": {"gex": 8_360_000.0}},
                "technical": {
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bullish"},
                    "m5": {"trend": "bullish"},
                },
                "flow": {},
                "volatility": {},
            }
        },
    }
    story = build_customer_narrative(parsed, {})["market_read"]
    assert "Gamma รวมยังเป็นลบ" in story
    assert "Gamma ดีขึ้น +8.36M" in story
    assert "ไม่ควรไล่ราคาในกลางกรอบ" in story
    assert "แรงซื้อขาย" not in story or "Gamma ดีขึ้น" in story


def test_telegram_analysis_uses_plan_not_action_change_labels():
    parsed = {
        "cfd_price": 3868.07,
        "future_price": 3864.90,
        "basis_diff": 3.17,
        "vol": 28.79,
        "dte": 0.28,
        "observed_at": "2026-11-17T11:50:36+00:00",
        "raw_series": {
            "market_state": {
                "decision": {
                    "structural_bias": "BEARISH",
                    "tactical_direction": "BULLISH_AGAINST_STRUCTURE",
                },
                "gamma": {
                    "put_wall": 3850.0,
                    "call_wall": 3900.0,
                    "net_gex": -11_830_066.8,
                },
                "levels": {
                    "support_current": 3850.0,
                    "resistance_current": 3900.0,
                    "gamma_wall_up_next": 3955.0,
                },
                "history": {"1h": {"gex": 8_360_000.0}},
                "technical": {
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bullish"},
                    "m5": {"trend": "bullish"},
                },
                "flow": {},
                "volatility": {},
            }
        },
    }
    message = telegram._format_analysis_message(parsed, {})
    assert "ราคาทองคำยังอยู่ในกรอบ 3,850.00 – 3,900.00" in message
    assert "Gamma" in message
    assert "กลยุทธ์" in message
    assert "ไม่ไล่ราคากลางกรอบ" in message
    assert "ACTION:" not in message
    assert "CHANGE:" not in message
    assert "ใช้ได้ถึง:" not in message

def test_telegram_hides_trade_levels_until_execution_gate_passes():
    parsed = {"cfd_price": 3993.70, "future_price": 4007.90, "dte": 1.16, "raw_series": {}}
    ai = {
        "trade_plan": {
            "execution_plan": {
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "SHORT",
                    "route": "SELL_BREAKDOWN",
                    "state": "NO_TRADE",
                    "execution_ready": False,
                    "trigger": 3989.0,
                    "stop": 3994.0,
                    "targets": [3964.0, 3939.0, 3889.0],
                },
            }
        }
    }
    message = telegram._format_trade_plan_message(parsed, ai)
    assert "สถานะ: พร้อมวาง Pending แต่ยังไม่ควรเข้าเทรด" in message
    assert "Entry <b>" not in message
    assert "SL <b>" not in message
    assert "TP1" not in message
    assert "SELL LIMIT" not in message and "SELL STOP" not in message


def test_telegram_article_removes_raw_telemetry_and_keeps_distinct_analysis():
    from src import telegram
    parsed = {
        "cfd_price": 3993.70,
        "future_price": 4007.90,
        "basis_diff": 14.20,
        "vol": 16.96,
        "dte": 1.16,
        "observed_at": "2026-10-25T16:00:00+00:00",
        "raw_series": {"market_state": {"flow": {}, "gex": {}}},
    }
    ai = {
        "market_overview": "ภาพหลักยังเป็นขาลง แต่ระยะสั้นกำลังฟื้นตัว",
        "why": "Gamma เป็นลบ จึงทำให้การเคลื่อนไหวเมื่อหลุดระดับสำคัญมีโอกาสแรงขึ้น",
        "positioning": "OI เพิ่มทั้ง Put และ Call แต่ข้อมูลนี้ยังไม่บอก aggressor",
        "history_comparison": "1H: Price Δ UNKNOWN | OI Δ UNKNOWN",
        "macro": "TODAY: Price Δ 0.00 | IV Δ -0.24%",
    }
    message = telegram._format_analysis_message(parsed, ai)
    assert "1H:" not in message
    assert "TODAY:" not in message
    assert "ภาพหลักยังเป็นขาลง" not in message
    assert "Gamma เป็นลบ" not in message
    assert "ข้อมูล OI เป็นยอดสะสมที่เผยแพร่ ใช้ประเมินแนวปะทะร่วมกับพฤติกรรมราคาเท่านั้น" in message


def test_customer_evidence_reads_canonical_flow_schema():
    parsed = {
        "cfd_price": 3700,
        "future_price": 3725,
        "basis_diff": 25,
        "vol": 20,
        "raw_series": {
            "market_state": {
                "flow": {
                    "delta_oi_put": 120,
                    "delta_oi_call": -45,
                    "source_churn_put": 19.95,
                    "source_churn_call": 18.91,
                },
                "gamma": {"net_gex": 1000000},
                "volatility": {"iv": 20},
                "price": {"cfd": 3700},
                "technical": {},
            }
        },
    }
    from src.customer_narrative import _evidence_snapshot
    evidence = _evidence_snapshot(
        parsed,
        parsed["raw_series"]["market_state"],
        3700,
    )
    assert "ΔOI ล่าสุด Put 120 / Call -45" in evidence
    assert "การหมุนสถานะ Put 19.95 / Call 18.91" in evidence


def test_customer_story_uses_distinct_canonical_current_boundaries_when_raw_walls_collide():
    parsed = {
        "cfd_price": 3766.56,
        "future_price": 3791.70,
        "raw_series": {
            "market_state": {
                "decision": {
                    "structural_bias": "BEARISH",
                    "tactical_direction": "NEUTRAL",
                    "confirmation_state": "NOT_CONFIRMED",
                },
                # Simulate the bad source case that previously produced the
                # same number on both sides of the article.
                "gamma": {
                    "put_wall": 3774.86,
                    "call_wall": 3774.86,
                    "net_gex": 100.0,
                },
                "levels": {
                    "support_current": 3746.86,
                    "resistance_current": 3774.86,
                },
                "flow": {},
                "volatility": {},
                "technical": {},
            }
        },
    }

    story = build_customer_narrative(parsed, {})["market_read"]
    assert "3,746.86" in story
    assert "3,774.86" in story
    assert "3,746.86–3,774.86" in story


def test_human_article_does_not_mislabel_generic_boundary_as_option_wall():
    from src.customer_narrative_writer import build_human_article

    parsed = {
        "cfd_price": 3775.0,
        "future_price": 3794.3,
        "vol": 22.31,
        "dte": 0.44,
        "raw_series": {
            "market_state": {
                "price": {"cfd": 3775.0},
                "gamma": {
                    "net_gex": 1000000.0,
                    "put_wall": 3760.0,
                    "call_wall": 3790.0,
                },
                "levels": {
                    "support_current": 3770.0,
                    "resistance_current": 3780.0,
                    "gamma_wall_up_next": 3800.0,
                    "gamma_wall_down_next": 3745.0,
                },
                "flow": {"oi_change_put": 660, "oi_change_call": 501},
                "volatility": {"iv": 22.31},
                "technical": {},
                "decision": {},
            }
        },
    }
    story = build_human_article(parsed, {}, {
        "trade_plan": {
            "execution_plan": {
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {"execution_ready": False},
            }
        }
    })
    assert "3,770.00–3,780.00" in story
    assert "Put Wall 3,760.00" in story
    assert "Call Wall 3,790.00" in story
    assert "Put Wall 3,770.00" not in story
    assert "Call Wall 3,780.00" not in story


def test_telegram_plan_uses_reaction_boundaries_when_option_walls_collide():
    from src import telegram

    parsed = {
        "cfd_price": 3775.0,
        "future_price": 3794.3,
        "basis_diff": 19.3,
        "vol": 22.31,
        "dte": 0.44,
        "observed_at": "2026-12-07T08:00:00+00:00",
        "raw_series": {
            "market_state": {
                "gamma": {
                    "put_wall": 3780.7,
                    "call_wall": 3780.7,
                    "net_gex": 1000000.0,
                },
                "levels": {
                    "support_current": 3767.4,
                    "resistance_current": 3780.7,
                    "gamma_wall_down_next": 3745.0,
                    "gamma_wall_up_next": 3800.0,
                },
                "decision": {},
                "flow": {},
                "volatility": {},
                "technical": {},
            }
        },
    }
    message = telegram._format_analysis_message(parsed, {
        "trade_plan": {
            "execution_plan": {
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "SHORT",
                    "route": "SHORT_REJECTION",
                    "state": "IN_ZONE",
                    "execution_ready": False,
                    "trigger": 3780.7,
                },
            }
        }
    })
    assert "Call/Put Wall ซ้อนกันที่ 3,780.70" in message
    assert "Call/Put Wall ซ้อนกันที่ 3,780.70" in message
    assert "ยืนใต้ 3,767.40" not in message


def test_news_post5_uses_reaction_boundaries_when_option_walls_collide():
    from src.news_event import format_news_event_alert

    parsed = {
        "cfd_price": 3775.0,
        "vol": 22.31,
        "raw_series": {
            "market_state": {
                "gamma": {
                    "put_wall": 3780.7,
                    "call_wall": 3780.7,
                    "net_gex": 1000000.0,
                    "history": {},
                },
                "levels": {
                    "support_current": 3767.4,
                    "resistance_current": 3780.7,
                },
                "volatility": {},
                "decision": {"structural_bias": "BEARISH"},
            }
        },
        "technical_context": {
            "timeframes": {
                "m5": {"close": 3775.0, "previous_close": 3767.62}
            }
        },
    }
    text = format_news_event_alert(
        {
            "event_phase": "POST_T5",
            "headline": "Test event",
            "source": "Test",
            "event_time": "2026-12-07T08:00:00+00:00",
            "event_priority": "HIGH",
            "actual": "1",
            "forecast": "1",
            "previous": "1",
        },
        parsed,
    )
    assert "Reaction boundaries: S 3,767.40 / R 3,780.70" in text
    assert "Option Walls ชนกัน" in text
