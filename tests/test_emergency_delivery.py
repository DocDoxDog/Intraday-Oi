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
