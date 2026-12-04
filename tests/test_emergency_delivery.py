from scripts.run_live_with_emergency import _enabled, _emergency_ids


def test_emergency_delivery_is_explicit(monkeypatch):
    monkeypatch.delenv("OI_EMERGENCY_DELIVERY", raising=False)
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", "123,456")
    assert not _enabled()


def test_emergency_recipient_list_is_bounded_to_nonempty_values(monkeypatch):
    monkeypatch.setenv("OI_EMERGENCY_ADMIN_CHAT_IDS", " 123, ,456 ,, ")
    assert _emergency_ids() == ["123", "456"]
