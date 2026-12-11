import importlib.util

import pytest

if importlib.util.find_spec("sklearn") is None:
    pytest.skip("research-only sklearn dependency is not installed", allow_module_level=True)

from src.options_model_league import (
    FEATURE_FAMILIES,
    LEAGUE,
    build_enhanced_feature_row,
    evaluate_feature_ablation,
    evaluate_league,
    features_for_families,
)


def _rows(n=340):
    rows = []
    for i in range(n):
        sign = 1 if i % 4 else -1
        momentum = (0.0015 * sign) + ((i % 7) - 3) * 0.00008
        rows.append({
            "cfd_price": 3800.0,
            "future_price": 3802.0,
            "basis_diff": 2.0,
            "vol": 27.0 + (i % 5),
            "dte": 2.5,
            "future_chg": momentum,
            "future_return_60m": 0.0025 * sign + momentum,
            "technical_context": {
                "ohlcv": {
                    "m15": [
                        {"close": 3790 + j * 0.5 + (i % 3) * 0.05}
                        for j in range(40)
                    ]
                }
            },
            "market_state": {
                "gamma": {
                    "net_gex": sign * 25_000_000,
                    "call_wall": 3830.0,
                    "put_wall": 3770.0,
                    "acceleration_zones": [
                        {"gex_change": sign * 2_000_000}
                    ],
                },
                "volatility": {
                    "iv": 27.0 + (i % 5),
                    "iv_change_1h": 0.4 * sign,
                    "skew": 1.2 * sign,
                    "iv_term_structure": [
                        {"dte": 0.5, "iv": 31.0},
                        {"dte": 2.5, "iv": 27.0},
                        {"dte": 7.0, "iv": 25.0},
                    ],
                },
                "flow": {
                    "oi_total": 20000,
                    "oi_put": 11000,
                    "oi_call": 9000,
                    "oi_change_put": 120 * sign,
                    "oi_change_call": -80 * sign,
                    "positioning_churn": 50,
                    "oi_velocity_per_hour": {"put": 20 * sign, "call": -12 * sign},
                    "oi_acceleration_per_hour2": {"put": 4 * sign, "call": -2 * sign},
                },
                "dex": {
                    "aggregate_oi_dex_usd": 120_000_000 * sign,
                    "modeled_dealer_dex_usd": 90_000_000 * sign,
                },
                "levels": {
                    "support_current": 3770.0,
                    "resistance_current": 3830.0,
                },
                "technical": {
                    "h1": {"rsi14": 50 + 10 * sign, "atr14": 2.5},
                },
            },
            "raw_series": {
                "gex": {
                    "rows": [
                        {"strike": 3770, "net_gex": -10_000_000},
                        {"strike": 3800, "net_gex": 2_000_000 * sign},
                        {"strike": 3830, "net_gex": 12_000_000},
                    ]
                },
                "totals": {
                    "volume_total": 4000,
                }
            },
        })
    return rows


def test_feature_registry_and_enhanced_features():
    row = build_enhanced_feature_row(_rows(1)[0])
    assert "iv_rv_gap" in row
    assert "wall_position" in row
    assert "gamma_x_iv" in row
    assert "dex_modeled" in row
    assert features_for_families("PRICE", "EXPOSURE")


def test_league_runs_oos_on_smoke_fixture():
    report = evaluate_league(
        _rows(),
        target="future_return_60m",
        train_size=220,
        validation_size=50,
        test_size=50,
        step_size=50,
        embargo=12,
        seeds=(7,),
    )
    assert report["status"] == "OK"
    assert report["best_oos_model"] in {x.name for x in LEAGUE}
    assert report["ranking"]
    assert len(report["models"]) == len(LEAGUE)


def test_feature_ablation_compares_full_vs_reduced_family_set():
    report = evaluate_feature_ablation(
        _rows(), target="future_return_60m", train_size=220,
        validation_size=50, test_size=50, step_size=50, embargo=12, seeds=(7,),
    )
    assert report["status"] == "OK"
    assert "FULL" in report["results"]
    assert "MINUS_GAMMA" in report["results"]
    assert len(report["ranking"]) == 7


def test_missing_rsi_and_expiry_inputs_remain_unknown():
    row = _rows(1)[0]
    row["market_state"]["technical"]["h1"].pop("rsi14")
    row["market_state"]["price"] = {"dte": 4.0}
    row["dte"] = 0.0

    features = build_enhanced_feature_row(row)
    assert "h1_rsi" not in features
    assert "expected_move_1sd" not in features
    assert "wall_distance_sd" not in features


def test_zero_rsi_is_preserved_as_an_observation():
    row = _rows(1)[0]
    row["market_state"]["technical"]["h1"]["rsi14"] = 0.0

    features = build_enhanced_feature_row(row)
    assert features["h1_rsi"] == -5.0 / 6.0
