from src import line


def test_line_analysis_is_analysis_first_and_plain_language():
    parsed = {
        "future_price": 4136.70,
        "cfd_price": 4134.78,
        "basis_diff": 1.92,
        "dte": 0.55,
        "vol": 29.17,
        "raw_series": {
            "market_state": {
                "flow": {
                    "oi_put": 1209,
                    "oi_call": 491,
                    "oi_change_put": 188,
                    "oi_change_call": 189,
                    "source_churn_total": 23.83,
                },
                "volatility": {"iv": 29.17, "iv_change_1h": 0.8},
                "gamma": {
                    "net_gex": -87310948.74,
                    "put_wall": 4123.08,
                    "call_wall": 4223.08,
                },
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "mixed"},
                },
            }
        },
    }
    ai = {
        "analysis_status": "DEGRADED",
        "bias": "WAIT",
        "market_regime": "EVENT",
        "market_overview": "ราคายังแกว่งใกล้ระดับสำคัญ",
        "why": "OI activity สองฝั่งเพิ่มขึ้น แต่ aggressor direction ยังไม่ชัด",
        "financial_engineering": "Negative Gamma เพิ่มโอกาสให้การเคลื่อนไหวแรงขึ้น",
        "market_microstructure": "H4 bearish แต่กรอบสั้นยังไม่ยืนยัน",
        "macro": "มีข่าวสำคัญที่ตลาดกำลังรอ",
    }
    message = line.format_message(parsed, ai)
    assert "🏛️ <b>XAUUSD ANALYSIS" in message
    assert "DTE: 0.55 วัน" in message
    assert "ราคา" in message
    assert "<b>มุมมองตลาด:</b>" in message
    assert "Current OI" not in message
    assert "━━━━━━━━━━━━━━━━━━━━" not in message
    assert "1️⃣" not in message
    assert "OI Change" not in message
    assert "<b>OI และ Options:</b>" in message
    assert "<b>ความคาดหวังหลัก:</b>" in message


def test_line_text_messages_split_without_losing_characters():
    text = "ก" * 5000 + "tail\n" + "ข" * 7200
    messages = line._text_messages(text)
    joined = "".join(message["text"] for message in messages)
    assert joined == text
    assert all(0 < len(message["text"]) <= 5000 for message in messages)


def test_line_text_message_rejects_oversize_payload():
    import pytest

    with pytest.raises(ValueError, match="LINE_TEXT_MESSAGE_TOO_LONG"):
        line._text_message("x" * 5001)


def test_line_news_batches_long_report_and_audits_all_submitted_messages(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    posted = []
    events = []

    def fake_push(token, recipient, messages):
        posted.append((recipient, list(messages)))

    monkeypatch.setattr(line, "_post_push", fake_push)
    source = "N" * 26001
    line.send_news(
        source,
        recipient_ids=["user-1"],
        audit_callback=lambda *event: events.append(event),
    )

    delivered_text = "".join(
        message["text"]
        for _, batch in posted
        for message in batch
    )
    assert delivered_text == source
    assert all(len(batch) <= line.MAX_MESSAGES_PER_REQUEST for _, batch in posted)
    assert len(posted) == 2
    assert events == [("SENT", "user-1", 6, None)]
