from src.cme_volume_oi import fetch_cme_gold_volume_oi


FIXTURE = """
<div>Gold Futures - Volume & Open Interest</div>
<div>Preliminary Data</div>
<div>Trade Date</div><div>Friday, 04 Dec 2026</div>
<table>
<tr><th>Month</th><th>Volume</th><th>Deliveries</th><th>Open Interest</th></tr>
<tr><td>Month</td><td>Volume</td><td>Deliveries</td><td>Open Interest</td></tr>
<tr><td>DEC 2026</td><td>283</td><td>0</td><td>0</td><td>283</td><td>0</td><td>0</td><td>0</td><td>0</td><td>163</td><td>356</td><td>-76</td></tr>
<tr><td>FEB 2027</td><td>194,958</td><td>0</td><td>1,140</td><td>196,098</td><td>640</td><td>500</td><td>0</td><td>743</td><td>0</td><td>261,492</td><td>+754</td></tr>
<tr><td>APR 2027</td><td>9,348</td><td>0</td><td>50</td><td>9,398</td><td>50</td><td>0</td><td>0</td><td>215</td><td>0</td><td>35,299</td><td>-310</td></tr>
</table>
Totals Globex Open Outcry PNT/ClearPort Total Volume Block Trades EFP EFR TAS Deliveries At Close Change
211,204 0 1,394 212,598 894 500 0 1,044 163 350,955 599
Last Updated 05 Dec 2026 12:20:08 AM CT
"""

class Response:
    text = FIXTURE
    def raise_for_status(self):
        return None


def test_cme_volume_oi_extracts_dominant_month_and_participation():
    data = fetch_cme_gold_volume_oi(fetcher=lambda *args, **kwargs: Response())
    assert data["data_status"] == "PRELIMINARY"
    assert data["trade_date"] == "Friday, 04 Dec 2026"
    assert data["total_volume"] == 212598
    assert data["total_open_interest"] == 350955
    assert data["total_open_interest_change"] == 599
    assert data["dominant_contract"]["month"] == "FEB 2027"
    assert data["dominant_contract"]["open_interest"] == 261492
    assert data["dominant_contract"]["oi_change"] == 754
    assert 0.74 < data["dominant_oi_share"] < 0.75
    assert data["participation_regime"] == "O_ACTIVE_INCREASE"
    assert data["derived"]["volume_oi_ratio"] > 0.6
    assert data["derived"]["oi_change_pct"] > 0
    assert data["derived"]["dominant_oi_change_pct"] > 0
    assert data["derived"]["rollover_pressure"] == "ROLLING"


def test_cme_volume_oi_fails_closed_on_missing_rows():
    class BadResponse:
        text = "<html>no table</html>"
        def raise_for_status(self): return None

    try:
        fetch_cme_gold_volume_oi(fetcher=lambda *args, **kwargs: BadResponse())
    except ValueError as exc:
        assert str(exc) == "CME_VOLUME_OI_PAGE_TOO_SHORT"
    else:
        raise AssertionError("expected CME volume/OI validation failure")
