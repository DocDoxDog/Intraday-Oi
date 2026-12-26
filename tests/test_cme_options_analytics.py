from __future__ import annotations

import requests

from src.cme_options_analytics import (
    CmeOptionsAnalyticsClient,
    fetch_cme_options_analytics,
    normalize_cme_options_analytics,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"HTTP {self.status_code}",
                response=self,
            )

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, *, products=None, latest=None, status_code=200):
        self.products = products or {}
        self.latest = latest or {}
        self.status_code = status_code
        self.posts = []
        self.gets = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return FakeResponse({"access_token": "test-token", "expires_in": 1800})

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs))
        if url.endswith("/products"):
            return FakeResponse(self.products, self.status_code)
        if url.endswith("/latest"):
            return FakeResponse(self.latest, self.status_code)
        raise AssertionError(f"Unexpected endpoint: {url}")


def _latest_fixture():
    return {
        "businessDt": "2026-12-24",
        "transactTime": "2026-12-26T08:55:00Z",
        "assetClass": "METALS",
        "instrument": [
            {
                "exchMic": "XCME",
                "prodCode": "SI",
                "sym": "SI",
                "undlyProdCode": "SI",
                "undlySym": "SIH7",
                "undlyPx": 72.3,
                "exerStyle": "AMERICAN",
                "dte": 82.5,
                "values": [
                    {
                        "globexSym": "SIH7 C 72000",
                        "strikePx": 72.0,
                        "putCallInd": "C",
                        "optStat": "ATM",
                        "moneyness": 0.4,
                        "impliedVol": 0.29,
                        "impliedVolBid": 0.28,
                        "impliedVolAsk": 0.30,
                        "theoPx": 4.2,
                        "delta": 0.52,
                        "gamma": 0.03,
                        "theta": -0.02,
                        "vega": 0.04,
                        "rho": 0.01,
                    },
                    {
                        "globexSym": "SIH7 P 72000",
                        "strikePx": 72.0,
                        "putCallInd": "P",
                        "optStat": "ATM",
                        "moneyness": -0.4,
                        "impliedVol": 0.31,
                        "impliedVolBid": None,
                        "impliedVolAsk": None,
                        "theoPx": 4.4,
                        "delta": -0.48,
                        "gamma": 0.03,
                        "theta": -0.02,
                        "vega": 0.04,
                        "rho": -0.01,
                    },
                ],
            },
            {
                "exchMic": "XNYM",
                "prodCode": "CL",
                "sym": "CL",
                "undlyProdCode": "CL",
                "undlySym": "CLG7",
                "undlyPx": 59.5,
                "exerStyle": "AMERICAN",
                "dte": 40.0,
                "values": [
                    {
                        "globexSym": "CLG7 C 6000",
                        "strikePx": 60.0,
                        "putCallInd": "C",
                        "optStat": "OTM",
                        "moneyness": 0.8,
                        "impliedVol": 0.34,
                        "impliedVolBid": 0.33,
                        "impliedVolAsk": 0.35,
                        "theoPx": 2.1,
                        "delta": 0.42,
                        "gamma": 0.06,
                        "theta": -0.05,
                        "vega": 0.03,
                        "rho": 0.02,
                    },
                ],
            },
            {
                "exchMic": "XCME",
                "prodCode": "GC",
                "undlyProdCode": "GC",
                "undlySym": "GCZ6",
                "undlyPx": 4300.0,
                "values": [
                    {"globexSym": "GCZ6 C 4300", "strikePx": 4300, "putCallInd": "C"}
                ],
            },
        ],
    }


def test_missing_credentials_fail_closed_without_network_calls():
    session = FakeSession()

    result = fetch_cme_options_analytics(api_id="", api_password="", session=session)

    assert result["status"] == "CONFIG_MISSING"
    assert result["products"]["SI"]["status"] == "CONFIG_MISSING"
    assert result["products"]["CL"]["status"] == "CONFIG_MISSING"
    assert session.posts == []
    assert session.gets == []


def test_oauth_client_uses_client_credentials_and_caches_token():
    session = FakeSession()
    client = CmeOptionsAnalyticsClient(
        api_id="api-id",
        api_password="api-password",
        session=session,
        clock=lambda: 1000.0,
    )

    client.get_json("products", {"undlyProductCodes": "SI,CL"})
    client.get_json("latest", {"undlyProductCodes": "SI,CL"})

    assert len(session.posts) == 1
    url, kwargs = session.posts[0]
    assert url == "https://auth.cmegroup.com/as/token.oauth2"
    assert kwargs["data"] == {"grant_type": "client_credentials"}
    assert kwargs["auth"] == ("api-id", "api-password")
    assert all(
        call[1]["headers"]["Authorization"] == "Bearer test-token"
        for call in session.gets
    )


def test_normalizer_separates_si_and_cl_and_uses_cme_business_date():
    normalized = normalize_cme_options_analytics([_latest_fixture()])

    silver = normalized["SI"]
    oil = normalized["CL"]

    assert silver["status"] == "OK"
    assert silver["business_date"] == "2026-12-24"
    assert silver["source_timestamp"] == "2026-12-26T08:55:00+00:00"
    assert silver["timestamp_status"] == "VERIFIED"
    assert silver["contract_count"] == 1
    assert silver["option_row_count"] == 2
    assert silver["two_sided_row_count"] == 1
    assert silver["rows"][0]["underlying_price"] == 72.3
    assert silver["rows"][0]["delta"] == 0.52
    assert silver["rows"][0]["put_call"] == "C"

    assert oil["status"] == "OK"
    assert oil["option_row_count"] == 1
    assert oil["rows"][0]["underlying_symbol"] == "CLG7"
    assert oil["rows"][0]["exchange"] == "XNYM"
    assert oil["rows"][0]["implied_vol"] == 0.34


def test_live_fetch_queries_entitlement_and_latest_for_si_and_cl():
    session = FakeSession(
        products={
            "assetClass": "METALS",
            "exchMic": "XCME",
            "prodCode": [{"sym": "SI"}],
        },
        latest=_latest_fixture(),
    )

    result = fetch_cme_options_analytics(
        api_id="id",
        api_password="password",
        session=session,
    )

    assert result["status"] == "OK"
    assert result["products"]["SI"]["entitlement_status"] == "CONFIRMED_BY_DATA"
    assert result["products"]["CL"]["entitlement_status"] == "CONFIRMED_BY_DATA"
    assert result["products"]["SI"]["option_row_count"] == 2
    assert result["products"]["CL"]["option_row_count"] == 1
    assert len(session.posts) == 1
    assert [url.rsplit("/", 1)[-1] for url, _ in session.gets] == [
        "products",
        "latest",
    ]
    assert all(
        kwargs["params"]["undlyProductCodes"] == "SI,CL"
        for _, kwargs in session.gets
    )
    assert result["data_limitations"] == [
        "OPTIONS_GREEKS_AND_IV_ONLY",
        "NO_OPTIONS_OPEN_INTEREST",
        "NO_OPTIONS_VOLUME",
        "NO_OPTIONS_SETTLEMENT",
    ]


def test_transact_time_without_timezone_is_not_verified():
    payload = _latest_fixture()
    payload["transactTime"] = "2026-12-26T08:55:00"
    normalized = normalize_cme_options_analytics([payload])

    assert normalized["SI"]["timestamp_status"] == "DATE_ONLY"
    assert normalized["SI"]["source_timestamp"] is None
    assert normalized["SI"]["business_date"] == "2026-12-24"


def test_cme_401_is_reported_as_auth_or_entitlement_failure():
    session = FakeSession(status_code=401)

    result = fetch_cme_options_analytics(
        api_id="id",
        api_password="password",
        session=session,
    )

    assert result["status"] == "API_NOT_ENTITLED_OR_AUTH_FAILED"
    assert result["products"]["SI"]["status"] == "API_NOT_ENTITLED_OR_AUTH_FAILED"
    assert result["products"]["CL"]["status"] == "API_NOT_ENTITLED_OR_AUTH_FAILED"



def test_normalizer_caps_rows_and_marks_incomplete_product_as_partial():
    normalized = normalize_cme_options_analytics(
        [_latest_fixture()],
        max_rows_per_product=1,
    )

    assert normalized["SI"]["option_row_count"] == 1
    assert normalized["SI"]["rows_truncated"] is True
    assert normalized["SI"]["status"] == "PARTIAL"
    assert normalized["CL"]["option_row_count"] == 1
    assert normalized["CL"]["status"] == "OK"
