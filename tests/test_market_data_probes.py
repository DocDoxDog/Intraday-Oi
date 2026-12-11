from __future__ import annotations

import pytest

from src.cftc_cot import COT_FIELDS, fetch_cot_rows
from src.cme_datamine import CMEDataMineClient


class FakeResponse:
    def __init__(self, payload=None, *, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.closed = False

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload

    def close(self):
        self.closed = True


class FakeDataMineSession:
    def __init__(self):
        self.calls = []
        self.header_response = FakeResponse(
            status_code=200,
            headers={
                "content-type": "text/csv",
                "content-length": "0",
                "content-disposition": "attachment; filename=gold.csv.gz",
                "x-etag": "etag-1",
                "x-request-id": "request-1",
            },
        )

    def post(self, url, **kwargs):
        self.calls.append(("post", url, kwargs))
        return FakeResponse({"access_token": "test-token", "expires_in": 1800})

    def get(self, url, **kwargs):
        self.calls.append(("get", url, kwargs))
        if "list_entitlements_files" in url:
            return FakeResponse({
                "data": [{
                    "category_code": "EOD",
                    "exchange_code": "XCEC",
                    "product_code": "GC",
                    "dataset_code": "EOD_XCEC_GC_FUT_0",
                    "dataset_name": "Gold Futures",
                    "foi_indicator": "FUT",
                    "period_date": "20261204",
                    "files": [{
                        "file_id": "20261204-EOD_XCEC_GC_FUT_0_ETH_F",
                        "file_name": "gold.csv.gz",
                        "size": 1024,
                    }],
                }],
                "paging": {"next": "", "previous": ""},
            })
        return self.header_response


def test_datamine_uses_oauth_and_only_checks_entitled_file_headers():
    session = FakeDataMineSession()
    client = CMEDataMineClient("id", "password", session=session)

    files = client.list_entitled_files(category_code="EOD", product_code="GC", limit=1)
    assert files[0]["dataset_code"] == "EOD_XCEC_GC_FUT_0"
    assert files[0]["file_id"].endswith("_F")
    post = next(call for call in session.calls if call[0] == "post")
    assert post[2]["data"] == {"grant_type": "client_credentials"}
    assert post[2]["auth"] == ("id", "password")
    list_call = next(call for call in session.calls if call[0] == "get")
    assert list_call[2]["params"]["product_code"] == "GC"
    assert list_call[2]["headers"]["Authorization"] == "Bearer test-token"

    headers = client.check_download_headers(files[0]["file_id"])
    assert headers["content_type"] == "text/csv"
    download_call = [call for call in session.calls if "download" in call[1]][0]
    assert download_call[2]["params"]["headers_only"] == "TRUE"
    assert download_call[2]["stream"] is True
    assert session.header_response.closed is True


def test_datamine_rejects_file_ids_not_returned_by_entitlement_list():
    client = CMEDataMineClient("id", "password", session=FakeDataMineSession())
    with pytest.raises(ValueError, match="returned by this client's List API"):
        client.check_download_headers("made-up-file-id")


def test_datamine_limits_and_missing_credentials_are_fail_closed(monkeypatch):
    client = CMEDataMineClient("", "", session=FakeDataMineSession())
    with pytest.raises(Exception, match="CME_DATAMINE_CREDENTIALS_MISSING"):
        client.list_entitled_files(limit=1)
    with pytest.raises(ValueError, match="limit must be between"):
        client.list_entitled_files(limit=1001)


def test_cftc_query_selects_schema_fields_and_bounds_gold_results():
    recorded = {}
    payload = [{
        "market_and_exchange_names": "GOLD - COMMODITY EXCHANGE INC.",
        "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
        "open_interest_all": "511186",
        "m_money_positions_long_all": "121284",
        "m_money_positions_short_all": "28722",
    }]

    class CFTCSession:
        def get(self, url, **kwargs):
            recorded["url"] = url
            recorded.update(kwargs)
            return FakeResponse(payload)

    rows = fetch_cot_rows(market_contains="GOLD - COMMODITY EXCHANGE INC.", limit=2, session=CFTCSession())
    assert rows == payload
    assert recorded["url"].endswith("/resource/kh3c-gbw2.json")
    assert recorded["params"]["$limit"] == "2"
    assert "contract_market_name = 'GOLD - COMMODITY EXCHANGE INC.'" == recorded["params"]["$where"]
    assert set(COT_FIELDS).issubset(set(recorded["params"]["$select"].split(",")))
    assert recorded["params"]["$order"] == "report_date_as_yyyy_mm_dd DESC"


def test_cftc_query_rejects_injection_and_unbounded_limits():
    with pytest.raises(ValueError, match="market_contains"):
        fetch_cot_rows(market_contains="GOLD%' OR 1=1 --")
    with pytest.raises(ValueError, match="limit must be between"):
        fetch_cot_rows(limit=101)
