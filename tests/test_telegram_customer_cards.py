def test_telegram_skips_empty_macro_news_card(monkeypatch):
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
        "news_context": [],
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
            }
        },
    }
    ai = {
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
    assert "<b>OI BOT:</b>" in sent[0]
    assert "🏛️ <b>XAUUSD ANALYSIS —" in sent[0]
    assert "<b>Executive Thesis</b>" in sent[0]
    assert "<b>2. Derivatives and Volatility Microstructure Analysis</b>" in sent[0]
    assert "🎯 <b>XAUUSD TRADE PLAN —" in sent[1]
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
