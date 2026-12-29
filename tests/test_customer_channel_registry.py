from types import SimpleNamespace

from src import supabase_client


class _FakeTable:
    def __init__(self, name, data, calls):
        self.name = name
        self.data = data
        self.calls = calls

    def select(self, fields):
        self.calls.append((self.name, fields))
        return self

    def execute(self):
        return SimpleNamespace(data=self.data.get(self.name, []))


class _FakeClient:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def table(self, name):
        return _FakeTable(name, self.data, self.calls)


def test_line_registry_maps_linked_line_id_through_the_same_gold_entitlement_gate(monkeypatch):
    fake = _FakeClient({
        "customers": [
            {"id": 1, "line_user_id": "U_ACTIVE", "name": "active", "active": True, "want_line": True},
            {"id": 2, "line_user_id": "U_OPTED_OUT", "name": "opted-out", "active": True, "want_line": False},
            {"id": 3, "line_user_id": None, "name": "not-linked", "active": True, "want_line": True},
            {"id": 4, "line_user_id": "U_INACTIVE", "name": "inactive", "active": False, "want_line": True},
        ],
        "user_entitlements": [
            {"customer_id": 1, "asset_code": "GOLD", "feature": "ALL", "active": True},
            {"customer_id": 2, "asset_code": "GOLD", "feature": "ALL", "active": True},
            {"customer_id": 3, "asset_code": "GOLD", "feature": "ALL", "active": True},
            {"customer_id": 4, "asset_code": "GOLD", "feature": "ALL", "active": True},
        ],
    })
    monkeypatch.setattr(supabase_client, "get_client", lambda: fake)

    assert supabase_client.get_active_line_user_ids() == ["U_ACTIVE"]
    assert ("customers", "id,line_user_id,name,active,want_line") in fake.calls
    assert ("user_entitlements", "customer_id,asset_code,feature,active") in fake.calls


def test_line_registry_keeps_legacy_active_customer_access_when_no_entitlement_exists(monkeypatch):
    fake = _FakeClient({
        "customers": [
            {"id": 10, "line_user_id": "U_LEGACY", "name": "legacy", "active": True, "want_line": True},
        ],
        "user_entitlements": [],
    })
    monkeypatch.setattr(supabase_client, "get_client", lambda: fake)

    assert supabase_client.get_active_line_user_ids() == ["U_LEGACY"]


def test_empty_line_registry_returns_empty_list_not_registry_error(monkeypatch):
    fake = _FakeClient({"customers": [], "user_entitlements": []})
    monkeypatch.setattr(supabase_client, "get_client", lambda: fake)

    assert supabase_client.get_active_line_user_ids() == []
