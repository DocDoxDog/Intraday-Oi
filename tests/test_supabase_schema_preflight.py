from scripts.supabase_schema_preflight import REQUIRED_TABLES, inspect_table_contract


class _Response:
    data = []


class _Query:
    def __init__(self, table, failures):
        self.table_name = table
        self.failures = failures

    def select(self, *_):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        failure = self.failures.get(self.table_name)
        if failure:
            raise failure
        return _Response()


class _Client:
    def __init__(self, failures=None):
        self.failures = failures or {}

    def table(self, table_name):
        return _Query(table_name, self.failures)


class _ApiError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def test_schema_preflight_passes_when_every_required_table_is_visible():
    result = inspect_table_contract(_Client())
    assert result["status"] == "HEALTHY"
    assert result["checked_count"] == len(REQUIRED_TABLES)
    assert result["missing_tables"] == []
    assert result["unavailable_tables"] == []


def test_schema_preflight_names_missing_tables_without_blocking_the_run():
    result = inspect_table_contract(_Client({
        "market_news": _ApiError("Could not find the table in schema cache", "PGRST205"),
        "trade_plan_journal": _ApiError("PGRST205"),
    }))
    assert result["status"] == "DEGRADED"
    assert result["missing_tables"] == ["market_news", "trade_plan_journal"]
    assert result["unavailable_tables"] == []


def test_schema_preflight_distinguishes_permission_or_network_errors_from_missing_tables():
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


def test_schema_preflight_can_be_limited_to_a_small_contract():
    result = inspect_table_contract(_Client(), ["market_bars", "market_news"])
    assert result["status"] == "HEALTHY"
    assert result["required_count"] == 2
    assert result["checked_count"] == 2



def test_missing_optional_research_table_is_partial_not_core_degraded():
    result = inspect_table_contract(_Client({
        "gold_market_economics_observations": _ApiError("PGRST205"),
    }))
    assert result["status"] == "PARTIAL"
    assert result["critical_status"] == "HEALTHY"
    assert result["missing_optional_tables"] == ["gold_market_economics_observations"]
    assert result["missing_core_tables"] == []


def test_missing_core_schema_table_degrades_critical_persistence_contract():
    result = inspect_table_contract(_Client({
        "market_news": _ApiError("PGRST205"),
        "gold_market_economics_observations": _ApiError("PGRST205"),
    }))
    assert result["status"] == "DEGRADED"
    assert result["critical_status"] == "DEGRADED"
    assert result["missing_core_tables"] == ["market_news"]
    assert result["missing_optional_tables"] == ["gold_market_economics_observations"]
