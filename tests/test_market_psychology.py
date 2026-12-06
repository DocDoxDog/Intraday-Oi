from src.market_psychology import build_market_psychology


def _bars(start=3900):
    return [
        {"open": start + i, "high": start + i + 3, "low": start + i - 2, "close": start + i + 1}
        for i in range(24)
    ] + [
        {"open": 3920, "high": 3940, "low": 3918, "close": 3935},
    ]


def test_psychology_distinguishes_positive_and_negative_gamma():
    base = {
        "cfd_price": 3935,
        "future_price": 3955,
        "technical_context": {
            "ohlcv": {"m5": _bars(), "m15": _bars(), "h1": _bars()},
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
    assert result["players"][0]["counter_game"]


def test_price_journey_detects_wall_acceptance_and_path():
    result = build_market_psychology({
        "cfd_price": 3940,
        "technical_context": {
            "ohlcv": {"m5": _bars(), "m15": [], "h1": []},
            "m5": {"bos": "bullish_bos"},
            "m15": {},
            "h1": {},
        },
        "raw_series": {
            "gex": {"net_gex": -100, "call_wall": 3920, "put_wall": 3880},
        },
    })
    journey = result["price_journey"]
    assert journey["status"] == "AVAILABLE"
    assert journey["origin"] < journey["current"]
    assert "CALL_WALL_ACCEPTED_OR_BROKEN" in journey["wall_interactions"]


def test_oi_change_does_not_claim_directional_intent():
    result = build_market_psychology({
        "cfd_price": 3900,
        "raw_series": {"totals": {"oi_delta_call": 100}, "gex": {}},
    })
    assert "แยกไม่ได้" in result["players"][0]["hypothesis"]
    assert result["oi"]["limitation"]
