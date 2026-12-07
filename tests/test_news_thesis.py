from datetime import datetime, timedelta, timezone

from src.thesis_engine import build_market_thesis


UTC = timezone.utc
OBSERVED = datetime(2026, 12, 8, 3, 30, tzinfo=UTC)


def base_state(news=None):
    return {
        "observed_at": OBSERVED.isoformat(),
        "price": {"cfd": 4200.0},
        "levels": {"support_current": 4185.0, "resistance_current": 4215.0},
        "technical": {
            "h4": {"trend": "bullish"},
            "h1": {"trend": "bullish"},
            "m15": {"trend": "bullish"},
            "m5": {"trend": "bullish"},
        },
        "gamma": {"net_gex": -10_000_000.0},
        "volatility": {"iv_change_1h": 0.4},
        "liquidity": {"gate": "SWEEP_PENDING"},
        "psychology": {"squeeze": {"status": "DEVELOPING"}},
        "news": news or [],
        "decision": {
            "structural_bias": "BULLISH",
            "tactical_direction": "BULLISH_ALIGNED",
            "confirmation_state": "NOT_CONFIRMED",
            "options_context": {"oi": {"activity": "MIXED_ACTIVITY"}},
            "conflicts": [],
            "what_would_confirm": {
                "BULLISH": ["ยืนเหนือ 4,215.00 และรีเทสต์รับได้"],
                "BEARISH": ["หลุด 4,185.00 และรีเทสต์ไม่ผ่าน"],
            },
        },
    }


def test_thesis_marks_high_impact_upcoming_news_as_execution_risk():
    event = OBSERVED + timedelta(minutes=15)
    state = base_state(
        [{
            "external_id": "ff-cpi-1",
            "headline": "USD — CPI",
            "source": "Forex Factory",
            "event_time": event.isoformat(),
            "published_at": OBSERVED.isoformat(),
            "impact_tier": "CRITICAL",
            "news_score": 94,
            "gold_bias": "POTENTIALLY_NEGATIVE",
            "event_type": "SCHEDULED_CALENDAR",
            "relevance": "HIGH",
        }]
    )

    out = build_market_thesis(state)

    assert out["news"]["status"] == "UPCOMING"
    assert out["news"]["risk_level"] == "CRITICAL"
    assert out["news"]["headline"] == "USD — CPI"
    assert any("ข่าว" in line and "ใกล้เวลา" in line for line in out["evidence"])
    assert any("High-impact" in line for line in out["contradictions"])


def test_thesis_marks_released_news_and_keeps_directional_bias_separate():
    event = OBSERVED - timedelta(minutes=5)
    state = base_state(
        [{
            "external_id": "ff-nfp-1",
            "headline": "USD — Nonfarm Payrolls",
            "source": "Forex Factory",
            "event_time": event.isoformat(),
            "published_at": event.isoformat(),
            "actual": "180K",
            "forecast": "90K",
            "previous": "144K",
            "impact_tier": "CRITICAL",
            "news_score": 97,
            "gold_bias": "POTENTIALLY_NEGATIVE",
            "event_type": "SCHEDULED_CALENDAR",
            "relevance": "HIGH",
        }]
    )

    out = build_market_thesis(state)

    assert out["market_view"] == "BULLISH"
    assert out["news"]["status"] == "RELEASED"
    assert out["news"]["phase"] == "RELEASED"
    assert any("price response" in line for line in out["contradictions"])
    assert "News is a risk/context layer" in out["rules"][-1]


def test_thesis_without_news_has_no_news_risk_overlay():
    out = build_market_thesis(base_state())

    assert out["news"]["status"] == "NONE"
    assert out["news"]["risk_level"] == "LOW"
    assert all("ข่าว" not in line for line in out["evidence"])
