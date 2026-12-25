from src.gex import calculate_gex, black76_gamma


def test_black76_gamma_positive():
    gamma = black76_gamma(4300, 4300, 25.0, 3.0)
    assert gamma is not None
    assert gamma > 0


def test_gex_call_positive_put_negative():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    row = result["rows"][0]
    assert row["call_gex"] > 0
    assert row["put_gex"] < 0
    assert result["net_gex"] > 0
    assert result["call_wall"] == 4300
    assert result["put_wall"] == 4300


def test_gex_derives_gamma_from_iv_when_missing():
    result = calculate_gex(
        [{"strike": 4300, "vol": 25.0, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    assert result["status"] == "ok"
    assert result["derived_gamma_count"] == 1
    assert result["rows"][0]["gamma_source"] == "black76_from_iv"


def test_gex_does_not_treat_missing_oi_as_zero():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": None, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    row = result["rows"][0]
    assert row["call_gex"] is None
    assert row["put_gex"] < 0
    assert row["net_gex"] is None
    assert result["net_gex"] is None


def test_gex_exposes_versioned_evidence_contract():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    assert result["convention_version"] == "gex-v2"
    assert result["model_version"] == "black76-gc-v1"
    assert result["evidence_class"] == "DERIVED"
    assert result["model_assumption_class"] == "MODEL_ASSUMPTION"
    assert result["inventory_assumption"]["put"] == "negative"


def test_gamma_flip_is_revalued_from_iv_surface_not_strike_cumulative_gex():
    rows = [
        {"strike": 4100, "vol": 25.0, "oiCall": 0, "oiPut": 1000},
        {"strike": 4200, "vol": 25.0, "oiCall": 0, "oiPut": 1000},
        {"strike": 4250, "vol": 25.0, "oiCall": 0, "oiPut": 200},
        {"strike": 4350, "vol": 25.0, "oiCall": 200, "oiPut": 0},
        {"strike": 4400, "vol": 25.0, "oiCall": 1000, "oiPut": 0},
        {"strike": 4500, "vol": 25.0, "oiCall": 1000, "oiPut": 0},
    ]
    result = calculate_gex(rows, 4300, dte_days=30)

    assert result["gamma_flip_status"] == "VALID"
    assert result["gamma_flip_method"] == "BLACK76_IV_SURFACE_GRID"
    assert result["gamma_flip"] is not None
    assert 4250 < result["gamma_flip"] < 4350
    assert result["gamma_flip_details"]["coverage"] == 1.0
    assert result["cumulative_gex_zero_crossing_strike"] is None or (
        abs(result["gamma_flip"] - result["cumulative_gex_zero_crossing_strike"]) > 1
    )


def test_gamma_flip_is_unknown_when_iv_surface_coverage_is_insufficient():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    assert result["gamma_flip"] is None
    assert result["gamma_flip_status"] == "INSUFFICIENT_COVERAGE"
    assert result["gamma_flip_details"]["reason"] == "IV_AND_BOTH_OI_SIDES_REQUIRED"


def test_gex_aggregate_is_withheld_when_chain_coverage_is_below_threshold():
    rows = [
        {"strike": 4200 + i * 20, "gamma": 0.001, "oiCall": 100, "oiPut": 80}
        for i in range(6)
    ]
    rows.extend([
        {"strike": 4340, "gamma": 0.001, "oiCall": None, "oiPut": 80},
        {"strike": 4360, "gamma": 0.001, "oiCall": 100, "oiPut": None},
        {"strike": 4380, "gamma": None, "oiCall": 100, "oiPut": 80},
        {"strike": 4400, "gamma": 0.001, "oiCall": None, "oiPut": None},
    ])
    result = calculate_gex(rows, 4300, dte_days=30)

    assert result["coverage"]["input_rows"] == 10
    assert result["coverage"]["net_pct"] == 0.6
    assert result["coverage_status"] == "PARTIAL"
    assert result["net_gex"] is None
    assert result["net_gex_status"] == "PARTIAL"
    assert result["call_gex_total"] is None
    assert result["put_gex_total"] is None
    assert result["call_wall"] is None
    assert result["put_wall"] is None
    assert result["positive_gamma"] is None


def test_gex_aggregate_is_valid_at_eighty_percent_coverage():
    rows = [
        {"strike": 4200 + i * 20, "gamma": 0.001, "oiCall": 100, "oiPut": 80}
        for i in range(8)
    ]
    rows.extend([
        {"strike": 4400, "gamma": 0.001, "oiCall": None, "oiPut": 80},
        {"strike": 4420, "gamma": 0.001, "oiCall": 100, "oiPut": None},
    ])
    result = calculate_gex(rows, 4300, dte_days=30)

    assert result["coverage"]["net_pct"] == 0.8
    assert result["net_gex_status"] == "VALID"
    assert result["net_gex"] is not None
    assert result["call_wall"] is not None
    assert result["put_wall"] is not None
