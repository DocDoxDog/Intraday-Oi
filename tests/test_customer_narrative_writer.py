from src.customer_narrative_writer import build_human_article


def _sample():
    parsed = {
        "cfd_price": 3900.0,
        "future_price": 3920.0,
        "basis_diff": 20.0,
        "vol": 24.5,
        "dte": 0.18,
        "raw_series": {
            "market_state": {
                "price": {"cfd": 3900.0},
                "technical": {
                    "h4": {"trend": "bullish"},
                    "h1": {"trend": "bullish"},
                },
                "gamma": {
                    "put_wall": 3850.0,
                    "call_wall": 3950.0,
                    "net_gex": -12000000.0,
                },
                "levels": {
                    "gamma_wall_up_next": 4000.0,
                    "gamma_wall_down_next": 3800.0,
                },
                "history": {"1h": {"price": 18.0, "gex": 1500000.0}},
                "flow": {
                    "oi_change_put": 120.0,
                    "oi_change_call": 90.0,
                },
                "volatility": {"iv": 24.5, "iv_change_1h": 1.2},
                "liquidity": {"preferred_event": "SELL_SIDE_SWEEP", "gate": "WAITING"},
                "decision": {"structural_bias": "BULLISH"},
            }
        },
        "news_context": [],
    }
    ai_result = {
        "trade_plan": {
            "execution_plan": {
                "primary_setup": {
                    "side": "LONG",
                    "trigger": 3950.0,
                    "stop": 3925.0,
                    "targets": [4000.0],
                    "execution_ready": False,
                },
                "trade_permission": "WAIT_CONFIRMATION",
            }
        }
    }
    return parsed, ai_result


def test_human_article_is_causal_and_two_sided():
    parsed, ai = _sample()
    article = build_human_article(parsed, {}, ai)

    assert "ตอนนี้ราคาทอง" in article
    assert "สิ่งที่เปลี่ยน" in article
    assert "Gamma" in article
    assert "3,950.00" in article
    assert "3,850.00" in article
    assert "4,000.00" in article
    assert "ยังไม่มีข้อสรุป" not in article
    assert "UNKNOWN" not in article
    assert "wait" not in article.lower()


def test_human_article_does_not_turn_oi_into_direction():
    parsed, ai = _sample()
    article = build_human_article(parsed, {}, ai)
    assert "OI เพิ่มทั้ง Put และ Call พร้อมกัน" in article
    assert "ไม่ใช่หลักฐานตรง ๆ ว่าตลาดเลือกขึ้นหรือลง" in article


def test_market_story_uses_journey_and_never_duplicates_colliding_walls():
    parsed, ai = _sample()
    parsed["cfd_price"] = 3900.0
    parsed["raw_series"]["market_state"]["gamma"]["put_wall"] = 3900.0
    parsed["raw_series"]["market_state"]["gamma"]["call_wall"] = 3900.0
    parsed["raw_series"]["market_state"]["levels"].update({
        "support_current": 3890.0,
        "resistance_current": 3915.0,
        "gamma_wall_up_next": 3940.0,
        "gamma_wall_down_next": 3860.0,
    })
    parsed["raw_series"]["market_psychology"] = {
        "status": "VALID",
        "price_journey": {
            "timeframes": {
                "m15": {
                    "origin_close": 3860.0,
                    "current_close": 3900.0,
                    "move_from_origin": 40.0,
                    "recent_low": 3850.0,
                    "recent_high": 3920.0,
                }
            }
        },
        "wall_events": [{
            "wall": "CALL_WALL",
            "level": 3900.0,
            "reaction": "REJECT_UP",
            "response_direction": "DOWN",
            "response_3bars": 3888.0,
        }],
        "structure_events": [{"event": "BOS", "timeframe": "M5"}],
        "positioning_events": [{
            "side": "CALL", "strike": 3900.0, "delta_oi": 120.0, "near_wall": True
        }],
        "dealer": {"mechanism": "Positive gamma is consistent with dampened moves."},
        "squeeze": {"status": "NOT_CONFIRMED", "direction": "MIXED"},
        "players": {
            "call": {"read": "Call-side activity marks a decision area."},
            "put": {"read": "Put-side activity marks a decision area."},
            "counter_game": "Require acceptance/rejection.",
        },
    }
    article = build_human_article(parsed, {}, ai)
    assert "PRICE JOURNEY" in article
    assert "WALL RESPONSE" in article
    assert "OPTIONS MAP" in article
    assert "POSITIONING" in article
    assert "PSYCHOLOGY" in article
    assert "Wall Cluster 3,900.00" in article
    assert "Put Wall 3,900.00 / Call Wall 3,900.00" not in article
    assert "3,900.00 ด้านล่าง กับ 3,900.00 ด้านบน" not in article
