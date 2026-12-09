from intelligence.quant_fe import build_conviction_score


def test_conviction_score_has_four_components_and_grade():
    parsed = {
        "cfd_price": 3800.0,
        "raw_series": {},
        "technical_context": {
            "timeframes": {
                "h4": {"trend": "UP"},
                "h1": {"trend": "UP"},
                "m15": {"trend": "UP"},
                "m5": {"trend": "UP"},
            }
        },
    }
    state = {
        "technical": parsed["technical_context"]["timeframes"],
        "levels": {"support_current": 3790.0, "resistance_current": 3810.0},
        "range": {"low": 3790.0, "high": 3810.0},
        "gamma": {"net_gex": 60_000_000.0},
    }
    fe = {
        "basis": {"basis_zscore": 2.4},
        "regimes": {"vanna": "VANNA_TAILWIND", "charm": "CHARM_PINNING"},
        "volatility_surface": {"term_regime": "BACKWARDATION", "skew_regime": "CALL_SKEW_DEMAND"},
        "greeks": {},
    }
    result = build_conviction_score(
        parsed,
        execution={"route_bias": "BULLISH", "side": "BUY"},
        fe_metrics=fe,
        state=state,
    )
    assert result["grade"] in {"A+", "A", "B", "NO-TRADE"}
    assert 0 <= result["score"] <= 100
    assert set(result["components"]) == {
        "mtf_alignment", "gamma_vanna_charm", "basis_zscore", "wall_range_proximity"
    }
