import pytest

from src.supabase_client import load_latest_gold_economics, upsert_wgc_gold_economics


class _Response:
    def __init__(self, data=None):
        self.data = data or []


class _Query:
    def __init__(self, client, table):
        self.client = client
        self.table_name = table
        self.rows = None
        self.filters = []

    def upsert(self, rows, on_conflict=None):
        self.rows = rows
        self.client.upserts.append((self.table_name, rows, on_conflict))
        return self

    def select(self, fields):
        self.client.selected_fields = fields
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def order(self, key, desc=False):
        self.client.ordering = (key, desc)
        return self

    def limit(self, value):
        self.client.limit_value = value
        return self

    def execute(self):
        if self.rows is not None:
            return _Response(self.rows)
        return _Response(self.client.rows)


class _Client:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.upserts = []
        self.selected_fields = None
        self.ordering = None
        self.limit_value = None

    def table(self, name):
        return _Query(self, name)


def _observation(metric="mine_production_tonnes", value=900):
    return {
        "snapshot_id": "7b7c1b6f-2c9f-4f89-8c0b-7e52f4a8d9f1",
        "snapshot_observation_count": 3,
        "source": "World Gold Council",
        "dataset": "wgc_gold_supply_demand_quarterly",
        "metric": metric,
        "period": "2026-Q3",
        "as_of": "2026-09-30",
        "value": value,
        "unit": "tonnes",
        "definition": "Quarterly value.",
        "source_url": "https://www.gold.org/goldhub/data/gold-demand-by-country",
        "source_api_url": "https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
        "published_at": "2026-11-03",
        "page_data_as_of": "2026-09-30",
        "source_api_response_time": "2026-12-05 11:28:26",
        "retrieved_at": "2026-12-12T12:00:00+00:00",
        "source_series": "Mine production",
        "source_section": "Supply_Quarterly",
        "methodology_version": "wgc-chart-normalizer-v1",
    }


def test_upsert_wgc_observations_uses_unique_source_dataset_metric_period():
    client = _Client()
    rows = [_observation(), _observation("gold_etf_demand_tonnes", -20)]
    for row in rows:
        row["snapshot_observation_count"] = len(rows)

    written = upsert_wgc_gold_economics(rows, client=client)

    assert written == 2
    table, saved, conflict = client.upserts[0]
    assert table == "gold_market_economics_observations"
    assert len(saved) == 2
    assert conflict == "source,dataset,metric,period,snapshot_id"
    assert saved[0]["source_api_response_time"] == "2026-12-05 11:28:26"


def test_upsert_rejects_unknown_metric_and_non_tonne_units():
    client = _Client()
    bad_metric = _observation()
    bad_metric["metric"] = "otc_investment_demand_tonnes"

    try:
        upsert_wgc_gold_economics([bad_metric], client=client)
        assert False, "unknown metric should be rejected"
    except ValueError as exc:
        assert "unrecognized WGC metric" in str(exc)

    bad_unit = _observation()
    bad_unit["unit"] = "USD"

    try:
        upsert_wgc_gold_economics([bad_unit], client=client)
        assert False, "non-tonne unit should be rejected"
    except ValueError as exc:
        assert "must use tonnes" in str(exc)


def test_load_latest_wgc_packet_returns_one_period_only():
    rows = [
        {
            **_observation(),
            "metric": "mine_production_tonnes",
            "value": 910,
        },
        {
            **_observation(),
            "metric": "gold_etf_demand_tonnes",
            "value": -20,
        },
        {
            **_observation(),
            "period": "2026-Q2",
            "as_of": "2026-06-30",
            "metric": "mine_production_tonnes",
            "value": 900,
        },
    ]
    client = _Client(rows)

    packet = load_latest_gold_economics(client=client)

    assert packet["period"] == "2026-Q3"
    assert packet["status"] == "PARTIAL"
    assert "central_bank_net_purchases_tonnes" in packet["missing_metrics"]
    assert packet["snapshot_id"] == "7b7c1b6f-2c9f-4f89-8c0b-7e52f4a8d9f1"
    assert packet["snapshot_complete"] is True
    assert packet["snapshot_observation_count"] == 3
    assert set(packet["metrics"]) == {"mine_production_tonnes", "gold_etf_demand_tonnes"}
    assert packet["metrics"]["gold_etf_demand_tonnes"]["value"] == -20
    assert packet["source_api_response_time"] == "2026-12-05 11:28:26"
    assert client.limit_value == 1000


def test_upsert_rejects_incomplete_snapshot_batch():
    client = _Client()
    rows = [_observation(), _observation("gold_etf_demand_tonnes", -20)]
    with pytest.raises(ValueError, match="complete, internally consistent snapshot"):
        upsert_wgc_gold_economics(rows, client=client)


def test_loader_marks_partially_persisted_snapshot_incomplete():
    rows = [
        {
            **_observation(),
            "metric": "mine_production_tonnes",
            "value": 910,
            "snapshot_observation_count": 4,
        },
        {
            **_observation(),
            "metric": "gold_etf_demand_tonnes",
            "value": -20,
            "snapshot_observation_count": 4,
        },
    ]
    packet = load_latest_gold_economics(client=_Client(rows))

    assert packet["snapshot_complete"] is False
    assert packet["status"] == "PARTIAL"
