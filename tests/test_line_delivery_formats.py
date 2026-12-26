from types import SimpleNamespace

from src import line


def _decision():
    return SimpleNamespace(
        as_of_ict="09:45",
        data_truth="PARTIAL",
        source_freshness={"price": "FRESH", "options": "STALE", "news": "PARTIAL"},
        market_state="แกว่งในกรอบ",
        action="WAIT",
        confidence="LOW",
        telemetry={"cfd": 4312.5, "fut": 4310.0, "basis": 2.5, "atm_iv": 21.4},
        options={
            "net_gex": -85_000_000,
            "gamma_regime": "เร่งการแกว่ง",
            "gamma_flip": 4320.0,
        },
        key_levels=(
            {"role": "RESISTANCE", "price": 4340.0, "label": "ขอบบนของกรอบ"},
            {"role": "SPOT", "price": 4312.5, "label": "ราคาปัจจุบัน"},
            {"role": "SUPPORT", "price": 4290.0, "label": "ขอบล่างของกรอบ"},
            {"role": "OI_ZONE", "price": 4280.0, "label": "Put Wall"},
        ),
        catalyst={
            "summary": "พบข่าวที่ผ่านเกณฑ์ freshness",
            "items": [
                {
                    "headline": "US CPI",
                    "impact": "CRITICAL",
                    "event_time": "2026-12-25T13:30:00+00:00",
                }
            ],
        },
        no_trade_reason="ข้อมูล options ยังไม่สมบูรณ์",
        primary_scenario={"conditions": ("รอ M15 ปิดยืนยัน", "ไม่หลุดแนวรับ")},
        expires_at_ict="10:30",
    )


def test_compact_digest_uses_one_canonical_decision_and_includes_risk_context():
    message = line.format_compact_digest({}, {}, decision=_decision())

    assert "XAUUSD | 09:45 ICT" in message
    assert "ข้อมูล: PARTIAL" in message
    assert "มุมมองระบบ: WAIT" in message
    assert "CFD 4,312.50" in message
    assert "Futures 4,310.00" in message
    assert "รับ ขอบล่างของกรอบ 4,290.00" in message
    assert "ต้าน ขอบบนของกรอบ 4,340.00" in message
    assert "Net GEX -85.0M USD" in message
    assert "Gamma Flip" not in message
    assert "Flip 4,320.00" in message
    assert "CRITICAL" in message and "US CPI" in message
    assert "options=STALE" in message
    assert "ข้อมูล options ยังไม่สมบูรณ์" in message
    assert "<b>" not in message and "</b>" not in message


def test_utf16_clip_preserves_limit_and_marks_truncation():
    message = line._clip_utf16("💹" * 3000, limit=4700)
    assert line._utf16_len(message) <= 4700
    assert "ย่อข้อความ" in message


def test_daily_plan_digest_is_compact_and_uses_decision_truth_and_action():
    plan = {
        "as_of": "2026-12-25T02:45:00+00:00",
        "market": {
            "cfd": 4312.5,
            "futures": 4310.0,
            "basis": 2.5,
            "iv": 21.4,
            "structural_bias": "BEARISH",
            "put_wall": 4290.0,
            "call_wall": 4340.0,
            "net_gex": -85_000_000,
        },
        "today": {
            "events": [
                {
                    "event_time_ict": "25/12 20:30 ICT",
                    "impact": "CRITICAL",
                    "headline": "US CPI",
                }
            ]
        },
        "trade": {"permission": "NO_TRADE", "execution_ready": False},
        "analyst": {
            "bull_case": "ยืนเหนือแนวต้านและมีแรงซื้อยืนยัน",
            "bear_case": "หลุดแนวรับพร้อมแรงขาย",
            "sideway_case": "ยังแกว่งในกรอบเดิม",
        },
    }
    message = line.format_daily_plan_digest(plan, decision=_decision())
    assert "GOLD DAILY PLAN" in message
    assert "ข้อมูล: PARTIAL" in message
    assert "ระบบ: WAIT" in message
    assert "Permission: NO_TRADE" in message
    assert "US CPI" in message
    assert "Bull:" in message and "Bear:" in message and "Sideway:" in message
    assert line._utf16_len(message) <= 4700


def test_send_routine_uses_one_text_and_only_one_preferred_image(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    monkeypatch.setattr(line, "build_decision_object", lambda parsed, ai: _decision())
    monkeypatch.setattr(line.time, "sleep", lambda _seconds: None)
    posted = []
    audits = []
    monkeypatch.setattr(
        line,
        "_post_push",
        lambda token, recipient, messages: posted.append((recipient, list(messages))),
    )
    line.send(
        {},
        {},
        screenshot_url="https://cdn.example.test/source.png",
        gamma_table_url="https://cdn.example.test/gamma.png",
        gamma_table_full_url="https://cdn.example.test/gamma-full.png",
        recipient_ids=["line-user-1"],
        audit_callback=lambda *args: audits.append(args),
    )
    assert len(posted) == 1
    recipient, messages = posted[0]
    assert recipient == "line-user-1"
    assert len(messages) == 2
    assert messages[0]["type"] == "text"
    assert messages[1]["type"] == "image"
    assert messages[1]["originalContentUrl"] == "https://cdn.example.test/source.png"
    assert audits == [("SENT", "line-user-1", 2, None)]


def test_send_routine_falls_back_to_one_gamma_image_and_sends_text_without_image(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    monkeypatch.setattr(line, "build_decision_object", lambda parsed, ai: _decision())
    monkeypatch.setattr(line.time, "sleep", lambda _seconds: None)
    posted = []
    monkeypatch.setattr(
        line,
        "_post_push",
        lambda token, recipient, messages: posted.append(list(messages)),
    )
    line.send(
        {},
        {},
        screenshot_url="http://not-https.example.test/source.png",
        gamma_table_url="https://cdn.example.test/gamma.png",
        gamma_table_full_url="https://cdn.example.test/gamma-full.png",
        recipient_ids=["line-user-1"],
    )
    assert len(posted[0]) == 2
    assert posted[0][1]["originalContentUrl"] == "https://cdn.example.test/gamma.png"

    posted.clear()
    line.send({}, {}, recipient_ids=["line-user-1"])
    assert len(posted[0]) == 1
    assert posted[0][0]["type"] == "text"


def test_send_daily_plan_delivers_only_one_text_and_audits_one_message(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    monkeypatch.setattr(line, "build_decision_object", lambda parsed, ai: _decision())
    monkeypatch.setattr(line.time, "sleep", lambda _seconds: None)
    posted = []
    audits = []
    monkeypatch.setattr(
        line,
        "_post_push",
        lambda token, recipient, messages: posted.append(list(messages)),
    )
    plan = {
        "as_of": "2026-12-25T02:45:00+00:00",
        "market": {"structural_bias": "BEARISH", "cfd": 4312.5},
        "today": {"events": []},
        "trade": {"permission": "NO_TRADE"},
        "analyst": {},
    }
    line.send_daily_plan(
        plan,
        parsed={},
        ai_result={},
        recipient_ids=["line-user-1"],
        audit_callback=lambda *args: audits.append(args),
    )
    assert len(posted) == 1
    assert len(posted[0]) == 1
    assert posted[0][0]["type"] == "text"
    assert "GOLD DAILY PLAN" in posted[0][0]["text"]
    assert audits == [("SENT", "line-user-1", 1, None)]


def test_line_plan_lifecycle_helper_uses_platform_scoped_outbox_identity(monkeypatch):
    from src import main

    recorded = {}
    monkeypatch.setattr(main, "render_telegram_lifecycle_update", lambda state: "TP1 secured")
    monkeypatch.setattr(
        main,
        "_send_line_event_with_outbox",
        lambda message, **kwargs: recorded.update({"message": message, **kwargs}) or {"line-user-1"},
    )
    state = {
        "plan_id": "plan-42",
        "lifecycle_event": {"event_key": "tp1-secured-20261225"},
    }
    sent = main._send_line_plan_lifecycle_with_outbox(
        state,
        recipient_ids=["line-user-1"],
        audit_sink=[],
    )
    assert sent == {"line-user-1"}
    assert recorded["message"] == "TP1 secured"
    assert recorded["recipient_ids"] == ["line-user-1"]
    assert recorded["event_id"] == "plan-lifecycle:plan-42:tp1-secured-20261225"
    assert recorded["phase"] == "PLAN_LIFECYCLE"
    assert recorded["source"] == "line_plan_lifecycle"


def test_line_plan_lifecycle_helper_does_not_claim_without_authorized_recipients(monkeypatch):
    from src import main

    monkeypatch.setattr(
        main,
        "_send_line_event_with_outbox",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not send")),
    )
    assert main._send_line_plan_lifecycle_with_outbox(
        {"plan_id": "plan-42", "lifecycle_event": {"event_key": "tp1"}},
        recipient_ids=[],
        audit_sink=[],
    ) == set()
