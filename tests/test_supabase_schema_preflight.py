from scripts.supabase_schema_preflight import (
    CORE_REQUIRED_TABLES,
    OPTIONAL_TABLES,
    REQUIRED_TABLES,
    RPC_ONLY_OBJECTS,
    inspect_table_contract,
)


class _Response:
    data = []


class _Query:
    def __init__(self, table, failures, calls):
        self.table_name = table
        self.failures = failures
        self.calls = calls

    def select(self, columns):
        self.calls.append((self.table_name, "select", columns))
        return self

    def limit(self, value):
        self.calls.append((self.table_name, "limit", value))
        return self

    def execute(self):
        self.calls.append((self.table_name, "execute", None))
        failure = self.failures.get(self.table_name)
        if failure:
            raise failure
        return _Response()


class _Client:
    def __init__(self, failures=None):
        self.failures = failures or {}
        self.calls = []

    def table(self, table_name):
        return _Query(table_name, self.failures, self.calls)


class _ApiError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def test_all_expected_tables_visible_is_healthy():
    client = _Client()
    result = inspect_table_contract(client)

    assert result["status"] == "HEALTHY"
    assert result["critical_status"] == "HEALTHY"
    assert result["checked_count"] == len(REQUIRED_TABLES)
    assert result["missing_tables"] == []
    assert result["unavailable_tables"] == []
    assert len(client.calls) == len(REQUIRED_TABLES) * 3


def test_missing_core_tables_degrade_critical_persistence():
    result = inspect_table_contract(_Client({
        "market_bars": _ApiError("Could not find the table in schema cache", "PGRST205"),
        "trade_plan_journal": _ApiError("PGRST205"),
    }))

    assert result["status"] == "DEGRADED"
    assert result["critical_status"] == "DEGRADED"
    assert result["missing_core_tables"] == ["market_bars", "trade_plan_journal"]
    assert result["unavailable_core_tables"] == []


def test_missing_optional_research_tables_are_partial_not_core_degraded():
    result = inspect_table_contract(_Client({
        "gold_market_economics_observations": _ApiError("PGRST205"),
    }))

    assert result["status"] == "PARTIAL"
    assert result["critical_status"] == "HEALTHY"
    assert result["missing_optional_tables"] == ["gold_market_economics_observations"]
    assert result["missing_core_tables"] == []


def test_permission_or_network_errors_are_not_misclassified_as_missing():
    result = inspect_table_contract(_Client({
        "market_bars": _ApiError("permission denied", "42501"),
    }))

    assert result["status"] == "DEGRADED"
    assert result["missing_tables"] == []
    assert result["unavailable_tables"] == [{
        "table": "market_bars",
        "error_class": "_ApiError",
        "error_code": "42501",
    }]


def test_custom_contract_can_be_restricted_to_specific_core_tables():
    result = inspect_table_contract(_Client(), ["market_bars", "market_news"])

    assert result["status"] == "HEALTHY"
    assert result["required_count"] == 2
    assert result["core_required_count"] == 2
    assert result["optional_count"] == 0


def test_unknown_table_name_in_custom_contract_is_treated_as_optional():
    result = inspect_table_contract(_Client(), ["market_bars", "custom_research_table"])

    assert result["status"] == "HEALTHY"
    assert result["core_required_count"] == 1
    assert result["optional_count"] == 1


def test_preflight_never_invokes_rpc_or_fetches_nonzero_rows():
    client = _Client()
    inspect_table_contract(client, ["market_bars"])

    assert client.calls == [
        ("market_bars", "select", "*"),
        ("market_bars", "limit", 0),
        ("market_bars", "execute", None),
    ]
    assert not hasattr(client, "rpc")


def test_error_detection_uses_postgrest_missing_table_signal():
    result = inspect_table_contract(_Client({
        "market_news": _ApiError("Could not find the table in schema cache"),
    }), ["market_news"])

    assert result["missing_tables"] == ["market_news"]


def test_core_and_optional_contracts_have_no_duplicates():
    assert len(CORE_REQUIRED_TABLES) == len(set(CORE_REQUIRED_TABLES))
    assert len(OPTIONAL_TABLES) == len(set(OPTIONAL_TABLES))
    assert set(CORE_REQUIRED_TABLES).isdisjoint(OPTIONAL_TABLES)


def test_delivery_outbox_is_rpc_only_and_not_directly_probed():
    client = _Client()
    result = inspect_table_contract(client)

    assert "delivery_outbox" not in REQUIRED_TABLES
    assert "delivery_outbox" not in result["checked_tables"]
    assert "delivery_outbox" not in [call[0] for call in client.calls]
    assert result["rpc_only_objects"] == list(RPC_ONLY_OBJECTS)
    assert result["status"] == "HEALTHY"


def test_rpc_only_objects_are_separate_from_selectable_table_contract():
    assert set(RPC_ONLY_OBJECTS).isdisjoint(REQUIRED_TABLES)
    assert "delivery_outbox" in RPC_ONLY_OBJECTS


def test_missing_app_config_is_partial_not_core_degraded():
    class MissingAppConfigClient(FakeClient):
        def table(self, name):
            if name == "app_config":
                raise MissingTableError("app_config", "PGRST205")
            return super().table(name)

    assert "app_config" not in CORE_REQUIRED_TABLES
    assert "app_config" in OPTIONAL_TABLES

    result = inspect_table_contract(MissingAppConfigClient())
    assert result["status"] == "PARTIAL"
    assert result["critical_status"] == "HEALTHY"
    assert result["missing_optional_tables"] == ["app_config"]
    assert result["missing_core_tables"] == []
