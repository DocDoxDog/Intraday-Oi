from datetime import datetime, timezone, timedelta

from src.weekly_intelligence import (
    _next_week_bounds,
    _snapshot_metrics,
    _trend_label,
    _week_bounds,
)


def test_completed_week_on_saturday_is_monday_to_friday():
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)  # 10:00 ICT Saturday
    start, end = _week_bounds(now)
    ict = timezone(timedelta(hours=7))
    assert start.astimezone(ict).strftime("%Y-%m-%d %H:%M") == "2026-11-30 00:00"
    assert end.astimezone(ict).strftime("%Y-%m-%d %H:%M") == "2026-12-05 00:00"


def test_next_week_plan_on_sunday_starts_next_monday():
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)  # 19:00 ICT Sunday
    start, end = _next_week_bounds(now)
    ict = timezone(timedelta(hours=7))
    assert start.astimezone(ict).strftime("%Y-%m-%d %H:%M") == "2026-12-07 00:00"
    assert end.astimezone(ict).strftime("%Y-%m-%d %H:%M") == "2026-12-12 00:00"


def test_week_snapshot_metrics_are_source_derived():
    rows = [
        {
            "captured_at": "2026-12-01T00:00:00+00:00",
            "contract": "OGTEST",
            "future_price": 3700,
            "vol": 20,
            "raw_series": {
                "totals": {"open_interest_view_total": 1000},
                "gex": {"net_gex": 10_000_000, "call_wall": 3750, "put_wall": 3650, "gamma_flip": 3705},
            },
        },
        {
            "captured_at": "2026-12-04T23:00:00+00:00",
            "contract": "OGTEST",
            "future_price": 3800,
            "vol": 30,
            "raw_series": {
                "totals": {"open_interest_view_total": 1100},
                "gex": {"net_gex": 12_000_000, "call_wall": 3820, "put_wall": 3720, "gamma_flip": 3760},
            },
        },
    ]
    metrics = _snapshot_metrics(rows)
    assert metrics["open"] == 3700
    assert metrics["close"] == 3800
    assert metrics["high"] == 3800
    assert metrics["low"] == 3700
    assert metrics["oi_open"] == 1000
    assert metrics["oi_close"] == 1100
    assert metrics["gex_open"] == 10_000_000
    assert metrics["gex_close"] == 12_000_000
    assert _trend_label(metrics) == "ขาขึ้น"


def test_weekly_report_fails_open_when_supabase_is_unavailable(monkeypatch):
    import src.weekly_intelligence as weekly

    def broken_client():
        raise RuntimeError("exceed_storage_size_quota")

    monkeypatch.setattr("src.supabase_client.get_client", broken_client)
    report = weekly.build_weekly_report(
        "weekly_recap",
        now=datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc),
    )
    assert "GOLD WEEKLY RECAP" in report
    assert "source unavailable" in report



def test_news_archive_merges_reaction_update_for_weekly_recap(tmp_path, monkeypatch):
    import json
    from src.weekly_intelligence import _load_news_archive

    monkeypatch.chdir(tmp_path)
    path = tmp_path / "data/news/news_history.jsonl"
    path.parent.mkdir(parents=True)
    rows = [
        {
            "news_uid": "cpi-002", "record_type": "news",
            "source": "ff_calendar", "title": "US CPI",
            "impact": "HIGH", "relevance": "HIGH",
            "scheduled_at_utc": "2026-12-03T13:30:00+00:00",
            "forecast": "3.0", "previous": "3.1",
        },
        {
            "news_uid": "cpi-002", "record_type": "news_update",
            "recorded_at_utc": "2026-12-03T14:00:00+00:00",
            "actual": "2.9", "m15_range_pts": 18.5,
        },
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    start = datetime(2026, 11, 30, tzinfo=timezone.utc)
    end = datetime(2026, 12, 5, tzinfo=timezone.utc)
    news = _load_news_archive(start, end)
    assert len(news) == 1
    assert news[0]["actual"] == "2.9"
    assert news[0]["m15_range_pts"] == 18.5



def test_weekly_oi_fetch_never_reads_git_archive(monkeypatch):
    import src.weekly_intelligence as weekly

    class BrokenQuery:
        def select(self, *_args): return self
        def gte(self, *_args): return self
        def lt(self, *_args): return self
        def order(self, *_args, **_kwargs): return self
        def limit(self, *_args): return self
        def execute(self): raise RuntimeError("supabase unavailable")

    class BrokenClient:
        def table(self, *_args): return BrokenQuery()

    assert not hasattr(weekly, "_load_oi_archive_rows")
    assert weekly._fetch_snapshots(BrokenClient(), datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 2, tzinfo=timezone.utc)) == []
    assert weekly._fetch_latest_snapshot(BrokenClient()) is None


def test_weekly_plan_has_separate_conditional_scenarios_and_no_premature_orders():
    from src.weekly_intelligence import _upcoming_plan_text

    metrics = {
        "close": 3729.0,
        "call_wall": 3785.0,
        "put_wall": 3715.0,
        "gamma_flip": 3545.0,
        "contract": "GCZ6",
        "dte": 2.4,
        "latest_captured_at": "2026-12-11T21:00:00+00:00",
        "oi_close": 120000,
        "oi_totals": {},
        "gex_details": {},
        "strike_count": 40,
        "expected_ranges": [],
    }
    report = _upcoming_plan_text(
        metrics,
        [],
        datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc),
    )
    assert "กรณีขาขึ้น" in report
    assert "กรณีขาลง" in report
    assert "กรณีแกว่งในกรอบ" in report
    assert "กรณีเปิด Gap" in report
    assert "ยังไม่กำหนด Entry, SL หรือ TP" in report
    assert "ไม่ใช้ระดับเดิมตั้งคำสั่งล่วงหน้าทันที" in report


def test_weekly_delivery_dry_run_builds_preview_without_contacting_channels(monkeypatch, tmp_path):
    import src.weekly_intelligence as weekly

    monkeypatch.setattr(weekly, "build_weekly_report", lambda *_args, **_kwargs: "WEEKLY PREVIEW")
    monkeypatch.setenv("OI_DRY_RUN", "true")
    monkeypatch.setattr(
        weekly,
        "WEEKLY_DELIVERY_STATE_PATH",
        tmp_path / "weekly_delivery_state.json",
    )

    result = weekly.send_weekly_report(
        "weekly_recap",
        now=datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc),
    )

    assert result["status"] == "DRY_RUN"
    assert result["dry_run"] is True
    assert result["report_chars"] == len("WEEKLY PREVIEW")
    assert result["preview"] == "WEEKLY PREVIEW"
    assert result["channels"] == {}
    assert not (tmp_path / "weekly_delivery_state.json").exists()


def test_weekly_delivery_skips_recipients_after_successful_send(monkeypatch, tmp_path):
    import src.weekly_intelligence as weekly
    from src import discord, line, telegram
    import src.supabase_client as supabase_client
    import src.recipient_memory as recipient_memory

    monkeypatch.setattr(weekly, "build_weekly_report", lambda *_args, **_kwargs: "WEEKLY REPORT")
    monkeypatch.delenv("OI_DRY_RUN", raising=False)
    monkeypatch.setattr(weekly, "WEEKLY_DELIVERY_STATE_PATH", tmp_path / "weekly_delivery_state.json")
    monkeypatch.setenv("OI_ACTIVE_TELEGRAM_CHAT_IDS", "")
    monkeypatch.setattr(supabase_client, "get_active_chat_ids", lambda: ["telegram-1"])
    monkeypatch.setattr(supabase_client, "get_active_line_user_ids", lambda: ["line-1"])
    monkeypatch.setattr(supabase_client, "record_delivery_event", lambda **_kwargs: None)
    monkeypatch.setenv("V4_DISCORD", "1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook")
    monkeypatch.setattr(discord, "enabled", lambda: True)
    from src.delivery_outbox import DeliveryClaim
    claimed_keys = set()
    completed_keys = set()

    def fake_claim(*, channel, recipient_id, event_id, phase, payload, **_kwargs):
        key = (channel, recipient_id, event_id, phase)
        if key in completed_keys or key in claimed_keys:
            return DeliveryClaim(
                claimed=False, status="SENT" if key in completed_keys else "IN_PROGRESS",
                delivery_id="delivery-1", lease_owner="existing", attempt_count=1,
                payload_hash="payload",
            )
        claimed_keys.add(key)
        return DeliveryClaim(
            claimed=True, status="SENDING", delivery_id="delivery-1",
            lease_owner="lease-1", attempt_count=1, payload_hash="payload",
        )

    def fake_complete(claim, *, channel, recipient_id, event_id, phase, message_count, **_kwargs):
        key = (channel, recipient_id, event_id, phase)
        claimed_keys.discard(key)
        completed_keys.add(key)
        return True

    def fake_fail(claim, *, channel, recipient_id, event_id, phase, **_kwargs):
        claimed_keys.discard((channel, recipient_id, event_id, phase))
        return True

    monkeypatch.setattr(weekly, "claim_delivery_outbox", fake_claim)
    monkeypatch.setattr(weekly, "complete_delivery_outbox", fake_complete)
    monkeypatch.setattr(weekly, "fail_delivery_outbox", fake_fail)
    monkeypatch.setattr(recipient_memory, "clean_chat_ids", lambda values: sorted({str(value).strip() for value in values if str(value).strip()}))
    monkeypatch.setattr(recipient_memory, "load_cached_chat_ids", lambda: [])
    monkeypatch.setattr(recipient_memory, "save_authorized_chat_ids", lambda _values: None)

    telegram_sends = []
    line_sends = []
    discord_seen = set()

    def fake_telegram(report, *, chat_ids, audit_callback=None):
        telegram_sends.extend(chat_ids)
        for cid in chat_ids:
            if audit_callback:
                audit_callback("SENT", cid, 1, None)

    def fake_line(report, *, recipient_ids, audit_callback=None):
        line_sends.extend(recipient_ids)
        for cid in recipient_ids:
            if audit_callback:
                audit_callback("SENT", cid, 1, None)

    def fake_discord(mode, report, *, now=None):
        key = (mode, report)
        if key in discord_seen:
            return False
        discord_seen.add(key)
        return True

    monkeypatch.setattr(telegram, "send_news", fake_telegram)
    monkeypatch.setattr(line, "send_news", fake_line)
    monkeypatch.setattr(discord, "send_weekly_report", fake_discord, raising=False)
    now = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)

    first = weekly.send_weekly_report("weekly_recap", now=now)
    second = weekly.send_weekly_report("weekly_recap", now=now)

    assert first["status"] == "SENT"
    assert second["status"] == "NO_NEW_DELIVERIES"
    assert telegram_sends == ["telegram-1"]
    assert line_sends == ["line-1"]


def test_weekly_delivery_fails_closed_when_idempotency_state_is_corrupt(monkeypatch, tmp_path):
    import src.weekly_intelligence as weekly

    monkeypatch.setattr(weekly, "build_weekly_report", lambda *_args, **_kwargs: "WEEKLY REPORT")
    monkeypatch.delenv("OI_DRY_RUN", raising=False)
    state_path = tmp_path / "weekly_delivery_state.json"
    state_path.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(weekly, "WEEKLY_DELIVERY_STATE_PATH", state_path)

    result = weekly.send_weekly_report(
        "weekly_recap",
        now=datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc),
    )

    assert result["status"] == "STATE_UNAVAILABLE"
    assert result["channels"] == {}
    assert "delivery_state:RuntimeError" in result["errors"]
