from src.cme_products import get_cme_product, normalize_cme_product_symbol
from src.cme_market import fetch_cme_product_snapshot
from src.cme_volume_oi import fetch_cme_product_volume_oi


QUOTE_FIXTURES = {
    "SI": """
    <table>
    <tr><th>Month</th><th>Options</th><th>Chart</th><th>Last</th><th>Change</th><th>PriorSettle</th><th>Open</th><th>High</th><th>Low</th><th>Volume</th><th>Updated</th></tr>
    <tr><td>DEC 2026SIZ6</td><td></td><td></td><td>72.10</td><td>+1.00 (+1.40%)</td><td>-</td><td>71.10</td><td>72.20</td><td>70.90</td><td>100</td><td>09:00:00 CT 26 Dec 2026</td></tr>
    <tr><td>MAR 2027SIH7</td><td></td><td></td><td>73.10</td><td>+1.10 (+1.50%)</td><td>-</td><td>72.00</td><td>73.20</td><td>71.80</td><td>12000</td><td>09:00:00 CT 26 Dec 2026</td></tr>
    <tr><td>MAY 2027SIK7</td><td></td><td></td><td>74.00</td><td>+1.00 (+1.40%)</td><td>-</td><td>73.00</td><td>74.10</td><td>72.80</td><td>3000</td><td>09:00:00 CT 26 Dec 2026</td></tr>
    </table>
    <div>Silver CVOL Index</div><div>Cvol:45.50</div><div>Change:+0.50</div>
    """,
    "CL": """
    <table>
    <tr><th>Month</th><th>Options</th><th>Chart</th><th>Last</th><th>Change</th><th>PriorSettle</th><th>Open</th><th>High</th><th>Low</th><th>Volume</th><th>Updated</th></tr>
    <tr><td>JAN 2027CLF7</td><td></td><td></td><td>58.10</td><td>+0.50 (+0.90%)</td><td>-</td><td>57.60</td><td>58.20</td><td>57.50</td><td>1000</td><td>09:00:00 CT 26 Dec 2026</td></tr>
    <tr><td>FEB 2027CLG7</td><td></td><td></td><td>58.80</td><td>+0.70 (+1.20%)</td><td>-</td><td>58.10</td><td>58.90</td><td>58.00</td><td>12000</td><td>09:00:00 CT 26 Dec 2026</td></tr>
    <tr><td>MAR 2027CLH7</td><td></td><td></td><td>59.20</td><td>+0.40 (+0.70%)</td><td>-</td><td>58.80</td><td>59.30</td><td>58.70</td><td>4000</td><td>09:00:00 CT 26 Dec 2026</td></tr>
    </table>
    <div>WTI CVOL Index</div><div>Cvol:38.20</div><div>Change:-0.20</div>
    """,
}


class Response:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        return None


def test_xag_and_oil_aliases_resolve_to_exchange_contracts():
    assert normalize_cme_product_symbol("XAG") == "SI"
    assert normalize_cme_product_symbol("XAGUSD") == "SI"
    assert normalize_cme_product_symbol("OIL") == "CL"
    assert normalize_cme_product_symbol("WTI") == "CL"
    assert get_cme_product("XAG")["exchange"] == "COMEX"
    assert get_cme_product("OIL")["exchange"] == "NYMEX"


def test_cme_quotes_fetch_silver_by_si_contract_code_and_url():
    seen = {}

    def fetcher(url, **kwargs):
        seen["url"] = url
        return Response(QUOTE_FIXTURES["SI"])

    data = fetch_cme_product_snapshot("XAG", fetcher=fetcher)

    assert seen["url"] == get_cme_product("SI")["quote_url"]
    assert data["product_symbol"] == "SI"
    assert data["product_name"] == "Silver"
    assert data["nearest_contract"]["symbol"] == "SIZ6"
    assert data["dominant_contract"]["symbol"] == "SIH7"
    assert data["dominant_contract"]["volume"] == 12000
    assert data["curve_regime"] == "CONTANGO"
    assert data["role"] == "SUPPLEMENTAL_CME_CROSS_ASSET_REFERENCE"
    assert data["market_data_delay"] == "DELAYED_AT_LEAST_10_MINUTES"


def test_cme_quotes_fetch_wti_by_cl_contract_code_and_url():
    seen = {}

    def fetcher(url, **kwargs):
        seen["url"] = url
        return Response(QUOTE_FIXTURES["CL"])

    data = fetch_cme_product_snapshot("OIL", fetcher=fetcher)

    assert seen["url"] == get_cme_product("CL")["quote_url"]
    assert data["product_symbol"] == "CL"
    assert data["product_name"] == "WTI Crude Oil"
    assert data["exchange"] == "NYMEX"
    assert data["nearest_contract"]["symbol"] == "CLF7"
    assert data["dominant_contract"]["symbol"] == "CLG7"
    assert data["curve_regime"] == "CONTANGO"
    assert data["price_unit"] == "USD per barrel"


VOLUME_OI_FIXTURE = """
<div>Silver Futures - Volume & Open Interest</div>
<div>Final Data</div>
<div>Trade Date</div><div>Thursday, 24 Dec 2026</div>
<table>
<tr><th>Month</th><th>Volume</th><th>Deliveries</th><th>Open Interest</th></tr>
<tr><td>Month</td><td>Volume</td><td>Deliveries</td><td>Open Interest</td></tr>
<tr><td>JAN 2027</td><td>1,000</td><td>0</td><td>0</td><td>1,000</td><td>0</td><td>0</td><td>0</td><td>0</td><td>500</td><td>10,000</td><td>+100</td></tr>
<tr><td>MAR 2027</td><td>12,000</td><td>0</td><td>100</td><td>12,100</td><td>0</td><td>100</td><td>0</td><td>0</td><td>0</td><td>80,000</td><td>+500</td></tr>
</table>
Totals Globex Open Outcry PNT/ClearPort Total Volume Block Trades EFP EFR TAS Deliveries At Close Change
13,000 0 100 13,100 0 100 0 0 0 90,000 600
Last Updated 25 Dec 2026 10:00:00 AM CT
"""


def test_cme_volume_oi_fetch_supports_silver_and_oil_urls():
    seen = []

    def fetcher(url, **kwargs):
        seen.append(url)
        return Response(VOLUME_OI_FIXTURE)

    silver = fetch_cme_product_volume_oi("SI", fetcher=fetcher)
    oil = fetch_cme_product_volume_oi("CL", fetcher=fetcher)

    assert seen == [
        get_cme_product("SI")["volume_oi_url"],
        get_cme_product("CL")["volume_oi_url"],
    ]
    assert silver["product_symbol"] == "SI"
    assert silver["data_status"] == "FINAL"
    assert silver["trade_date"] == "Thursday, 24 Dec 2026"
    assert silver["total_volume"] == 13_100
    assert silver["total_open_interest"] == 90_000
    assert oil["product_symbol"] == "CL"
    assert oil["dominant_contract"]["month"] == "MAR 2027"
