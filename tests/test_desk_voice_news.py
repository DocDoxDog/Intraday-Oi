from types import SimpleNamespace

from src.desk_voice import render_news


def test_news_renderer_does_not_claim_no_news_when_feed_is_partial():
    decision = SimpleNamespace(voice={
        "news": [],
        "news_status": "PARTIAL",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "ยืนยันไม่ได้ว่าไม่มีข่าว" in text
    assert "ไม่มีข่าวแรง" not in text


def test_news_renderer_reports_verified_empty_feed():
    decision = SimpleNamespace(voice={
        "news": [],
        "news_status": "NO_NEWS",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "ตรวจ feed สำเร็จแล้ว" in text


def test_news_renderer_shows_scheduled_medium_events():
    decision = SimpleNamespace(voice={
        "news": ["• [MEDIUM] USD — Core PCE Price Index m/m · คาด 0.2% · ก่อน 0.3%"],
        "news_status": "HEALTHY",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "Core PCE Price Index" in text


def test_unknown_feed_health_marks_displayed_headlines_as_unverified():
    decision = SimpleNamespace(voice={
        "news": ["• [MEDIUM] USD — CPI"],
        "news_status": "UNKNOWN",
        "news_pipeline_status": "OK",
        "news_failed": False,
    })
    text = render_news(decision)
    assert "ข้อมูลบางส่วน" in text
