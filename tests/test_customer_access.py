from src.customer_access import resolve_telegram_access


def test_active_customer_without_entitlement_keeps_legacy_access():
    out = resolve_telegram_access(
        [{"id": 21, "chat_id": "8622081180", "name": "tester", "active": True}],
        [],
    )
    assert out["authorized_chat_ids"] == ["8622081180"]
    assert out["legacy_fallback"][0]["reason"] == "NO_GOLD_ENTITLEMENT_ROW"


def test_inactive_customer_is_blocked():
    out = resolve_telegram_access(
        [{"id": 4, "chat_id": "5007676892", "name": "tester", "active": False}],
        [],
    )
    assert out["authorized_chat_ids"] == []
    assert out["blocked"][0]["reason"] == "CUSTOMER_INACTIVE"


def test_explicit_inactive_gold_entitlement_blocks_access():
    out = resolve_telegram_access(
        [{"id": 22, "chat_id": "123", "name": "customer", "active": True}],
        [{"customer_id": 22, "asset_code": "GOLD", "feature": "ALL", "active": False}],
    )
    assert out["authorized_chat_ids"] == []
    assert out["blocked"][0]["reason"] == "GOLD_ENTITLEMENT_INACTIVE"


def test_active_gold_entitlement_allows_access():
    out = resolve_telegram_access(
        [{"id": 22, "chat_id": "123", "name": "customer", "active": True}],
        [{"customer_id": 22, "asset_code": "GOLD", "feature": "ALL", "active": True}],
    )
    assert out["authorized_chat_ids"] == ["123"]


def test_hardcoded_recipient_is_added_only_when_explicitly_enabled():
    customers = [
        {"id": 22, "chat_id": "123", "name": "customer", "active": True}
    ]

    telegram = resolve_telegram_access(
        customers,
        [],
        include_hardcoded_recipients=True,
    )
    line = resolve_telegram_access(customers, [])

    assert telegram["authorized_chat_ids"] == ["123", "8166755737"]
    assert telegram["hardcoded_recipients"] == {"8166755737": "Bam paweena"}
    assert line["authorized_chat_ids"] == ["123"]
    assert line["hardcoded_recipients"] == {}
