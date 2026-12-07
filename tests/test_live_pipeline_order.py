from pathlib import Path

from src import main as live_main


def _line_numbers(text: str, needle: str) -> list[int]:
    return [
        i + 1
        for i, line in enumerate(text.splitlines())
        if needle in line
    ]


def test_supabase_writes_are_after_telegram_live_path():
    source = Path(live_main.__file__).read_text(encoding="utf-8")
    telegram_send = min(_line_numbers(source, "telegram.send("))
    telegram_news = min(_line_numbers(source, "telegram.send_news("))
    first_live_delivery = min(telegram_send, telegram_news)
    first_persistence = min(
        _line_numbers(source, "upload_screenshot(")
        + _line_numbers(source, "upsert_market_bars(")
        + _line_numbers(source, "insert_news_announcements(")
        + _line_numbers(source, "insert_snapshot(")
    )
    assert first_live_delivery < first_persistence


def test_live_path_buffers_delivery_audit_before_final_persistence():
    source = Path(live_main.__file__).read_text(encoding="utf-8")
    assert "sink=pending_delivery_events" in source
    assert "for event in pending_delivery_events:" in source
    assert "record_delivery_event(**event)" in source
