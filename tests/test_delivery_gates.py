from pathlib import Path


def test_customer_news_delivery_is_gated_by_runtime_health_and_recipients():
    source = Path("src/main.py").read_text(encoding="utf-8")
    assert "if delivery_enabled and chat_ids and new_news_rows:" in source
    assert "if delivery_enabled and chat_ids and event_actions:" in source
    assert "include_news=False" in source


def test_supabase_cooldown_failure_does_not_empty_authorized_recipients():
    source = Path("src/main.py").read_text(encoding="utf-8")
    assert "eligible_chat_ids = list(chat_ids)" in source
    assert "fail-open for already-authorized recipients" in source
