from intelligence.news.usd_filter import is_usd_news, usd_relevance
from intelligence.news.ranking import rank_news
from src.news_event import format_news_event_alert
from scripts.simulate_300_users import _base_parsed, _action

def test_usd_gate_accepts_usd_calendar_and_us_macro():
    assert is_usd_news({"source": "Forex Factory", "calendar": {"country": "USD"}})
    assert is_usd_news({"source": "BLS_CPI", "headline": "Consumer Price Index"})
    assert is_usd_news({"source": "GDELT", "headline": "Federal Reserve officials discuss inflation"})

def test_usd_gate_rejects_non_usd_calendar():
    accepted, reason = usd_relevance({
        "source": "Forex Factory",
        "currency": "EUR",
        "headline": "EUR — ECB Rate Decision",
    })
    assert accepted is False
    assert reason == "currency:not_USD"

def test_ranker_defense_in_depth_drops_non_usd_items():
    rows = [
        {
            "source": "Forex Factory",
            "currency": "EUR",
            "headline": "EUR — ECB Rate Decision",
            "url": "https://example.invalid/eur",
            "published_at": "2026-12-08T03:40:00+00:00",
            "severity": "CRITICAL",
        },
        {
            "source": "Forex Factory",
            "currency": "USD",
            "headline": "USD — CPI",
            "url": "https://example.invalid/usd",
            "published_at": "2026-12-08T03:40:00+00:00",
            "severity": "CRITICAL",
            "event_time": "2026-12-08T03:45:00+00:00",
            "actual": "3.0",
            "forecast": "2.7",
            "previous": "2.9",
        },
    ]
    ranked = rank_news(rows)
    assert ranked
    assert all(str(row.get("headline", "")).startswith("USD") for row in ranked)

def test_news_customer_copy_is_human_and_connects_macro_to_market():
    parsed = _base_parsed(4268, m5_close=4268, m5_prev=4297)
    action = _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI")
    action["macro_causality"] = {
        "surprise": {"actual": 3.0, "forecast": 2.7, "previous": 2.9, "direction": "HAWKISH", "strength": "STRONG"},
        "policy": {"bias": "HAWKISH_PRESSURE"},
        "gold": {"fundamental_bias": "BEARISH"},
        "transmission": "higher inflation can increase pressure for tighter policy",
        "market_reaction": {},
    }
    text = format_news_event_alert(action, parsed)
    assert "ตีความข่าว:" in text
    assert "Policy path:" in text
    assert "News verdict:" in text
    assert "OI flow:" in text
    assert "Negative Gamma" in text
    assert "HAWKISH_PRESSURE" not in text
    assert "POTENTIALLY_NEGATIVE" not in text
    assert "POTENTIALLY_SUPPORTIVE" not in text

def test_cpi_hot_and_price_breaking_support_is_reported_as_confirmed():
    parsed = _base_parsed(4268, m5_close=4268, m5_prev=4297)
    action = _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI")
    action["macro_causality"] = {
        "surprise": {"actual": 3.0, "forecast": 2.7, "previous": 2.9, "direction": "HAWKISH", "strength": "STRONG"},
        "policy": {"bias": "HAWKISH_PRESSURE"},
        "gold": {"fundamental_bias": "BEARISH"},
        "transmission": "higher inflation can increase pressure for tighter policy",
        "market_reaction": {},
    }
    text = format_news_event_alert(action, parsed)
    assert "News verdict: CONFIRMED" in text
    assert "หลุดแนวรับ" in text
