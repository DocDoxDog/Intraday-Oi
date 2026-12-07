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
