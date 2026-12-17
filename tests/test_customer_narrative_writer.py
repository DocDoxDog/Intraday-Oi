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

    assert "โครงสร้างราคาและโมเมนตัม" in article
    assert "M15" in article
    assert "Gamma" in article
    assert "IV" in article
    assert "OI" in article
    assert "Squeeze" in article
    assert "3,807.58" in article
    assert "3,777.58" in article
    assert "3,832.58" in article
    assert "ΔOI บอกการเปลี่ยนยอดคงค้าง" in article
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
    assert "อยู่เหนือราคาและกำลังเป็นจุดที่ต้องพิสูจน์" in article
    assert "PUT เพิ่ม 90 ที่ 3,782.58" in article
    assert "อยู่ใต้ราคาและมีลักษณะเป็นฐานมากกว่า" in article
    assert "ΔOI บอกการเปลี่ยนยอดคงค้าง" in article


def test_article_uses_one_oi_limit_and_adds_institutional_mechanism_context():
    article = build_human_article(_sample(), {}, {})
    assert "ΔOI บอกการเปลี่ยนยอดคงค้าง" in article
    assert "inventory ของ dealer จริง" not in article
    assert "ในมุม dealer" not in article
    assert "กลไกตลาดและผู้เล่นสถาบัน" in article
    assert "Call และ Put เพิ่มพร้อมกัน" in article
    assert "Dealer hedge" in article
    assert "leverage, VaR และ margin" in article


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

    assert "โครงสร้างราคาและโมเมนตัม" in article
    assert "ภาพหลักยังเป็นขาลง" in article
    assert "ภาพหลักยังเป็นขาลง" in article
    assert "รอ rejection" in article
    assert "WAIT_TRIGGER" not in article
    assert "RANGE" not in article
    assert "ความคาดหวังหลักยังมีเงื่อนไข" in article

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
    assert "มีลักษณะเป็นการย้าย OI ที่อาจเกิดขึ้น" in article
    assert "ใช้เป็นบริบทของการเปลี่ยนสัญญา ไม่ใช่สัญญาณทิศทาง" in article


def test_pending_order_condition_is_rendered_without_name_error():
    from src.customer_narrative_writer import _pending_condition

    assert "กวาดสภาพคล่องฝั่งซื้อ" in _pending_condition({
        "order_type": "SELL_STOP",
        "event_required": "BUY_SIDE_SWEEP",
    })
    assert "เบรกขึ้นแล้ว retest ยืนได้" in _pending_condition({
        "route": "BUY_BREAKOUT",
    })

def test_article_appends_compact_news_context_at_the_bottom():
    parsed = _sample()
    parsed["news_context"] = [
        {
            "headline": "CPI rises more than expected",
            "impact_tier": "HIGH",
            "novelty": "NEW",
            "gold_bias": "POTENTIALLY_NEGATIVE",
            "why_it_matters": "มี Actual เทียบ Forecast และอาจหนุน Dollar/Real Yield",
            "story_cluster_id": "cpi-1",
            "freshness": "FRESH",
        },
        {
            "headline": "Older story",
            "impact_tier": "MEDIUM",
            "novelty": "REPEAT",
            "gold_bias": "UNKNOWN",
            "why_it_matters": "context only",
            "story_cluster_id": "old-1",
            "freshness": "AGING",
        },
    ]
    article = build_human_article(parsed, {}, {})
    assert "📰 MACRO & NEWS ANALYSIS — ปัจจัยฝั่งสหรัฐฯ (USD)" in article
    assert "• CPI rises more than expected" in article
    assert "ผลกระทบ: อาจกดดันทอง" in article
    assert "แนวทาง:" not in article  # no lifecycle phase supplied in this fixture
    assert "Older story" in article


def test_article_news_is_omitted_when_news_context_is_unavailable():
    article = build_human_article(_sample(), {}, {})
    assert "📰 MACRO & NEWS ANALYSIS" not in article


def test_article_does_not_duplicate_trade_plan_details():
    parsed = _sample()
    ai = {
        "trade_plan": {
            "execution_plan": {
                "pending_orders": [
                    {
                        "order_type": "BUY_STOP",
                        "entry": 3808,
                        "stop": 3798,
                        "targets": [3818],
                    }
                ]
            }
        }
    }
    article = build_human_article(parsed, {}, ai)
    assert "BUY_STOP" not in article
    assert "SL 3,798.00" not in article
    assert "TP1 3,818.00" not in article


def test_positive_net_gex_does_not_imply_local_damping_below_gamma_flip():
    parsed = _sample()
    parsed["cfd_price"] = 3780.0
    article = build_human_article(parsed, {}, {})
    assert "Net GEX +42.00M" in article
    assert "ราคาอยู่ใต้ Gamma Flip 3,785.00" in article
    assert "แม้ Net GEX รวมจะเป็นบวก" in article
