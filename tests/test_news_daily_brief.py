from datetime import datetime, timedelta, timezone

from src.news_daily_brief import build_daily_news_board, mark_sent, maybe_daily_board


def _rows():
    return [
        {
            "currency": "USD",
            "event_time": "2026-12-08T12:30:00+00:00",
            "event": "CPI",
            "impact_tier": "CRITICAL",
            "actual": "",
            "forecast": "3.1",
            "previous": "3.0",
            "headline": "CPI",
        },
        {
            "currency": "USD",
            "event_time": "2026-12-08T15:00:00+00:00",
            "event": "Fed Speaker",
            "impact_tier": "MEDIUM",
            "actual": "",
            "forecast": "",
            "previous": "",
        },
        {
            "currency": "EUR",
            "event_time": "2026-12-08T12:30:00+00:00",
            "event": "Euro event",
            "impact_tier": "HIGH",
        },
    ]


def test_daily_board_filters_usd_medium_high_and_keeps_schedule():
    now = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)
    text = build_daily_news_board(_rows(), now=now)
    assert "NEWS — TODAY" in text
    assert "CPI" in text
    assert "Fed Speaker" in text
    assert "Euro event" not in text
    assert "USD events: 2" in text


def test_evening_board_shows_released_and_upcoming():
    now = datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc)
    text = build_daily_news_board(_rows(), now=now, evening=True)
    assert "NEWS — EVENING MAP" in text
    assert "ประกาศแล้ว" in text
    assert "เหลือรอ" in text


def test_daily_board_is_due_once_per_window(tmp_path, monkeypatch):
    monkeypatch.setenv("OI_NEWS_DAILY_STATE_PATH", str(tmp_path / "news.json"))
    now = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)  # 07:00 ICT
    first = maybe_daily_board(_rows(), now=now)
    assert first and first[0] == "morning"
    mark_sent(first[0], now)
    second = maybe_daily_board(_rows(), now=now + timedelta(minutes=15))
    assert second is None
