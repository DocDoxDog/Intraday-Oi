from scripts.run_live_with_emergency import _enabled, _emergency_ids


def test_emergency_delivery_is_explicit(monkeypatch):
    monkeypatch.delenv("OI_EMERGENCY_DELIVERY", raising=False)
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "123,456")
    assert not _enabled()


def test_emergency_recipient_list_is_bounded_to_nonempty_values(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", " 123, ,456 ,, ")
    assert _emergency_ids() == ["123", "456"]


def test_emergency_recipient_requires_explicit_admin_chat_ids(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    assert __import__("scripts.run_live_with_emergency", fromlist=["_emergency_ids"])._emergency_ids() == []



def test_emergency_fallback_uses_configured_telegram_destination(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "")
    monkeypatch.setenv("OI_EMERGENCY_FALLBACK_CHAT_ID", "999")
    assert __import__("scripts.run_live_with_emergency", fromlist=["_emergency_ids"])._emergency_ids() == ["999"]


def test_explicit_admin_ids_win_over_fallback(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "123,456")
    monkeypatch.setenv("OI_EMERGENCY_FALLBACK_CHAT_ID", "999")
    assert __import__("scripts.run_live_with_emergency", fromlist=["_emergency_ids"])._emergency_ids() == ["123", "456"]


def test_emergency_uses_cached_customer_registry_before_owner_fallback(monkeypatch, tmp_path):
    import scripts.run_live_with_emergency as emergency

    cache = tmp_path / "recipients.json"
    from src.recipient_memory import save_authorized_chat_ids

    save_authorized_chat_ids(["123", "456"], path=cache)
    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.setattr(emergency, "_original_get_active_chat_ids", lambda: (_ for _ in ()).throw(RuntimeError("SUPABASE_DOWN")))
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache))
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "999")

    assert emergency._get_active_chat_ids_with_emergency() == ["123", "456"]


def test_configured_active_recipient_allowlist_is_used_before_cache(monkeypatch, tmp_path):
    import scripts.run_live_with_emergency as emergency
    cache = tmp_path / "recipients.json"
    from src.recipient_memory import save_authorized_chat_ids
    save_authorized_chat_ids(["999"], path=cache)

    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.setenv("OI_ACTIVE_TELEGRAM_CHAT_IDS", "123, 456, 123")
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache))
    monkeypatch.setattr(
        emergency,
        "_original_get_active_chat_ids",
        lambda: (_ for _ in ()).throw(RuntimeError("SUPABASE_DOWN")),
    )

    assert emergency._get_active_chat_ids_with_emergency() == ["123", "456"]
    assert emergency.os.environ["OI_EMERGENCY_ACTIVE"] == "1"
    assert emergency.load_cached_chat_ids(path=cache) == ["123", "456"]
