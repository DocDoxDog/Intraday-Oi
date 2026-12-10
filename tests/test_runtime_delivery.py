import src.main as main


def test_runtime_degraded_alert_is_admin_only(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "200,100")
    monkeypatch.delenv("OI_EMERGENCY_FALLBACK_CHAT_ID", raising=False)

    calls = []

    def fake_send_news(text, *, chat_ids, audit_callback=None):
        calls.append((text, chat_ids))

    monkeypatch.setattr(main.telegram, "send_news", fake_send_news)

    parsed = {
        "observed_at": "2026-12-10T05:49:00+00:00",
        "future_price": 4215.25,
        "cfd_price": None,
    }
    runtime_quality = {
        "status": "BLOCKED",
        "issues": ["CFD_PRICE_MISSING"],
        "warnings": ["OHLC_CONTEXT_MISSING"],
    }

    assert main._send_runtime_degraded_alert(parsed, runtime_quality) is True
    assert calls
    text, recipients = calls[0]
    assert recipients == ["100", "200"]
    assert "CFD_PRICE_MISSING" in text
    assert "หยุดส่ง Customer Analysis / Trade Plan ชั่วคราว" in text
    assert "Entry" not in text
    assert "TP" not in text


def test_runtime_degraded_alert_does_not_fallback_to_customer_registry(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.delenv("OI_EMERGENCY_ADMIN_CHAT_IDS", raising=False)
    monkeypatch.delenv("OI_EMERGENCY_FALLBACK_CHAT_ID", raising=False)
    monkeypatch.setattr(main, "get_active_chat_ids", lambda: ["999999"])

    calls = []
    monkeypatch.setattr(
        main.telegram,
        "send_news",
        lambda text, *, chat_ids, audit_callback=None: calls.append(chat_ids),
    )

    parsed = {"observed_at": "2026-12-10T05:49:00+00:00", "future_price": 4215.25}
    runtime_quality = {"status": "BLOCKED", "issues": ["CFD_PRICE_MISSING"], "warnings": []}

    assert main._send_runtime_degraded_alert(parsed, runtime_quality) is False
    assert calls == []
