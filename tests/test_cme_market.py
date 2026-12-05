from src.cme_market import fetch_cme_gold_snapshot


CME_FIXTURE = """
<table>
<tr><th>Month</th><th>Options</th><th>Chart</th><th>Last</th><th>Change</th><th>PriorSettle</th><th>Open</th><th>High</th><th>Low</th><th>Volume</th><th>Updated</th></tr>
<tr><td>DEC 2026GCZ6</td><td></td><td></td><td>3791.8</td><td>+48.0 (+1.28%)</td><td>-</td><td>3729.6</td><td>3791.8</td><td>3635.2</td><td>283</td><td>16:39:18 CT 04 Dec 2026</td></tr>
<tr><td>FEB 2027GCG7</td><td></td><td></td><td>3820.1</td><td>+49.2 (+1.30%)</td><td>-</td><td>3759.1</td><td>3821.8</td><td>3653.6</td><td>191479</td><td>16:40:16 CT 04 Dec 2026</td></tr>
<tr><td>APR 2027GCJ7</td><td></td><td></td><td>3851.5</td><td>+49.4 (+1.30%)</td><td>-</td><td>3790.3</td><td>3852.2</td><td>3684.2</td><td>9105</td><td>16:39:43 CT 04 Dec 2026</td></tr>
</table>
<div>Gold CVOL Index</div>
<div>Cvol:29.0932</div>
<div>Change:+1.5326</div>
Last Updated 04 Dec 2026 03:44:45 PM CT
"""

class Response:
    text = CME_FIXTURE
    def raise_for_status(self):
        return None

def test_cme_parser_extracts_liquidity_roll_and_curve_and_cvol():
    data=fetch_cme_gold_snapshot(fetcher=lambda *args, **kwargs: Response(), observed_price=3819.0)
    assert data["nearest_contract"]["symbol"] == "GCZ6"
    assert data["dominant_contract"]["symbol"] == "GCG7"
    assert data["dominant_contract"]["volume"] == 191479
    assert data["curve_regime"] == "CONTANGO"
    assert data["curve_delta"] == 31.4
    assert data["cvol"] == 29.0932
    assert data["cvol_change"] == 1.5326
    assert data["rollover_ratio"] < 0.01
    assert data["anchor_diff"] == 1.1
    assert data["price_vol_regime"] == "UP_PRICE_UP"

def test_cme_parser_fails_closed_on_missing_rows():
    class BadResponse:
        text = "<html>no gold table</html>"
        def raise_for_status(self): return None
    try:
        fetch_cme_gold_snapshot(fetcher=lambda *args, **kwargs: BadResponse())
    except ValueError as exc:
        assert str(exc) == "CME_PAGE_TOO_SHORT"
    else:
        raise AssertionError("expected CME page validation failure")
