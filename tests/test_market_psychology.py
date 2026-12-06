from src.market_psychology import build_market_psychology


def test_psychology_distinguishes_positive_and_negative_gamma():
    base = {
        "cfd_price": 3900,
        "future_price": 3920,
        "technical_context": {
            "ohlcv": {
                "m5": [{"open": 1, "high": 2, "low": 0, "close": 1}] * 25,
                "m15": [{"open": 1, "high": 2, "low": 0, "close": 1}] * 25,
                "h1": [{"open": 1, "high": 2, "low": 0, "close": 1}] * 25,
            },
            "m5": {"trend": "bullish", "bos": "bullish_bos"},
            "m15": {"trend": "bullish", "bos": "bullish_bos"},
            "h1": {"trend": "bullish"},
        },
        "raw_series": {
            "gex": {"net_gex": -100, "call_wall": 3920, "put_wall": 3880, "gamma_flip": 3900},
            "totals": {"oi_delta_call": 100, "oi_delta_put": 20},
            "strike_rows": [
                {"strike": 3950, "oi_delta_call": 100},
                {"strike": 3850, "oi_delta_put": 20},
            ],
        },
    }
    result = build_market_psychology(base)
    assert result["dealer"]["regime"] == "NEGATIVE_GAMMA"
    assert result["squeeze"]["score"] >= 2
    assert result["players"][0]["role"] == "CALL_SIDE_PLAYERS"


def test_oi_change_does_not_claim_directional_intent():
    result = build_market_psychology({
        "cfd_price": 3900,
        "raw_series": {"totals": {"oi_delta_call": 100}, "gex": {}},
    })
    assert "แยกไม่ได้" in result["players"][0]["hypothesis"]
