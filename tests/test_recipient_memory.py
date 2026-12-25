from src.recipient_memory import load_cached_chat_ids, save_authorized_chat_ids


def test_recipient_cache_round_trips(tmp_path):
    path = tmp_path / "recipients.json"
    save_authorized_chat_ids(["456", "123", "123"], path=path)

    assert load_cached_chat_ids(path=path) == ["123", "456"]


def test_recipient_cache_expires(tmp_path):
    path = tmp_path / "recipients.json"
    save_authorized_chat_ids(["123"], path=path)
    payload = path.read_text()
    payload = payload.replace("captured_at", "captured_at", 1)
    import json
    data = json.loads(payload)
    data["captured_at"] = "2020-01-01T00:00:00+00:00"
    path.write_text(json.dumps(data), encoding="utf-8")

    assert load_cached_chat_ids(path=path, max_age_hours=24) == []



def test_recipient_cache_can_forget_permanently_rejected_chat(tmp_path):
    from src.recipient_memory import forget_cached_chat_id

    path = tmp_path / "recipients.json"
    save_authorized_chat_ids(["123", "456"], path=path)

    assert forget_cached_chat_id("123", path=path) is True
    assert load_cached_chat_ids(path=path) == ["456"]
    assert forget_cached_chat_id("123", path=path) is False



def test_quarantine_filters_rejected_chat_id(tmp_path, monkeypatch):
    from src.recipient_memory import (
        filter_quarantined_chat_ids,
        quarantine_chat_id,
        load_quarantined_chat_ids,
    )

    quarantine = tmp_path / "quarantine.json"
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH", str(quarantine))

    assert quarantine_chat_id("123", path=quarantine, hours=24) is True
    assert "123" in load_quarantined_chat_ids(path=quarantine)
    assert filter_quarantined_chat_ids(["123", "456"]) == ["456"]



def test_degraded_telegram_fallback_includes_hardcoded_recipient():
    from src.recipient_memory import resolve_degraded_telegram_recipients

    assert resolve_degraded_telegram_recipients([], []) == ["495081173"]
    assert resolve_degraded_telegram_recipients(["123"], ["456"]) == [
        "123", "456", "495081173"
    ]


def test_degraded_telegram_fallback_deduplicates_and_honors_quarantine(
    tmp_path, monkeypatch
):
    from src.recipient_memory import (
        quarantine_chat_id,
        resolve_degraded_telegram_recipients,
    )

    quarantine = tmp_path / "quarantine.json"
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH", str(quarantine))
    quarantine_chat_id("495081173", path=quarantine, hours=24)

    assert resolve_degraded_telegram_recipients(
        ["123", "123", "495081173"], ["456", "123"]
    ) == ["123", "456"]
