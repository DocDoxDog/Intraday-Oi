from src.customer_narrative_writer import build_human_article


def _sample():
    return {
        "cfd_price": 3794.18,
        "future_price": 3811.60,
        "basis_diff": 17.42,
        "vol": 22.30,
        "dte": 0.40,
        "raw_series": {
            "market_state": {
                "price": {"cfd": 3794.18, "futures": 3811.60, "basis": 17.42, "dte": 0.40},
                "gamma": {
                    "net_gex": 42000000,
                    "call_wall": 3807.58,
                    "put_wall": 3777.58,
                    "gamma_flip": 3785.0,
                },
                "volatility": {"iv": 22.30, "iv_change_1h": -0.4, "skew": 1.2},
                "flow": {"delta_oi_put": 556, "delta_oi_call": 587},
                "levels": {"support_current": 3777.58, "resistance_current": 3807.58,
                           "gamma_wall_up_next": 3832.58, "gamma_wall_down_next": 3732.58},
                "technical": {
                    "h4": {"trend": "mixed"},
                    "h1": {"trend": "bullish"},
                    "m15": {"trend": "bullish", "bos": "bullish_bos", "sweep": "sell_side_sweep"},
                    "m5": {"trend": "bullish", "bos": "bullish_bos", "sweep": "none"},
                },
                "liquidity": {"preferred_event": "SELL_SIDE_SWEEP", "gate": "WAITING"},
                "dex": {"net_dex": 12000000},
            },
            "market_psychology": {
                "status": "VALID",
                "price_journey": {
                    "timeframes": {
                        "m15": {
                            "origin_close": 3769.29,
                            "move_from_origin": 24.89,
                            "recent_high": 3798.95,
                            "recent_low": 3753.19,
                        }
                    }
                },
                "wall_events": [
                    {"wall": "PUT_WALL", "level": 3777.58, "reaction": "REJECT_DOWN",
                     "response_direction": "UP", "response_3bars": 3790.0}
                ],
                "positioning_events": [
                    {"side": "CALL", "strike": 3797.58, "delta_oi": 66, "near_wall": True},
                    {"side": "PUT", "strike": 3782.58, "delta_oi": 113, "near_wall": True},
                ],
                "positioning_intent": {
                    "market_game": {
                        "hypothesis": "TWO_SIDED_VOLATILITY_DEMAND",
                        "read": "Call และ Put เพิ่มพร้อมกัน ขณะที่ IV/ช่วงราคาเร่งขึ้น",
                        "dealer_mechanism": "Dealer hedge มีแนวโน้มต้านการเร่งของราคา",
                        "our_action": "รอให้ราคาเลือกทางผ่าน Wall แล้วดู IV ว่าขยายต่อหรือยุบ",
                    },
                    "strongest": {
                        "side": "CALL", "strike": 3797.58,
                        "hypothesis": "CALL_POSITIONING_VALIDATED",
                        "dealer_mechanism": "Dealer hedge มีแนวโน้มต้านการเร่งของราคา",
                    },
                },
                "dealer": {"regime": "POSITIVE_GAMMA"},
                "players": {"trapped_side": "UNKNOWN"},
                "squeeze": {"status": "NOT_CONFIRMED", "score": 1, "direction": "UP"},
            },
        },
    }


def test_article_reads_like_a_connected_market_note():
    article = build_human_article(_sample(), {}, {})

    assert "ราคาทองเดินจาก" in article
    assert "M15" in article
    assert "Gamma" in article
    assert "IV" in article
    assert "OI" in article
    assert "squeeze" in article.lower()
    assert "3,807.58" in article
    assert "3,777.58" in article
    assert "3,832.58" in article
    assert "บอกไม่ได้ว่าใครเป็นฝ่ายซื้อหรือขาย" in article
    assert "เราไม่เห็นสถานะจริงของผู้เล่นแต่ละราย" in article
    assert "PRICE JOURNEY" not in article
    assert "POSITIONING —" not in article
    assert "DEALER MECHANISM" not in article


def test_article_explains_effect_of_per_strike_oi_change():
    parsed = _sample()
    parsed["raw_series"]["market_psychology"]["positioning_intent"]["hypotheses"] = [
        {
            "side": "CALL",
            "strike": 3797.58,
            "delta_oi": 120,
            "hypothesis": "CALL_POSITIONING_VALIDATED",
            "confidence_score": 5,
        },
        {
            "side": "PUT",
            "strike": 3782.58,
            "delta_oi": 90,
            "hypothesis": "PUT_SUPPORT_OR_HEDGE",
            "confidence_score": 4,
        },
    ]
    article = build_human_article(parsed, {}, {})
    assert "CALL เพิ่ม 120 ที่ 3,797.58" in article
    assert "อยู่เหนือราคา" in article
    assert "PUT เพิ่ม 90 ที่ 3,782.58" in article
    assert "อยู่ใต้ราคา" in article
    assert "ไม่ใช้ OI อย่างเดียวตัดสินทิศทาง" in article


def test_article_does_not_claim_hidden_participant_identity():
    article = build_human_article(_sample(), {}, {})
    assert "สถานะจริงของผู้เล่นแต่ละราย" in article
    assert "ไม่สรุปเจตนาจาก OI เพียงตัวเดียว" in article
    assert "ความหมายของการเพิ่ม/ลด OI" in article
    assert "TWO SIDED VOLATILITY DEMAND" not in article
    assert "Gamma" in article


def test_article_leads_with_human_thesis_when_available():
    parsed = _sample()
    parsed["raw_series"]["market_state"]["thesis"] = {
        "primary_thesis": "ภาพหลักยังเป็นขาลง แต่กำลังรีบาวด์สวนโครงสร้าง",
        "regime": "RANGE",
        "execution_state": "WAIT_TRIGGER",
        "preferred_action": "รอ rejection ที่แนวต้านก่อนพิจารณา SHORT",
        "contradictions": ["ระยะสั้นสวนโครงสร้างหลัก"],
        "invalidation": {"condition": "ยืนเหนือแนวต้านแล้ว acceptance ต่อเนื่อง"},
    }
    parsed["raw_series"]["market_psychology"]["wall_events"] = []

    article = build_human_article(parsed, {}, {})

    assert article.startswith("ตอนนี้สิ่งที่ผมให้น้ำหนักที่สุดคือ ภาพหลักยังเป็นขาลง")
    assert "ภาพหลักยังเป็นขาลง" in article
    assert "รอ rejection" in article
    assert "WAIT_TRIGGER" not in article
    assert "RANGE" not in article
    assert "สิ่งที่จะทำให้ผมเปลี่ยนมุมมองคือ" in article

def test_oi_effect_story_respects_strike_location():
    from src.customer_narrative_writer import _oi_effect_story

    parsed = {
        "cfd_price": 3752.09,
        "raw_series": {
            "market_psychology": {
                "positioning_intent": {
                    "hypotheses": [
                        {
                            "side": "PUT",
                            "strike": 3753.09,
                            "delta_oi": 15,
                            "hypothesis": "PUT_SUPPORT_OR_HEDGE",
                            "confidence_score": 5,
                        },
                        {
                            "side": "CALL",
                            "strike": 3748.09,
                            "delta_oi": 2,
                            "hypothesis": "CALL_POSITIONING_VALIDATED",
                            "confidence_score": 4,
                        },
                    ]
                }
            }
        },
    }
    text = _oi_effect_story(parsed, 3752.09)
    assert "PUT เพิ่ม 15 ที่ 3,753.09 (เหนือราคา)" in text
    assert "ไม่ควรเรียกว่าแนวรับ" in text
    assert "CALL เพิ่ม 2 ที่ 3,748.09 (ใต้ราคา)" in text


def test_article_prioritizes_wall_location_and_expected_range():
    parsed = _sample()
    parsed["cfd_price"] = 3780.04
    parsed["future_price"] = 3804.80
    parsed["basis_diff"] = 24.76
    parsed["raw_series"]["market_state"]["gamma"]["call_wall"] = 3775.24
    parsed["raw_series"]["market_state"]["gamma"]["put_wall"] = 3875.24
    parsed["raw_series"]["market_state"]["quant_metrics"] = {
        "volatility": {
            "expected_range": {
                "one_sigma": 60.00,
                "two_sigma": 120.00,
            }
        }
    }
    article = build_human_article(parsed, {}, {})
    assert "CALL WALL 3,775.24 — ใต้ราคา" in article
    assert "PUT WALL 3,875.24 — เหนือราคา" in article
    assert "1SD WIDTH ±60.00" in article
    assert "ไม่ใช่แนวรับ/แนวต้านโดยอัตโนมัติ" in article


def test_wait_range_shows_conditional_pending_routes_not_a_directional_thesis():
    parsed = _sample()
    parsed["cfd_price"] = 3780.04
    parsed["raw_series"]["market_state"]["levels"] = {
        "support_current": 3770.24,
        "resistance_current": 3790.24,
    }
    ai_result = {
        "trade_plan": {
            "execution_plan": {
                "preferred_setup": "WAIT_RANGE",
                "pending_orders": [
                    {"route": "BUY_SUPPORT", "order_type": "BUY_LIMIT", "entry": 3770.24,
                     "stop": 3760.24, "targets": [3790.24, 3810.24], "worthwhile": True},
                    {"route": "SELL_REJECTION", "order_type": "SELL_LIMIT", "entry": 3790.24,
                     "stop": 3800.24, "targets": [3770.24, 3750.24], "worthwhile": True},
                    {"route": "BUY_BREAKOUT", "order_type": "BUY_STOP", "entry": 3790.24,
                     "stop": 3770.24, "targets": [3810.24, 3830.24], "worthwhile": True},
                    {"route": "SELL_BREAKDOWN", "order_type": "SELL_STOP", "entry": 3770.24,
                     "stop": 3790.24, "targets": [3750.24, 3730.24], "worthwhile": True},
                ],
            }
        }
    }
    article = build_human_article(parsed, {}, ai_result)
    assert "TRADE PLAN — WAIT RANGE" in article
    for order_type in ("BUY_LIMIT", "SELL_LIMIT", "BUY_STOP", "SELL_STOP"):
        assert order_type in article
    assert "ตอนนี้ยังไม่เลือก BUY/SELL เป็นทิศทางหลัก" in article
    assert "SELL — ต้านไม่ผ่าน" not in article
    assert "เงื่อนไข:" in article


def test_oi_summary_has_no_placeholder_change_locations():
    article = build_human_article(_sample(), {}, {})
    assert "กำลังเปลี่ยนแถว —" not in article
    assert "ฝั่ง Put กำลังเปลี่ยนแถว —" not in article
    assert "ฝั่ง Call กำลังเปลี่ยนแถว —" not in article


def test_article_shows_both_negative_and_positive_iv_sd_levels_and_oi_sd():
    parsed = _sample()
    parsed["cfd_price"] = 3780.04
    parsed["future_price"] = 3804.80
    parsed["basis_diff"] = 24.76
    parsed["raw_series"]["market_state"]["quant_metrics"] = {
        "volatility": {
            "expected_range": {
                "one_sigma": 60.00,
                "two_sigma": 120.00,
                "three_sigma": 180.00,
            }
        }
    }
    parsed["raw_series"]["market_story_chart"] = {
        "oi_sd_lock": {
            "mean": 3780.00,
            "levels": {
                "-3SD": 3720.00,
                "-2SD": 3740.00,
                "-1SD": 3760.00,
                "+1SD": 3800.00,
                "+2SD": 3820.00,
                "+3SD": 3840.00,
            },
        }
    }
    article = build_human_article(parsed, {}, {})
    assert "1SD WIDTH ±60.00" in article
    assert "IV SD: -1 3,720.04 / +1 3,840.04" in article
    assert "-2 3,660.04 / +2 3,900.04" in article
    assert "-3 3,600.04 / +3 3,960.04" in article
    assert "OI SD: -3 3,720.00 | -2 3,740.00 | -1 3,760.00 | Mean 3,780.00 | +1 3,800.00 | +2 3,820.00 | +3 3,840.00" in article
    assert "แยกจาก IV expected move" in article



def test_article_surfaces_verified_expiry_roll_hypothesis():
    parsed = _sample()
    parsed["raw_series"]["expiry_intelligence"] = {
        "comparison": {
            "front_to_next": {
                "roll_candidate": True,
                "front_code": "G1",
                "next_code": "G2",
                "estimated_roll_oi": 120,
            }
        }
    }

    article = build_human_article(parsed, {}, {})

    assert "Expiry G1 → G2" in article
    assert "possible roll" in article
    assert "ไม่ใช้เป็น direction เดี่ยว" in article
