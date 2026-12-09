from datetime import datetime, timezone

from src.customer_narrative import build_customer_narrative
from src.market_state import desk_note_schedule

def test_desk_note_matches_45_minute_confirmation_window():
    schedule = desk_note_schedule("2026-12-04T10:17:00+00:00")
    assert schedule["slot"] == "17:15"
    assert schedule["valid_until_label"].endswith("18:00")

def test_customer_story_is_four_paragraph_causal_article():
    parsed = {
        "cfd_price": 3788.50,
        "future_price": 3848.64,
        "basis_diff": 60.14,
        "dte": 0.62,
        "vol": 41.0,
        "news_context": [{
            "headline": "US employment data",
            "freshness": "FRESH",
            "relevance": "HIGH",
        }],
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
                    ],
                },
                "levels": {"gamma_wall_down_next": 3739.86},
                "history": {"1h": {"gex": -8_360_000.0, "price": -12.30}},
                "flow": {"oi_change_put": 265, "oi_change_call": 323},
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bearish"},
                    "m5": {"trend": "bearish"},
                },
            }
        },
    }
    story = build_customer_narrative(parsed, {})["market_read"]
    paragraphs = [p for p in story.split("\n\n") if p.strip()]
    assert len(paragraphs) == 4
    assert "Gamma รวมเป็นลบ" in story
    assert "3,789.86" in story
    assert "3,739.86" in story
    assert "แรงเร่งของ Gamma ฝั่งลง" in story
    assert "ข่าว" in story