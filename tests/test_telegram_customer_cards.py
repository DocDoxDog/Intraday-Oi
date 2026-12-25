def test_telegram_integrates_macro_alert_into_analysis_without_third_message(monkeypatch):
    from src import telegram

    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(telegram, "_send_photo_with_fallback", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload, timeout=20: sent.append(payload["text"]),
    )

    parsed = {
        "observed_at": "2026-12-09T06:30:00+00:00",
        "cfd_price": 3754.40,
        "future_price": 3779.50,
        "basis_diff": 25.10,
        "vol": 37.03,
        "dte": 0.43,
        "news_context": [{
            "headline": "US CPI",
            "source": "Economic Calendar",
            "actual": "3.1%",
            "forecast": "2.9%",
            "previous": "2.8%",
            "impact_tier": "HIGH",
            "freshness": "FRESH",
        }],
        "raw_series": {
            "news_event": {"customer_card_alert_actions": [{"headline": "US CPI", "impact_tier": "HIGH"}]},
            "market_state": {
                "data_health": {"status": "OK"},
                "levels": {"support_current": 3749.90, "resistance_current": 3764.90},
                "technical": {
                    "h4": {"trend": "neutral"},
                    "h1": {"trend": "bullish"},
                    "m15": {"trend": "bearish"},
                    "m5": {"trend": "neutral"},
                },
                "gamma": {},
                "volatility": {},
                "flow": {},
            }
        },
    }
    ai = {
        "_market_analyst_v3": {
            "narrative": {
                "now": "ราคาทองกำลังรอทิศทาง โดย CPI Actual 3.1% สูงกว่า Forecast 2.9% ต้องดู USD, Treasury yields และปฏิกิริยาทองคำก่อนสรุป",
            }
        },
        "trade_plan": {
            "execution_plan": {
                "state": "WAIT",
                "pending_orders": [],
                "preferred_setup": "WAIT_RANGE",
                "trade_permission": "WAIT_NO_ZONE",
            }
        }
    }

    telegram.send(
        parsed,
        ai,
        chat_ids=["123"],
        recipient_success_callback=lambda _cid: None,
    )

    assert len(sent) == 2
    assert "📊 <b>XAUUSD MARKET ANALYSIS —" in sent[0]
    assert "CFD: 3,754.40 | FUT: 3,779.50 | BASIS: +25.10" in sent[0]
    assert "Executive Thesis" not in sent[0]
    assert "Derivatives and Volatility Microstructure Analysis" not in sent[0]
    assert all(text.strip() for text in sent)
    assert "XAUUSD TRADE PLAN" in sent[1]
    assert "WAIT — NO VALIDATED TICKET" in sent[1]
    assert "ANALYST COMPANION THESIS" in sent[0]
    assert "OBSERVATION" in sent[0]
    assert "EVIDENCE AGAINST" in sent[0]
    assert not any("MACRO & NEWS ANALYSIS" in text for text in sent)


def test_telegram_sends_macro_news_only_when_customer_news_gate_has_alert(monkeypatch):
    from src import telegram

    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload, timeout=20: sent.append(payload["text"]),
    )

    parsed = {
        "observed_at": "2026-12-09T06:30:00+00:00",
        "cfd_price": 3754.40,
        "future_price": 3779.50,
        "basis_diff": 25.10,
        "vol": 37.03,
        "dte": 0.43,
        "news_context": [{
            "headline": "USD CPI",
            "impact_tier": "HIGH",
            "forecast": "2.7%",
            "previous": "2.9%",
        }],
        "raw_series": {
            "market_state": {
                "levels": {"support_current": 3749.90, "resistance_current": 3764.90},
                "technical": {
                    "h4": {"trend": "neutral"},
                    "h1": {"trend": "bullish"},
                    "m15": {"trend": "bearish"},
                    "m5": {"trend": "neutral"},
                },
                "gamma": {},
                "volatility": {},
                "flow": {},
            },
            "news_event": {
                "customer_card_alert_actions": [{
                    "headline": "USD CPI",
                    "impact_tier": "HIGH",
                    "event_phase": "PRE_EVENT",
                    "event_key": "customer_news|Forex Factory|cpi|2026-12-09T07:00:00+00:00|PRE_EVENT",
                    "forecast": "2.7%",
                    "previous": "2.9%",
                }]
            },
        },
    }

    telegram.send_customer_news_card(parsed, {}, chat_ids=["123"])

    assert len(sent) == 1
    assert "ข่าวเศรษฐกิจสหรัฐฯ ที่อาจส่งผลต่อทองคำ" in sent[0]
    assert "ตลาดคาดการณ์ 2.7%" in sent[0]


def test_telegram_news_announcement_does_not_use_customer_card_dedup_state(monkeypatch):
    from src import telegram

    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload, timeout=20: sent.append(payload["text"]),
    )

    telegram.send_news("NEWS ANNOUNCEMENT", chat_ids=["123", "456"])

    assert sent == ["NEWS ANNOUNCEMENT", "NEWS ANNOUNCEMENT"]


def test_telegram_customer_news_card_deduplicates_only_already_sent_recipients(monkeypatch):
    from src import telegram

    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        telegram,
        "_post_with_retry",
        lambda url, payload, timeout=20: sent.append(payload["chat_id"]),
    )
    parsed = {
        "raw_series": {
            "news_event": {
                "customer_card_alert_actions": [{
                    "headline": "USD CPI",
                    "impact_tier": "HIGH",
                }]
            }
        },
        "news_context": [{
            "headline": "USD CPI",
            "impact_tier": "HIGH",
            "forecast": "2.7%",
            "previous": "2.9%",
        }],
    }

    telegram.send_customer_news_card(
        parsed,
        {},
        chat_ids=["123", "456"],
    )
    telegram.send_customer_news_card(
        parsed,
        {},
        chat_ids=["123", "456"],
    )

    assert sent == ["123", "456"]



def test_telegram_customer_bundle_sends_four_images_in_fixed_order(monkeypatch):
    from src import telegram

    captions = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        telegram,
        "_send_photo_with_fallback",
        lambda token, cid, url, caption, image_bytes=None: captions.append(caption),
    )
    monkeypatch.setattr(telegram, "_post_with_retry", lambda *args, **kwargs: None)

    parsed = {
        "observed_at": "2026-12-09T06:30:00+00:00",
        "cfd_price": 3754.40,
        "future_price": 3779.50,
        "basis_diff": 25.10,
        "vol": 37.03,
        "dte": 0.43,
        "news_context": [],
        "raw_series": {"market_state": {"levels": {}, "technical": {}, "gamma": {}, "volatility": {}, "flow": {}}},
    }
    telegram.send(
        parsed,
        {},
        chat_ids=["123"],
        screenshot_bytes=b"oi",
        market_story_bytes=b"story",
        market_story_h1_bytes=b"h1",
        smc_chart_bytes=b"structure",
        gamma_table_bytes=b"gamma-one",
        gamma_table_full_bytes=b"gamma-full",
        recipient_success_callback=lambda _cid: None,
    )

    assert captions == [
        "QUIKSTRIKE OI — Source Screenshot",
        "GOLD MARKET STORY — Price Journey & Positioning",
        "GOLD MARKET STORY H1 — Context & Positioning",
        "GOLD PRICE ACTION — MARKET STRUCTURE",
    ]
