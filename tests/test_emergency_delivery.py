from scripts.run_live_with_emergency import _clean_chat_ids, _enabled, _emergency_ids, _merge_recipient_sources


def test_emergency_delivery_is_explicit(monkeypatch):
    monkeypatch.delenv("OI_EMERGENCY_DELIVERY", raising=False)
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "123,456")
    assert not _enabled()


def test_emergency_recipient_list_is_bounded_to_nonempty_values(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", " 123, ,456 ,, ")
    assert _emergency_ids() == ["123", "456"]


def test_clean_chat_ids_deduplicates_and_sorts():
    assert _clean_chat_ids([" 456", "", "123", "456", " 123 "]) == ["123", "456"]


def test_merge_recipient_sources_unions_all_known_recipients():
    assert _merge_recipient_sources(["123", "456"], ["456", "789"]) == [
        "123",
        "456",
        "789",
    ]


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

    recipients = emergency._get_active_chat_ids_with_emergency()
    assert "123" in recipients
    assert "456" in recipients
    assert len(recipients) == 12


def test_degraded_delivery_merges_allowlist_and_cache(monkeypatch, tmp_path):
    import scripts.run_live_with_emergency as emergency

    cache = tmp_path / "recipients.json"
    from src.recipient_memory import save_authorized_chat_ids

    save_authorized_chat_ids(["456", "789"], path=cache)
    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.setenv("OI_ACTIVE_TELEGRAM_CHAT_IDS", "123, 456, 123")
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache))
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "999")
    monkeypatch.setattr(
        emergency,
        "_original_get_active_chat_ids",
        lambda: (_ for _ in ()).throw(RuntimeError("SUPABASE_DOWN")),
    )

    recipients = emergency._get_active_chat_ids_with_emergency()
    assert all(item in recipients for item in ("123", "456", "789"))
    assert len(recipients) == 11
    assert emergency.os.environ["OI_EMERGENCY_ACTIVE"] == "1"
    cached = emergency.load_cached_chat_ids(path=cache)
    assert all(item in cached for item in ("123", "456", "789"))
    assert len(cached) == 12


def test_hardcoded_active_customers_prevent_owner_only_fallback(monkeypatch, tmp_path):
    import scripts.run_live_with_emergency as emergency

    cache = tmp_path / "missing.json"
    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache))
    monkeypatch.delenv("OI_ACTIVE_TELEGRAM_CHAT_IDS", raising=False)
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "999")
    monkeypatch.setattr(
        emergency,
        "_original_get_active_chat_ids",
        lambda: (_ for _ in ()).throw(RuntimeError("SUPABASE_DOWN")),
    )

    recipients = emergency._get_active_chat_ids_with_emergency()
    assert len(recipients) == 9
    assert "8166755737" in recipients
    assert "999" not in recipients


def test_empty_registry_uses_known_recipients_in_explicit_emergency_mode(monkeypatch, tmp_path):
    import scripts.run_live_with_emergency as emergency
    cache = tmp_path / "recipients.json"
    from src.recipient_memory import save_authorized_chat_ids

    save_authorized_chat_ids(["789"], path=cache)
    monkeypatch.setenv("OI_EMERGENCY_DELIVERY", "1")
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(cache))
    monkeypatch.setenv("OI_ACTIVE_TELEGRAM_CHAT_IDS", "123,456")
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "999")
    monkeypatch.setattr(emergency, "_original_get_active_chat_ids", lambda: [])

    recipients = emergency._get_active_chat_ids_with_emergency()

    assert recipients == sorted(set(emergency.HARDCODED_ACTIVE_TELEGRAM_CHAT_IDS) | {"123", "456", "789"})
    assert emergency.os.environ["OI_EMERGENCY_ACTIVE"] == "1"


def test_empty_registry_does_not_fallback_when_emergency_disabled(monkeypatch):
    import scripts.run_live_with_emergency as emergency

    monkeypatch.delenv("OI_EMERGENCY_DELIVERY", raising=False)
    monkeypatch.setattr(emergency, "_original_get_active_chat_ids", lambda: [])

    assert emergency._get_active_chat_ids_with_emergency() == []


def test_invalid_registry_values_are_discarded_when_supabase_is_reachable(monkeypatch):
    import scripts.run_live_with_emergency as emergency

    monkeypatch.setattr(emergency, "_original_get_active_chat_ids", lambda: ["registry-only", "123456789"])
    recipients = emergency._get_active_chat_ids_with_emergency()
    assert "registry-only" not in recipients
    assert "123456789" in recipients
    assert len(recipients) == 1


def test_clean_chat_ids_rejects_non_numeric_registry_values():
    assert _clean_chat_ids(["123456789", "registry-only", " ", "-1001234567890"]) == [
        "-1001234567890", "123456789"
    ]
