from datetime import datetime, timezone
import json

import pytest

from src.wgc_data_ingestion import (
    WGCIngestionError,
    build_latest_wgc_metrics_packet,
    fetch_wgc_quarterly_observations,
    parse_wgc_chart_payload,
)


def _payload():
    categories = ["Q2 '26", "Q3 '26"]
    return {
        "system": {"request_time": "2026-12-05 11:28:26"},
        "chartData": {
            "Demand_Quarterly": {
                "categories": categories,
                "series": [
                    {"name": "Central banks", "data": [296.305, 321.224]},
                    {"name": "Etfs", "data": [-47.3346, 211.168]},
                    {"name": "Jewellery consumption", "data": [280.544, 312.889]},
                    {"name": "Jewellery fabrication", "data": [311, 340.107]},
                    {"name": "Total bc", "data": [308.584, 267.827]},
                    {"name": "Technology", "data": [80.9275, 84.7712]},
                ],
            },
            "Supply_Quarterly": {
                "categories": categories,
                "series": [
                    {"name": "Mine production", "data": [951.281, 1070.87]},
                    {"name": "Net producer hedging", "data": [-18.5971, -16.7687]},
                    {"name": "Recycled gold", "data": [321.803, 314.461]},
                ],
            },
        }
    }


def _page():
    return """
    <html>
      <script type="application/ld+json">
        {"datePublished":"2026-11-03T08:00:00+00:00",
         "dateModified":"2026-11-04T08:00:00+00:00"}
      </script>
      <p>Data as of <span class="wgc-field wgc-field-publication-date">
        <time datetime="2026-09-30T12:00:00Z">30 September, 2026</time>
      </span></p>
      <div class="wgc-chart-container"
           data-chart-data-title="Supply and demand statistics"
           data-chart-data-endpoint="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44"></div>
    </html>
    """


class _Response:
    def __init__(self, text):
        self.content = text.encode("utf-8")
        self.encoding = "utf-8"

    def raise_for_status(self):
        return None


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return _Response(self.responses.pop(0))


def test_parse_wgc_quarterly_chart_maps_only_observed_series():
    rows = parse_wgc_chart_payload(
        _payload(),
        api_url="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
        page_published_at="2026-11-03",
        page_data_as_of="2026-09-30",
        retrieved_at=datetime(2026, 12, 12, tzinfo=timezone.utc),
    )

    assert len(rows) == 18
    assert {row["snapshot_observation_count"] for row in rows} == {18}
    assert len({row["snapshot_id"] for row in rows}) == 1
    q3 = {row["metric"]: row for row in rows if row["period"] == "2026-Q3"}
    assert q3["central_bank_net_purchases_tonnes"]["value"] == 321.224
    assert "estimated unreported activity" in q3["central_bank_net_purchases_tonnes"]["definition"]
    assert q3["central_bank_net_purchases_tonnes"]["data_coverage"] == "REPORTED_PLUS_ESTIMATED_UNREPORTED"
    assert q3["central_bank_net_purchases_tonnes"]["historical_methodology"] == "Metals Focus quarterly series"
    assert q3["gold_etf_demand_tonnes"]["value"] == 211.168
    assert "not USD fund flows" in q3["gold_etf_demand_tonnes"]["definition"]
    assert q3["jewellery_demand_tonnes"]["value"] == 340.107
    assert q3["jewellery_consumption_tonnes"]["value"] == 312.889
    assert q3["jewellery_demand_tonnes"]["data_coverage"] == "JEWELLERY_FABRICATION_DEMAND"
    assert q3["bar_coin_demand_tonnes"]["value"] == 267.827
    assert q3["mine_production_tonnes"]["value"] == 1070.87
    assert q3["producer_hedging_tonnes"]["value"] == -16.7687
    assert q3["recycling_tonnes"]["value"] == 314.461
    assert q3["mine_production_tonnes"]["as_of"] == "2026-09-30"
    assert q3["mine_production_tonnes"]["unit"] == "tonnes"


def test_wgc_fetch_discovers_public_endpoint_and_builds_latest_packet():
    session = _Session([_page(), json.dumps(_payload())])
    now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)

    result = fetch_wgc_quarterly_observations(session=session, now=now)
    packet = build_latest_wgc_metrics_packet(result)

    assert session.urls == [
        "https://www.gold.org/goldhub/data/gold-demand-by-country",
        "https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
    ]
    assert result["latest_period"] == "2026-Q3"
    assert result["snapshot_id"] == packet["snapshot_id"]
    assert result["observation_count"] == 18
    assert result["published_at"] == "2026-11-03"
    assert result["page_modified_at"] == "2026-11-04"
    assert result["page_data_as_of"] == "2026-09-30"
    assert result["source_api_response_time"] == "2026-12-05 11:28:26"
    assert packet["period"] == "2026-Q3"
    assert packet["metrics"]["gold_etf_demand_tonnes"]["value"] == 211.168
    assert packet["source_api_response_time"] == "2026-12-05 11:28:26"
    assert packet["page_modified_at"] == "2026-11-04"
    assert "otc_investment_demand_tonnes" not in packet["metrics"]


def test_wgc_endpoint_discovery_rejects_untrusted_hosts():
    html = _page().replace(
        "https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
        "https://example.com/forged",
    )
    session = _Session([html])

    with pytest.raises(WGCIngestionError, match="host or scheme rejected"):
        fetch_wgc_quarterly_observations(session=session)


def test_wgc_schema_drift_and_series_length_mismatch_fail_closed():
    payload = _payload()
    payload["chartData"]["Demand_Quarterly"]["series"][0]["data"] = [100]

    with pytest.raises(WGCIngestionError, match="series length mismatch"):
        parse_wgc_chart_payload(
            payload,
            api_url="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
        )


def test_wgc_non_finite_values_are_not_ingested():
    payload = _payload()
    payload["chartData"]["Supply_Quarterly"]["series"][0]["data"] = [float("nan"), 910]

    rows = parse_wgc_chart_payload(
        payload,
        api_url="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
    )
    mine = [row for row in rows if row["metric"] == "mine_production_tonnes"]

    assert len(mine) == 1
    assert mine[0]["period"] == "2026-Q3"
    assert mine[0]["value"] == 910


def test_wgc_missing_required_series_fails_closed():
    payload = _payload()
    payload["chartData"]["Supply_Quarterly"]["series"] = [
        row for row in payload["chartData"]["Supply_Quarterly"]["series"]
        if row["name"] != "Recycled gold"
    ]

    with pytest.raises(WGCIngestionError, match="required WGC series missing"):
        parse_wgc_chart_payload(
            payload,
            api_url="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
        )


def test_wgc_latest_quarter_is_partial_when_one_latest_series_value_is_missing():
    payload = _payload()
    payload["chartData"]["Demand_Quarterly"]["series"][1]["data"][-1] = None
    session = _Session([_page(), json.dumps(payload)])

    result = fetch_wgc_quarterly_observations(
        session=session,
        now=datetime(2026, 12, 12, tzinfo=timezone.utc),
    )
    packet = build_latest_wgc_metrics_packet(result)

    assert result["status"] == "PARTIAL"
    assert result["missing_latest_metrics"] == ["gold_etf_demand_tonnes"]
    assert packet["status"] == "PARTIAL"
    assert "gold_etf_demand_tonnes" not in packet["metrics"]


def test_wgc_page_as_of_must_match_latest_chart_quarter():
    html = _page().replace("30 September, 2026", "30 June, 2026")
    session = _Session([html, json.dumps(_payload())])

    with pytest.raises(WGCIngestionError, match="does not match latest chart quarter"):
        fetch_wgc_quarterly_observations(
            session=session,
            now=datetime(2026, 12, 12, tzinfo=timezone.utc),
        )


def test_wgc_redirect_outside_official_hosts_is_rejected():
    class _RedirectResponse(_Response):
        def __init__(self, text):
            super().__init__(text)
            self.url = "https://attacker.example/redirected"

    class _RedirectSession:
        def get(self, url, **kwargs):
            return _RedirectResponse(_page())

    with pytest.raises(WGCIngestionError, match="redirected outside"):
        fetch_wgc_quarterly_observations(session=_RedirectSession())


def test_wgc_numeric_strings_with_thousands_separators_are_normalized():
    payload = _payload()
    payload["chartData"]["Supply_Quarterly"]["series"][0]["data"] = ["1,200", "1,250"]

    rows = parse_wgc_chart_payload(
        payload,
        api_url="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
    )
    mine = [row for row in rows if row["metric"] == "mine_production_tonnes"]

    assert [row["value"] for row in mine] == [1200, 1250]


def test_wgc_historical_methodology_changes_at_q1_2014_boundary():
    payload = _payload()
    for block in payload["chartData"].values():
        block["categories"] = ["Q4 '13", "Q1 '14"]
        for series in block["series"]:
            series["data"] = [1, 2]

    rows = parse_wgc_chart_payload(
        payload,
        api_url="https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
    )
    mine = [row for row in rows if row["metric"] == "mine_production_tonnes"]

    assert mine[0]["historical_methodology"].startswith("WGC historical synthesis")
    assert mine[1]["historical_methodology"] == "Metals Focus quarterly series"
