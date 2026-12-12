import pytest

from src.supabase_client import (
    complete_wgc_snapshot,
    load_latest_gold_economics,
    upsert_wgc_gold_economics,
    verify_wgc_snapshot,
)


class _Response:
    def __init__(self, data=None, count=None):
        self.data = data or []
        self.count = count


class _Query:
    def __init__(self, client, table):
        self.client = client
        self.table_name = table
        self.rows = None
        self.filters = []
        self.orders = []
        self.max_rows = None
        self.count_mode = False
        self.head = False

    def upsert(self, rows, on_conflict=None):
        self.rows = rows
        self.client.upserts.append((self.table_name, rows, on_conflict))
        return self

    def update(self, values):
        self.update_values = values
        return self

    def select(self, fields, count=None, head=False):
        self.client.selected_fields = fields
        self.count_mode = count == "exact"
        self.head = head
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def order(self, key, desc=False):
        self.orders.append((key, desc))
        return self

    def limit(self, value):
        self.max_rows = value
        self.client.limit_value = value
        return self

    def execute(self):
        if self.rows is not None:
            return _Response(self.rows)
        filtered = list(self.client.rows)
        for key, value in self.filters:
            filtered = [row for row in filtered if row.get(key) == value]
        for key, desc in reversed(self.orders):
            filtered.sort(key=lambda row: str(row.get(key) or ""), reverse=desc)
        if self.count_mode:
            return _Response([], count=len(filtered))
        if getattr(self, "update_values", None):
            for row in filtered:
                row.update(self.update_values)
            return _Response(filtered)
        if self.max_rows is not None:
            filtered = filtered[:self.max_rows]
        return _Response(filtered)


class _Client:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.upserts = []
        self.selected_fields = None
        self.limit_value = None

    def table(self, name):
        return _Query(self, name)


def _observation(metric="mine_production_tonnes", value=900, as_of="2026-09-30", period="2026-Q3"):
    return {
        "snapshot_id": "7b7c1b6f-2c9f-4f89-8c0b-7e52f4a8d9f1",
        "snapshot_observation_count": 3,
        "snapshot_complete": True,
        "source": "World Gold Council",
        "dataset": "wgc_gold_supply_demand_quarterly",
        "metric": metric,
        "period": period,
        "as_of": as_of,
        "value": value,
        "unit": "tonnes",
        "definition": "Quarterly value.",
        "historical_methodology": "Metals Focus quarterly series",
        "data_coverage": "WGC_SECTOR_AGGREGATE",
        "revision_policy": "SUBJECT_TO_REVISION",
        "source_url": "https://www.gold.org/goldhub/data/gold-demand-by-country",
        "source_api_url": "https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
        "published_at": "2026-11-03",
        "page_modified_at": "2026-11-04",
        "page_data_as_of": "2026-09-30",
        "source_api_response_time": "2026-12-05 11:28:26",
        "retrieved_at": "2026-12-12T12:00:00+00:00",
        "source_series": "Mine production",
        "source_section": "Supply_Quarterly",
        "methodology_version": "wgc-chart-normalizer-v1",
    }


def test_upsert_wgc_observations_uses_snapshot_aware_unique_key():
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
    assert saved[0]["historical_methodology"] == "Metals Focus quarterly series"
    assert saved[0]["snapshot_complete"] is False


def test_upsert_rejects_unknown_metric_and_non_tonne_units():
    client = _Client()
    bad_metric = _observation()
    bad_metric["metric"] = "otc_investment_demand_tonnes"

    with pytest.raises(ValueError, match="unrecognized WGC metric"):
        upsert_wgc_gold_economics([bad_metric], client=client)

    bad_unit = _observation()
    bad_unit["unit"] = "USD"

    with pytest.raises(ValueError, match="must use tonnes"):
        upsert_wgc_gold_economics([bad_unit], client=client)


def test_upsert_rejects_incomplete_snapshot_batch():
    client = _Client()
    rows = [_observation(), _observation("gold_etf_demand_tonnes", -20)]

    with pytest.raises(ValueError, match="complete, internally consistent snapshot"):
        upsert_wgc_gold_economics(rows, client=client)


def test_load_latest_wgc_packet_reads_only_latest_quarter_metrics():
    rows = [
        _observation("mine_production_tonnes", 910),
        _observation("gold_etf_demand_tonnes", -20),
        _observation("mine_production_tonnes", 900, as_of="2026-06-30", period="2026-Q2"),
    ]
    client = _Client(rows)
    packet = load_latest_gold_economics(client=client)

    assert packet["period"] == "2026-Q3"
    assert packet["status"] == "PARTIAL"
    assert packet["latest_period_complete"] is False
    assert "central_bank_net_purchases_tonnes" in packet["missing_metrics"]
    assert packet["snapshot_id"] == "7b7c1b6f-2c9f-4f89-8c0b-7e52f4a8d9f1"
    assert packet["snapshot_complete"] is True
    assert packet["snapshot_observation_count"] == 3
    assert set(packet["metrics"]) == {"mine_production_tonnes", "gold_etf_demand_tonnes"}
    assert packet["metrics"]["gold_etf_demand_tonnes"]["value"] == -20
    assert packet["source_api_response_time"] == "2026-12-05 11:28:26"
    assert packet["page_modified_at"] == "2026-11-04"
    assert packet["snapshot_id"]
    assert packet["status"] == "PARTIAL"
    assert client.limit_value == 20


def test_snapshot_verifier_detects_complete_and_incomplete_persistence():
    snapshot_id = "7b7c1b6f-2c9f-4f89-8c0b-7e52f4a8d9f1"
    complete_rows = [_observation(), _observation("gold_etf_demand_tonnes", -20), _observation("recycling_tonnes", 305)]
    for row in complete_rows:
        row["snapshot_complete"] = False
    incomplete_rows = complete_rows[:2]

    assert verify_wgc_snapshot(snapshot_id, 3, client=_Client(complete_rows)) is True
    assert verify_wgc_snapshot(snapshot_id, 3, client=_Client(incomplete_rows)) is False
    complete_client = _Client(complete_rows)
    assert complete_wgc_snapshot(snapshot_id, 3, client=complete_client) is True
    assert all(row["snapshot_complete"] is True for row in complete_client.rows)


def test_live_loader_ignores_newer_incomplete_snapshot():
    completed = _observation()
    incomplete = {
        **_observation("mine_production_tonnes", 999, as_of="2026-12-31", period="2026-Q4"),
        "snapshot_id": "8c8b5b55-3f43-4c11-a3ab-8c4d8c8a6f6a",
        "snapshot_complete": False,
        "retrieved_at": "2026-12-13T12:00:00+00:00",
    }
    packet = load_latest_gold_economics(client=_Client([completed, incomplete]))

    assert packet["snapshot_id"] == completed["snapshot_id"]
    assert packet["period"] == "2026-Q3"
