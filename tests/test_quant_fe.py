from intelligence.quant_fe import build_fe_metrics


def test_quant_fe_computes_term_structure_and_basis_zscore():
    parsed = {
        "cfd_price": 3800.0,
        "basis_diff": 20.0,
        "vol": 30.0,
        "dte": 0.5,
        "expiration_snapshots": [
            {"dte": 0.4, "iv": 35.0},
            {"dte": 10.0, "iv": 28.0},
        ],
        "raw_series": {
            "basis_history": [10.0, 11.0, 12.0, 13.0, 12.0, 11.0, 10.0, 12.0, 13.0, 14.0],
            "strike_rows": [
                {
                    "strike": 3790.0,
                    "oiCall": 100,
                    "oiPut": 120,
                    "call_iv": 36.0,
                    "put_iv": 34.0,
                    "call_delta": 0.25,
                    "put_delta": -0.25,
                    "dte": 0.5,
                }
            ],
        },
    }
    metrics = build_fe_metrics(parsed)
    assert metrics["status"] == "OK"
    assert metrics["volatility_surface"]["term_regime"] == "BACKWARDATION"
    assert metrics["volatility_surface"]["risk_reversal_25d"] == 0.02
    assert metrics["basis"]["basis_zscore"] > 2.0
    assert "vanna" in metrics["regimes"]
    assert "charm" in metrics["regimes"]


def test_quant_fe_does_not_claim_aggressor_direction():
    parsed = {"cfd_price": 3800.0, "basis_diff": 1.0}
    metrics = build_fe_metrics(parsed)
    assert all("aggressor" not in note.lower() for note in metrics.get("notes", []))
