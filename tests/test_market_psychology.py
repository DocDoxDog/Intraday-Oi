from src.market_psychology import build_market_psychology


def _bars():
    return [
        {"datetime": f"2026-12-06T00:{i:02d}:00Z", "open": 100 + i, "high": 102 + i, "low": 99 + i, "close": 101 + i}
        for i in range(20)
    ]


def test_market_psychology_finds_price_origin_and_call_interest():
    parsed = {
        "cfd_price": 120,
        "technical_context": {"ohlcv": {"m5": _bars()}},
        "raw_series": {
            "market_state": {
                "gamma": {
                    "put_wall": 105,
                    "call_wall": 118,
                    "net_gex": -10,
                }
            },
            "strike_rows": [
                {"strike": 125, "oiCall": 100, "oiPut": 20, "oiCallChange": 40},
                {"strike": 110, "oiCall": 30, "oiPut": 100, "oiPutChange": 25},
            ],
        },
    }
    result = build_market_psychology(parsed)
    assert result["status"] == "VALID"
    assert result["price_journey"]["direction"] == "UP"
    assert result["price_journey"]["origin"]["price"] == 99
    assert result["price_journey"]["wall_events"][0]["wall"] == "CALL_WALL"
    assert result["positioning"]["aggregate"]["call_add_above"] == 40
    assert any(x["read"] == "upside_interest_above_price" for x in result["positioning"]["hypotheses"])


def test_market_psychology_uses_previous_snapshot_when_explicit_change_missing():
    parsed = {
        "cfd_price": 105,
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {"open": 100, "high": 101, "low": 99, "close": 100},
                    {"open": 100, "high": 106, "low": 100, "close": 105},
                    {"open": 105, "high": 107, "low": 104, "close": 106},
                ]
            }
        },
        "raw_series": {
            "market_state": {"gamma": {"put_wall": 98, "call_wall": 110, "net_gex": -1}},
            "strike_rows": [{"strike": 110, "oiCall": 150, "oiPut": 10}],
        },
    }
    previous = {"raw_series": {"strike_rows": [{"strike": 110, "oiCall": 100, "oiPut": 10}]}}
    result = build_market_psychology(parsed, previous)
    assert result["positioning"]["top_changes"][0]["oi_delta"] == 50
    assert result["positioning"]["top_changes"][0]["zone"] == "ABOVE_PRICE"


def test_market_psychology_does_not_claim_dealer_identity():
    parsed = {
        "cfd_price": 100,
        "technical_context": {"ohlcv": {"m5": _bars()}},
        "raw_series": {"strike_rows": [{"strike": 105, "oiCall": 10, "oiCallChange": 5}]},
    }
    result = build_market_psychology(parsed)
    assert "Dealer inventory is not directly observable" in " ".join(
        result["positioning"]["limitations"]
    )


def test_market_psychology_builds_actor_map_and_squeeze_pressure():
    parsed = {
        "cfd_price": 125,
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {"datetime": f"2026-12-06T00:{i:02d}:00Z", "open": 100 + i, "high": 102 + i, "low": 99 + i, "close": 101 + i}
                    for i in range(20)
                ],
                "m15": [
                    {"datetime": f"2026-12-06T01:{i:02d}:00Z", "open": 100 + i, "high": 103 + i, "low": 99 + i, "close": 102 + i}
                    for i in range(6)
                ],
            }
        },
        "raw_series": {
            "market_state": {"gamma": {"put_wall": 105, "call_wall": 118, "net_gex": -10}},
            "strike_rows": [
                {"strike": 130, "oiCall": 100, "oiPut": 10, "oiCallChange": 80},
                {"strike": 110, "oiCall": 20, "oiPut": 100, "oiPutChange": 30},
            ],
            "cme_gold": {"cvol_change": 2.0, "dominant_contract": {"change": 10}},
            "cme_gold_volume_oi": {
                "total_open_interest_change": 1000,
                "derived": {"volume_oi_ratio": 0.8, "oi_change_pct": 0.02, "rollover_pressure": "ROLLING"},
            },
        },
    }
    result = build_market_psychology(parsed)
    assert result["actor_map"]["player_hypothesis"] == "UPSIDE_POSITIONING_PRESSURE"
    assert result["squeeze"]["label"] in {"ELEVATED", "HIGH_PRESSURE"}
    assert "wall-break" in result["squeeze"]["evidence"]
    assert result["reaction_matrix"]["regime"] in {"UNSTABLE_EXPANSION", "UPSIDE_VOL_POSITIONING", "CONTROLLED_TREND"}
    assert result["m15_journey"]["status"] == "VALID"
