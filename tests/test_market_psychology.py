from src.market_psychology import build_market_psychology


def _fixture():
    return {
        "cfd_price": 3760.0,
        "future_price": 3780.0,
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {"bar_time": f"2026-12-07T00:{i:02d}:00Z", "open": 3720+i, "high": 3725+i, "low": 3718+i, "close": 3723+i}
                    for i in range(0, 120, 5)
                ],
                "m15": [
                    {"bar_time": f"2026-12-07T00:{i:02d}:00Z", "open": 3720+i, "high": 3728+i, "low": 3718+i, "close": 3724+i}
                    for i in range(0, 120, 15)
                ],
            },
            "m5": {"bos": "bullish_bos", "sweep": "none", "choch": "none"},
            "m15": {"bos": "bullish_bos", "sweep": "none", "choch": "none"},
        },
        "raw_series": {
            "market_state": {
                "gamma": {"net_gex": -1000000, "call_wall": 3755, "put_wall": 3710, "gamma_flip": 3730}
            },
            "strike_rows": [
                {"strike": 3755, "oiCall": 10000, "oi_delta_call": 750},
                {"strike": 3710, "oiPut": 8000, "oi_delta_put": 500},
            ],
        },
    }


def test_psychology_emits_positioning_and_squeeze_evidence():
    out = build_market_psychology(_fixture())
    assert out["version"] == "market-psychology-v2"
    assert out["positioning_events"]
    assert out["dealer"]["regime"] == "NEGATIVE_GAMMA"
    assert out["squeeze"]["score"] >= 3


def test_psychology_does_not_claim_hidden_intent():
    out = build_market_psychology(_fixture())
    limitations = " ".join(out["players"]["call"]["limitations"])
    assert "OI change alone" in limitations
    assert "customer identity" in " ".join(out["evidence_contract"]["not_observable"])


def test_psychology_tracks_wall_migration_and_outcomes():
    payload = _fixture()
    payload["observed_at"] = "2026-12-07T02:00:00Z"
    payload["raw_series"]["market_state"]["gamma"]["call_wall"] = 3758.0
    previous = {
        "captured_at": "2026-12-07T01:00:00Z",
        "future_price": 3780.0,
        "raw_series": {
            "market_state": {
                "gamma": {
                    "call_wall": 3755.0,
                    "put_wall": 3710.0,
                    "gamma_flip": 3730.0,
                }
            }
        },
    }
    out = build_market_psychology(payload, {"hour_ago": previous})
    assert out["wall_migration"]["call_wall"]["status"] == "MOVED"
    assert out["wall_migration"]["call_wall"]["change"] == 3.0
    assert "outcome_m5_15m" in out["wall_events"][0] or "outcome_m15_15m" in out["wall_events"][0]


def test_rejected_wall_measures_outcome_in_reversal_direction():
    from src.market_psychology import _attach_wall_outcomes

    parsed = {
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {"bar_time": "2026-12-07T01:00:00Z", "open": 100, "high": 105, "low": 99, "close": 100},
                    {"bar_time": "2026-12-07T01:05:00Z", "open": 100, "high": 102, "low": 95, "close": 96},
                    {"bar_time": "2026-12-07T01:10:00Z", "open": 96, "high": 98, "low": 90, "close": 91},
                    {"bar_time": "2026-12-07T01:15:00Z", "open": 91, "high": 94, "low": 88, "close": 89},
                ],
                "m15": [],
            }
        }
    }
    events = [{
        "wall": "CALL WALL",
        "reaction": "REJECT_UP",
        "level": 100,
        "time": "2026-12-07T01:00:00Z",
        "close": 100,
    }]
    out = _attach_wall_outcomes(parsed, events)
    outcome = out[0]["outcome_m5_15m"]
    assert outcome["metrics"]["direction"] == "DOWN"
    assert outcome["outcome_state"] == "FAVORABLE"
