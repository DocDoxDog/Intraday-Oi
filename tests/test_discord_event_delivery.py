from datetime import datetime, timezone

import src.discord as discord


def _parsed():
    return {
        "observed_at": "2026-12-08T01:00:00+00:00",
        "cfd_price": 3780.29,
        "future_price": 3806.80,
        "basis": 26.51,
        "vol": 37.03,
        "dte": 0.43,
        "raw_series": {
            "market_state": {
                "decision": {"structural_bias": "BULLISH"},
                "gamma": {"net_gex": 64_120_000},
                "levels": {"support_current": 3778.49, "resistance_current": 3783.49},
                "liquidity": {"gate": "WAITING"},
            }
        },
    }


def test_session_events_use_market_local_time():
    # 09:00 JST = 00:00 UTC, so Asia is due.
    now = datetime(2026, 12, 8, 0, 10, tzinfo=timezone.utc)
    events = discord.build_event_plan(_parsed(), {}, now=now, state={"sent": {}, "last_signature": None})
    assert any(item["key"] == "session:ASIA:2026-12-08" for item in events)


def test_london_and_new_york_open_are_dst_aware():
    # Winter London 08:00 = 08:00 UTC; New York 09:30 = 14:30 UTC.
    london = datetime(2026, 12, 8, 8, 10, tzinfo=timezone.utc)
    new_york = datetime(2026, 12, 8, 14, 40, tzinfo=timezone.utc)
    assert any(x["context"] == "LONDON" for x in discord.build_event_plan(_parsed(), {}, now=london, state={"sent": {}, "last_signature": None}))
    assert any(x["context"] == "NEW_YORK" for x in discord.build_event_plan(_parsed(), {}, now=new_york, state={"sent": {}, "last_signature": None}))


def test_discord_news_selects_pre_and_post_only():
    actions = [
        {"event_phase": "PRE_T90", "event_key": "a", "news_score": 99},
        {"event_phase": "PRE_T15", "event_key": "b", "news_score": 50, "impact_tier": "CRITICAL"},
        {"event_phase": "RELEASE", "event_key": "c", "news_score": 100, "impact_tier": "CRITICAL"},
        {"event_phase": "POST_T5", "event_key": "d", "news_score": 40, "impact_tier": "CRITICAL"},
        {"event_phase": "POST_T30", "event_key": "e", "news_score": 100, "impact_tier": "CRITICAL"},
        {"event_phase": "PRE_T15", "event_key": "high", "news_score": 100, "impact_tier": "HIGH"},
        {"event_phase": "PRE_T15", "event_key": "medium", "news_score": 100, "impact_tier": "MEDIUM"},
    ]
    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    events = discord.build_event_plan(_parsed(), {}, actions, now=now, state={"sent": {}, "last_signature": None})
    contexts = {x["context"] for x in events if "context" in x}
    assert "PRE_T15" in contexts
    assert "POST_T5" in contexts
    assert "PRE_T90" not in contexts
    assert "POST_T30" not in contexts


def test_only_critical_news_is_a_discord_alert():
    actions = [
        {"event_phase": "PRE_T15", "event_key": "high", "news_score": 100, "impact_tier": "HIGH"},
        {"event_phase": "POST_T5", "event_key": "medium", "news_score": 100, "impact_tier": "MEDIUM"},
    ]
    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    events = discord.build_event_plan(
        _parsed(), {}, actions, now=now, state={"sent": {}, "last_signature": None}
    )
    assert not any(str(item["key"]).startswith("news:") for item in events)


def test_material_structure_change_requires_a_meaningful_transition():
    assert discord._is_material_structure_change(
        "BULLISH|BUY|INSIDE|POSITIVE|WAITING|OFF",
        "BULLISH|BUY|INSIDE|POSITIVE|WAITING|OFF",
    ) is False
    assert discord._is_material_structure_change(
        "BULLISH|BUY|INSIDE|POSITIVE|WAITING|OFF",
        "BULLISH|BUY|ABOVE|POSITIVE|WAITING|OFF",
    ) is True


def test_structure_change_is_only_emitted_when_signature_changes():
    state = {"sent": {}, "last_signature": "BEARISH|SELL|INSIDE|NEGATIVE|WAITING|OFF"}
    now = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    events = discord.build_event_plan(_parsed(), {"trade_plan": {"direction": "BUY"}}, now=now, state=state)
    assert any(x["context"] == "STRUCTURE_CHANGE" for x in events)


def test_disabled_by_default_without_flag(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("V4_DISCORD", raising=False)
    assert discord.enabled() is False


# ---- delivery hardening ----------------------------------------------------
import json
import tempfile


class _Resp:
    def __init__(self, status=204, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _enable(monkeypatch, state_file):
    monkeypatch.setenv("V4_DISCORD", "1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/api/webhooks/1/x")
    monkeypatch.setenv("OI_DISCORD_EVENT_STATE_PATH", state_file)
    monkeypatch.setenv("DISCORD_REQUIRE_FOUR_IMAGES", "1")
    monkeypatch.setattr(discord.time, "sleep", lambda s: None)


def test_telegram_html_is_converted_to_discord_markdown():
    rendered = discord._to_discord_markdown(
        "<b>TRADE PLAN</b><br>Entry <code>3,729.06</code>"
        "<p><strong>Risk &amp; invalidation</strong></p>"
        "<ul><li>Wait for M15 close</li><li>Confirm rejection</li></ul>"
    )

    assert rendered.startswith("**TRADE PLAN**\nEntry `3,729.06`")
    assert "**Risk & invalidation**" in rendered
    assert "• Wait for M15 close" in rendered
    assert "• Confirm rejection" in rendered
    assert "<b>" not in rendered and "</b>" not in rendered
    assert "<code>" not in rendered and "&amp;" not in rendered


def test_split_message_never_loses_text_and_respects_limit():
    para = "ย่อหน้า " * 120                      # ~960 chars
    text = "\n\n".join([para] * 6) + "\n" + "x" * 5000    # includes one unbroken token
    chunks = discord._split_message(text, 1900)
    assert all(0 < len(c) <= 1900 for c in chunks)
    assert len(chunks) >= 4
    joined = "".join(chunks).replace("\n", "").replace(" ", "")
    assert joined == text.replace("\n", "").replace(" ", "")
    assert discord._split_message("   ") == []


def test_post_webhook_retries_429_using_retry_after_and_then_succeeds(monkeypatch):
    _enable(monkeypatch, "/tmp/unused-discord-state.json")
    sleeps, calls = [], []
    monkeypatch.setattr(discord.time, "sleep", lambda s: sleeps.append(s))

    def fake_post(url, **kw):
        calls.append(kw)
        return _Resp(429, {"retry_after": 2.5}) if len(calls) == 1 else _Resp(204)

    monkeypatch.setattr(discord.requests, "post", fake_post)
    discord._post_webhook("hello")
    assert len(calls) == 2 and sleeps == [2.5]


def test_post_webhook_gives_up_after_max_attempts(monkeypatch):
    _enable(monkeypatch, "/tmp/unused-discord-state.json")
    monkeypatch.setattr(discord.requests, "post", lambda url, **kw: _Resp(503))
    try:
        discord._post_webhook("hello", max_attempts=2)
    except RuntimeError as exc:
        assert "503" in str(exc)
    else:
        raise AssertionError("expected failure")


def test_discord_image_quality_pass_preserves_dimensions(monkeypatch):
    from io import BytesIO
    from PIL import Image

    source = Image.new("RGB", (3200, 1800), (7, 16, 12))
    buf = BytesIO()
    source.save(buf, format="PNG")

    prepared = discord._prepare_discord_attachment("market.png", buf.getvalue())
    image = Image.open(BytesIO(prepared))
    assert image.size == (3200, 1800)
    assert prepared[:8] == b"\x89PNG\r\n\x1a\n"



def test_post_webhook_sends_images_as_multipart(monkeypatch):
    _enable(monkeypatch, "/tmp/unused-discord-state.json")
    seen = {}

    def fake_post(url, **kw):
        seen.update(kw)
        return _Resp(204)

    monkeypatch.setattr(discord.requests, "post", fake_post)
    discord._post_webhook("chart", [("a.png", b"PNG1"), ("b.png", b"PNG2")])
    assert set(seen["files"]) == {"files[0]", "files[1]"}
    assert json.loads(seen["data"]["payload_json"])["content"] == "chart"


def _run_event(monkeypatch, post, images=None, state=None):
    tmp = tempfile.mkdtemp()
    path = f"{tmp}/state.json"
    if state is not None:
        open(path, "w", encoding="utf-8").write(json.dumps(state))
    _enable(monkeypatch, path)
    monkeypatch.setattr(discord.requests, "post", post)
    monkeypatch.setattr(discord, "build_decision_object", lambda p, a: object())
    monkeypatch.setattr(discord, "render_market_analysis_card", lambda decision: "CARD1 " + ("บทวิเคราะห์ " * 120))
    monkeypatch.setattr(discord, "render_trade_plan_card", lambda decision: "CARD2 TRADE PLAN")
    monkeypatch.setattr(discord, "render_macro_news", lambda p, a: "<b>CARD3 MACRO NEWS</b>")
    monkeypatch.setattr(discord, "_scenario_block", lambda p, a: "**LEGACY SCENARIOS SHOULD NOT BE SENT**")
    parsed = _parsed()
    parsed["observed_at"] = "2026-12-08T00:10:00+00:00"           # Asia open is due
    delivered = discord.send_event_updates(parsed, {}, images=images)
    return delivered, json.loads(open(path, encoding="utf-8").read())


def test_long_article_is_sent_in_full_and_charts_ride_on_last_message(monkeypatch):
    sent = []

    def fake_post(url, **kw):
        sent.append(kw)
        return _Resp(204)

    delivered, state = _run_event(
        monkeypatch,
        fake_post,
        images=[
            ("01_gamma.png", b"1"),
            ("02_gamma_full.png", b"2"),
            ("03_oi_source.png", b"3"),
            ("04_market_story_m15.png", b"4"),
            ("05_chart_h1.png", b"5"),
            ("06_smc_structure.png", b"6"),
        ],
    )
    assert delivered == ["session:ASIA:2026-12-08"]
    texts = [(k.get("json") or json.loads(k["data"]["payload_json"]))["content"] for k in sent]
    assert len(texts) >= 3
    assert all(len(t) <= 2000 for t in texts)
    joined_text = "\n".join(texts)
    assert "CARD1" in joined_text and "CARD2 TRADE PLAN" in joined_text and "**🟨 ข่าวเศรษฐกิจที่ควรติดตาม**" in joined_text
    assert "**🟦 ภาพตลาดทองคำ**" in joined_text
    assert "<b>" not in joined_text and "</b>" not in joined_text
    assert "LEGACY SCENARIOS SHOULD NOT BE SENT" not in joined_text
    assert [bool(k.get("files")) for k in sent] == [False] * (len(sent) - 6) + [True] * 6
    assert all(set(k["files"]) == {"files[0]"} for k in sent[-6:])
    assert [json.loads(k["data"]["payload_json"])["content"] for k in sent[-6:]] == [
        "📈 1/6 — 01_gamma",
        "📈 2/6 — 02_gamma_full",
        "📈 3/6 — 03_oi_source",
        "📈 4/6 — 04_market_story_m15",
        "📈 5/6 — 05_chart_h1",
        "📈 6/6 — 06_smc_structure",
    ]
    assert "session:ASIA:2026-12-08" in state["sent"]


def test_failed_structure_alert_keeps_previous_signature_so_it_retries(monkeypatch):
    tmp_state = {"sent": {}, "last_signature": "BEARISH|SELL|INSIDE|NEGATIVE|WAITING|OFF"}

    def always_fail(url, **kw):
        return _Resp(500)

    delivered, state = _run_event(
        monkeypatch,
        always_fail,
        images=[
            ("01_gamma.png", b"1"), ("02_gamma_full.png", b"2"),
            ("03_oi_source.png", b"3"), ("04_market_story_m15.png", b"4"),
            ("05_chart_h1.png", b"5"), ("06_smc_structure.png", b"6"),
        ],
        state=tmp_state,
    )
    assert delivered == []
    assert state["last_signature"] == "BEARISH|SELL|INSIDE|NEGATIVE|WAITING|OFF"                   # change not forgotten

    ok_calls = []
    delivered, state = _run_event(
        monkeypatch,
        lambda url, **kw: (ok_calls.append(1), _Resp(204))[1],
        images=[
            ("01_gamma.png", b"1"), ("02_gamma_full.png", b"2"),
            ("03_oi_source.png", b"3"), ("04_market_story_m15.png", b"4"),
            ("05_chart_h1.png", b"5"), ("06_smc_structure.png", b"6"),
        ],
        state=tmp_state,
    )
    assert any(k.startswith("structure:") for k in delivered)
    assert state["last_signature"] != "BEARISH|SELL|INSIDE|NEGATIVE|WAITING|OFF"


def test_format_trade_scenarios_is_deterministic_and_marks_conditional():
    plan = {"pending_orders": [
        {"role": "PRIMARY", "side": "SHORT", "order_type": "SELL_LIMIT", "entry": 4042.61, "stop": 4047.61,
         "targets": [4027.61, 4022.61], "rr": [3.0, 4.0], "cancel_if": "กลับเหนือขอบบน"},
        {"role": "ALTERNATIVE", "side": "LONG", "order_type": "BUY_STOP", "entry": 4042.61, "stop": 4037.61,
         "targets": [4057.61], "rr": [3.0], "risk_warning": "spread กว้าง"},
    ]}
    text = discord.format_trade_scenarios(plan)
    assert "conditional, not orders" in text
    assert "PRIMARY SHORT" in text and "SELL LIMIT 4,042.61" in text and "SL 4,047.61 (5.0)" in text
    assert "TP1 4,027.61 (3.0R)" in text and "TP2 4,022.61 (4.0R)" in text
    assert "ALT LONG" in text and "spread กว้าง" in text
    assert discord.format_trade_scenarios({}) == ""


def test_discord_scenario_block_uses_canonical_execution_plan(monkeypatch):
    parsed = _parsed()
    parsed["raw_series"]["canonical_execution_plan"] = {
        "pending_orders": [{
            "role": "PRIMARY", "side": "LONG", "order_type": "BUY_STOP",
            "entry": 3783.49, "stop": 3778.49, "targets": [3788.49], "rr": [1.0],
        }]
    }
    monkeypatch.setattr(discord, "format_trade_scenarios", lambda plan: str(plan))
    assert "3783.49" in discord._scenario_block(parsed, {})


def test_weekly_discord_report_is_split_and_idempotent(monkeypatch, tmp_path):
    path = tmp_path / "weekly-discord-state.json"
    _enable(monkeypatch, str(path))
    sent = []
    monkeypatch.setattr(discord, "_post_webhook", lambda chunk, files=None: sent.append(chunk))
    now = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
    report = "<b>GOLD WEEKLY RECAP</b>\n\n" + ("Weekly research body " * 220)

    assert discord.send_weekly_report("weekly_recap", report, now=now) is True
    first_count = len(sent)
    assert first_count > 1
    assert all(0 < len(chunk) <= discord.DISCORD_MESSAGE_LIMIT for chunk in sent)
    assert "GOLD WEEKLY RECAP" in "\n".join(sent)
    assert "".join(sent).replace(" ", "").replace("\n", "") == (
        discord._to_discord_markdown(report).replace(" ", "").replace("\n", "")
    )
    assert discord.send_weekly_report("weekly_recap", report, now=now) is False
    assert len(sent) == first_count


def test_weekly_discord_report_retries_only_unsent_chunks(monkeypatch, tmp_path):
    path = tmp_path / "weekly-discord-state.json"
    _enable(monkeypatch, str(path))
    sent = []
    attempted = {"count": 0}

    def flaky_post(chunk, files=None):
        attempted["count"] += 1
        if attempted["count"] == 2:
            raise RuntimeError("simulated second chunk failure")
        sent.append(chunk)

    monkeypatch.setattr(discord, "_post_webhook", flaky_post)
    now = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
    report = "Weekly section\n\n" + ("Long body " * 260)

    try:
        discord.send_weekly_report("weekly_recap", report, now=now)
    except RuntimeError as exc:
        assert "second chunk" in str(exc)
    else:
        raise AssertionError("expected partial delivery failure")

    expected_chunks = discord._split_message(discord._to_discord_markdown(report))
    assert sent == expected_chunks[:1]

    assert discord.send_weekly_report("weekly_recap", report, now=now) is True
    assert sent == expected_chunks
    assert attempted["count"] == len(expected_chunks) + 1


def test_active_plan_status_is_rendered_from_persisted_lifecycle_state():
    parsed = _parsed()
    parsed["raw_series"]["active_trade_state"] = {
        "plan_id": "plan-12345678",
        "status": "RUNNING",
        "side": "SHORT",
        "order_type": "SELL_LIMIT",
        "entry": 3703.0,
        "original_stop": 3718.0,
        "active_stop": 3703.0,
        "targets": [3688.0, 3673.0, 3658.0],
        "hit_tps": [1],
        "entry_hit_at": "2026-12-16T12:00:00+00:00",
    }

    block = discord._active_plan_status_block(parsed)

    assert "แผนเดิมที่กำลังติดตาม" in block
    assert "เข้าเงื่อนไขแล้ว" in block
    assert "SELL LIMIT" in block
    assert "Entry: 3,703.00" in block
    assert "SL ปัจจุบัน: 3,703.00" in block
    assert "TP1 3,688.00 ✓" in block
    assert "ไม่ถูกแทนที่ด้วยบทวิเคราะห์รอบใหม่" in block


def test_active_plan_status_is_omitted_when_no_persisted_plan():
    assert discord._active_plan_status_block(_parsed()) == ""
