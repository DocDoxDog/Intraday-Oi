from datetime import datetime, timedelta, timezone

import pytest

from src.market_psychology import build_market_psychology, _price_journey


def _stamp(minutes: int) -> str:
    return (datetime(2026, 12, 7, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def _fixture():
    return {
        "market_price": 3760.0,
        "cfd_price": 3760.0,
        "spot_price": 3760.0,
        "future_price": 3780.0,
        "basis_diff": 20.0,
        "price_conversion": {
            "basis_aligned": True,
            "source_age_seconds": 0,
            "basis_filter": {"outlier": False, "stale_futures": False},
        },
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {"bar_time": _stamp(i), "open": 3720+i, "high": 3725+i, "low": 3718+i, "close": 3723+i}
                    for i in range(0, 120, 5)
                ],
                "m15": [
                    {"bar_time": _stamp(i), "open": 3720+i, "high": 3728+i, "low": 3718+i, "close": 3724+i}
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
        "market_price": 100.0,
        "spot_price": 100.0,
        "cfd_price": 100.0,
        "price_conversion": {"basis_aligned": True, "source_age_seconds": 0, "basis_filter": {"outlier": False, "stale_futures": False}},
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


def test_positioning_intent_distinguishes_validated_call_build_and_two_sided_volatility():
    from src.market_psychology import _positioning_intent_hypotheses

    parsed = {
        "cfd_price": 3762.0,
        "future_price": 3782.0,
        "vol": 26.0,
        "raw_series": {
            "market_state": {
                "gamma": {
                    "net_gex": -2_000_000.0,
                    "call_wall": 3755.0,
                    "put_wall": 3710.0,
                },
                "volatility": {"iv": 26.0},
            }
        },
    }
    positioning = [
        {"side": "CALL", "strike": 3755.0, "delta_oi": 120.0, "near_wall": True, "distance_from_price": 7.0},
        {"side": "PUT", "strike": 3710.0, "delta_oi": 90.0, "near_wall": True, "distance_from_price": 52.0},
    ]
    wall_events = [
        {"wall": "CALL_WALL", "reaction": "ACCEPT_UP", "response_direction": "UP", "level": 3755.0},
        {"wall": "PUT_WALL", "reaction": "REJECT_DOWN", "response_direction": "UP", "level": 3710.0},
    ]
    history = {"hour_ago": {"future_price": 3750.0, "vol": 24.0}}
    journey = {
        "timeframes": {
            "m5": {"range_expansion": 1.7},
            "m15": {"range_expansion": 1.2},
        }
    }
    squeeze = {"status": "DEVELOPING", "direction": "UP"}

    out = _positioning_intent_hypotheses(
        parsed, history, positioning, wall_events, squeeze, journey
    )

    assert out["strongest"]["hypothesis"] in {
        "CALL_POSITIONING_VALIDATED",
        "UPSIDE_DEMAND_OR_HEDGE",
    }
    assert out["strongest"]["dealer_regime"] == "NEGATIVE_GAMMA"
    assert out["market_game"]["hypothesis"] == "TWO_SIDED_VOLATILITY_DEMAND"
    assert "our_action" in out["market_game"]
    assert out["interpretation_contract"]["what_we_cannot_say"]


def test_positioning_unwind_is_risk_reduction_not_an_automatic_reversal():
    from src.market_psychology import _positioning_intent_hypotheses

    parsed = {
        "cfd_price": 3790.0,
        "future_price": 3810.0,
        "vol": 20.0,
        "raw_series": {"market_state": {"gamma": {"net_gex": 5_000_000.0}}},
    }
    history = {"hour_ago": {"future_price": 3770.0, "vol": 21.0}}
    positioning = [
        {"side": "PUT", "strike": 3780.0, "delta_oi": -150.0, "near_wall": False},
    ]
    wall_events = []
    journey = {"timeframes": {}}
    squeeze = {"status": "NOT_CONFIRMED", "direction": "MIXED"}

    out = _positioning_intent_hypotheses(
        parsed, history, positioning, wall_events, squeeze, journey
    )
    h = out["strongest"]
    assert h["hypothesis"] == "PUT_RISK_REDUCTION"
    assert "ไม่" in h["our_action"]
    assert h["player_intent"] == "UNKNOWN"


def test_wall_events_use_only_m15_structure_stream():
    payload = _fixture()
    payload["technical_context"]["ohlcv"]["m5"] = [
        {"bar_time": "2026-12-07T00:10:00Z", "open": 3800, "high": 3805, "low": 3798, "close": 3804},
    ]
    out = build_market_psychology(payload)
    assert out["wall_events"]
    assert all(event["time"] in {row["bar_time"] for row in payload["technical_context"]["ohlcv"]["m15"]}
               for event in out["wall_events"])


def test_range_expansion_threshold_does_not_treat_any_nonzero_value_as_expansion():
    payload = _fixture()
    payload["technical_context"]["ohlcv"]["m5"] = [
        {"bar_time": f"2026-12-07T00:{i:02d}:00Z", "open": 100, "high": 101.1, "low": 100, "close": 101}
        for i in range(0, 120, 5)
    ]
    payload["technical_context"]["ohlcv"]["m15"] = [
        {"bar_time": f"2026-12-07T00:{i:02d}:00Z", "open": 100, "high": 101.1, "low": 100, "close": 101}
        for i in range(0, 120, 15)
    ]
    payload["raw_series"]["market_state"]["gamma"]["net_gex"] = 1000000
    payload["technical_context"]["m5"]["bos"] = "none"
    payload["technical_context"]["m15"]["bos"] = "none"
    out = build_market_psychology(payload)
    assert out["positioning_intent"]["market_game"]["hypothesis"] != "TWO_SIDED_VOLATILITY_DEMAND"


def test_stale_wall_rejection_is_not_used_as_current_positioning_evidence():
    payload = _fixture()
    out = build_market_psychology(payload)

    assert out["wall_events"]
    assert out["fresh_wall_events"] == []
    assert out["players"]["call"]["wall_reaction"] == {}
    assert out["state"] != "FAILED_BREAKOUT"


def test_zero_net_gex_is_neutral_not_negative_gamma():
    payload = _fixture()
    payload["raw_series"]["market_state"]["gamma"]["net_gex"] = 0

    out = build_market_psychology(payload)

    assert out["dealer"]["regime"] == "NEAR_ZERO_GAMMA"
    assert out["positioning_intent"]["strongest"]["dealer_regime"] == "NEAR_ZERO_GAMMA"


def test_unaligned_options_walls_are_not_overlaid_on_twelve_data_spot():
    payload = _fixture()
    payload["price_conversion"]["basis_aligned"] = False
    payload["price_conversion"]["basis_filter"]["outlier"] = True
    out = build_market_psychology(payload)
    assert out["walls"] == {"call_wall": None, "put_wall": None, "gamma_flip": None}
    assert out["wall_events"] == []
    assert out["options_wall_reference"]["used_for_spot_interaction"] is False


def test_wall_interactions_require_and_apply_spot_to_cfd_basis_alignment():
    from src.market_psychology import _bars_in_cfd_basis

    payload = _fixture()
    payload["cfd_price"] = 3762.0
    payload["spot_price"] = 3760.0
    bars = _bars_in_cfd_basis(payload, "m15")
    assert bars
    assert bars[-1]["close"] == pytest.approx(3724.0 + 105.0 + 2.0)
    assert bars[-1]["price_basis"] == "CFD_EQUIVALENT_FROM_XAUUSD_SPOT"

    payload.pop("spot_price")
    assert _bars_in_cfd_basis(payload, "m15") == []


def test_wall_interactions_fail_closed_on_stale_or_outlier_basis():
    from src.market_psychology import build_market_psychology

    payload = _fixture()
    payload["observed_at"] = "2026-12-07T02:00:00Z"
    payload["price_conversion"]["basis_filter"]["outlier"] = True
    out = build_market_psychology(payload)
    assert out["wall_events"] == []
    assert out["fresh_wall_events"] == []


def test_price_journey_builds_closed_m1_windows_without_lookahead():
    payload = _fixture()
    base = datetime(2026, 12, 7, tzinfo=timezone.utc)
    payload["observed_at"] = (base + timedelta(minutes=120, seconds=30)).isoformat()
    payload["technical_context"]["ohlcv"]["m1"] = [
        {
            "bar_time": _stamp(i),
            "open": 100.0 + i,
            "high": 102.0 + i,
            "low": 99.0 + i,
            "close": 101.0 + i,
        }
        for i in range(122)
    ]

    journey = _price_journey(payload)
    one_minute = journey["windows"]["1m"]
    one_hour = journey["windows"]["1h"]

    assert one_minute["status"] == "VALID"
    assert one_minute["bars"] == 1
    assert one_minute["start_price"] == 219.0
    assert one_minute["end_price"] == 220.0
    assert one_minute["data_age_seconds"] == 30.0
    assert one_hour["status"] == "VALID"
    assert one_hour["bars"] == 60
    assert one_hour["start_price"] == 160.0
    assert one_hour["end_price"] == 220.0
    assert one_hour["coverage_pct"] == 100.0


def test_price_journey_marks_low_coverage_or_stale_m1_as_unavailable():
    payload = _fixture()
    base = datetime(2026, 12, 7, tzinfo=timezone.utc)
    payload["observed_at"] = (base + timedelta(minutes=120, hours=1)).isoformat()
    payload["technical_context"]["ohlcv"]["m1"] = [
        {
            "bar_time": _stamp(i),
            "open": 100.0 + i,
            "high": 102.0 + i,
            "low": 99.0 + i,
            "close": 101.0 + i,
        }
        for i in range(60, 68)
    ]
    journey = _price_journey(payload)
    assert journey["windows"]["1h"]["status"] == "STALE"
    assert journey["windows"]["1h"]["missing_bars"] > 0


def test_price_journey_rejects_m1_windows_with_internal_gaps():
    payload = _fixture()
    base = datetime(2026, 12, 7, tzinfo=timezone.utc)
    payload["observed_at"] = (base + timedelta(minutes=120, seconds=30)).isoformat()
    payload["technical_context"]["ohlcv"]["m1"] = [
        {
            "bar_time": _stamp(i),
            "open": 100.0 + i,
            "high": 102.0 + i,
            "low": 99.0 + i,
            "close": 101.0 + i,
        }
        for i in range(60, 120)
        if i != 90
    ]

    window = _price_journey(payload)["windows"]["1h"]
    assert window["status"] == "PARTIAL"
    assert window["coverage_pct"] < 100.0
    assert window["reason"] == "MISSING_OR_GAPPED_M1_BARS"


def test_price_journey_requires_an_as_of_clock_before_calling_m1_fresh():
    payload = _fixture()
    payload["technical_context"]["ohlcv"]["m1"] = [
        {
            "bar_time": _stamp(i),
            "open": 100.0 + i,
            "high": 102.0 + i,
            "low": 99.0 + i,
            "close": 101.0 + i,
        }
        for i in range(120)
    ]
    window = _price_journey(payload)["windows"]["1m"]
    assert window["status"] == "UNKNOWN"
    assert window["reason"] == "AS_OF_TIME_MISSING"


def test_positioning_intent_does_not_mix_cfd_and_futures_price_bases():
    payload = _fixture()
    history = {
        "hour_ago": {
            "market_price": 3750.0,
            "spot_price": 3750.0,
            "cfd_price": 3750.0,
            "future_price": 90000.0,
            "vol": 15.0,
        }
    }

    out = build_market_psychology(payload, history=history)

    assert out["positioning_intent"]["price_reference"] == "TWELVE_DATA_XAU_USD"
    assert out["positioning_intent"]["market_game"]["price_change"] == 10.0
