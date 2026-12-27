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


def test_gamma_flip_reprices_iv_surface_and_separates_cumulative_crossing():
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
    assert "not observed" in " ".join(result["gamma_flip_details"]["limitations"])
    assert "cumulative_gex_zero_crossing_strike" in result


def test_gamma_flip_is_not_invented_without_sufficient_iv_surface_coverage():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    assert result["gamma_flip"] is None
    assert result["gamma_flip_status"] == "INSUFFICIENT_COVERAGE"
    assert result["gamma_flip_details"]["reason"] == "IV_AND_BOTH_OI_SIDES_REQUIRED"


def test_gamma_flip_does_not_report_a_zero_surface_as_a_real_crossing():
    rows = [
        {"strike": 4100 + i * 50, "vol": 25.0, "oiCall": 100, "oiPut": 100}
        for i in range(6)
    ]
    result = calculate_gex(rows, 4300, dte_days=30)
    assert result["gamma_flip"] is None
    assert result["gamma_flip_status"] == "NO_CROSSING"
    assert result["gamma_flip_details"]["reason"] == "NO_UNIQUE_SIGN_CHANGE_ZERO_GAMMA_SURFACE"


def test_gex_aggregates_are_suppressed_below_80_percent_chain_coverage():
    rows = [
        {"strike": 4200 + i * 20, "gamma": 0.001, "oiCall": 100, "oiPut": 80}
        for i in range(7)
    ]
    rows.extend([
        {"strike": 4360, "gamma": 0.001, "oiCall": -5, "oiPut": 80},
        {"strike": 4380, "gamma": 0.001, "oiCall": 100, "oiPut": -5},
        {"strike": 4400, "gamma": None, "oiCall": 100, "oiPut": 80},
    ])
    result = calculate_gex(rows, 4300, dte_days=30)
    assert result["coverage"]["input_rows"] == 10
    assert result["coverage"]["net_coverage_ratio"] == 0.7
    assert result["coverage_status"] == "PARTIAL"
    assert result["net_gex"] is None
    assert result["net_gex_status"] == "PARTIAL"
    assert result["positive_gamma"] is None


def test_gex_aggregates_are_valid_at_exactly_80_percent_coverage():
    rows = [
        {"strike": 4200 + i * 20, "gamma": 0.001, "oiCall": 100, "oiPut": 80}
        for i in range(8)
    ]
    rows.extend([
        {"strike": 4380, "gamma": 0.001, "oiCall": None, "oiPut": 80},
        {"strike": 4400, "gamma": 0.001, "oiCall": 100, "oiPut": None},
    ])
    result = calculate_gex(rows, 4300, dte_days=30)
    assert result["coverage"]["net_coverage_ratio"] == 0.8
    assert result["net_gex_status"] == "VALID"
    assert result["net_gex"] is not None
    assert result["call_wall"] is not None
    assert result["put_wall"] is not None


def test_negative_source_gamma_is_rederived_from_valid_iv():
    result = calculate_gex(
        [{"strike": 4300, "gamma": -0.001, "vol": 25.0, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=30,
    )
    assert result["rows"][0]["gamma"] > 0
    assert result["rows"][0]["gamma_source"] == "black76_from_iv"


def test_invalid_contract_multiplier_blocks_gex():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
        multiplier=-100,
    )
    assert result["status"] == "unavailable"
    assert result["reason"] == "invalid_contract_multiplier"


def test_duplicate_strikes_are_excluded_from_gex_aggregates_and_iv_surface():
    rows = [
        {"strike": 4200, "gamma": 0.001, "vol": 25, "oiCall": 100, "oiPut": 80},
        {"strike": 4220, "gamma": 0.001, "vol": 25, "oiCall": 100, "oiPut": 80},
        {"strike": 4240, "gamma": 0.001, "vol": 25, "oiCall": 100, "oiPut": 80},
        {"strike": 4260, "gamma": 0.001, "vol": 25, "oiCall": 100, "oiPut": 80},
        {"strike": 4280, "gamma": 0.001, "vol": 25, "oiCall": 100, "oiPut": 80},
        {"strike": 4300, "gamma": 0.001, "vol": 25, "oiCall": 100, "oiPut": 80},
        {"strike": 4300, "gamma": 0.001, "vol": 25, "oiCall": 100000, "oiPut": 0},
    ]
    result = calculate_gex(rows, 4300, dte_days=30)

    assert result["coverage"]["duplicate_strikes"] == [4300.0]
    assert result["coverage"]["input_rows"] == 7
    assert result["coverage"]["gamma_rows"] == 5
    assert result["coverage"]["net_coverage_ratio"] == 5 / 7
    assert result["net_gex"] is None
    assert result["gamma_flip"] is None
    assert result["gamma_flip_status"] == "INSUFFICIENT_COVERAGE"
    assert result["gamma_flip_details"]["duplicate_strikes"] == [4300.0]


def test_black76_gamma_rejects_tiny_or_non_finite_iv_without_exception():
    assert black76_gamma(4300, 4300, 1e-320, 30) is None
    assert black76_gamma(4300, 4300, float("nan"), 30) is None
    assert black76_gamma(4300, 4300, 501, 30) is None


def test_gex_marks_gamma_flip_unavailable_when_iv_surface_is_numerically_invalid():
    rows = [
        {"strike": 4200 + i * 20, "vol": 1e-320, "oiCall": 100, "oiPut": 80}
        for i in range(6)
    ]
    result = calculate_gex(rows, 4300, dte_days=30)
    assert result["gamma_flip"] is None
    assert result["gamma_flip_status"] == "INSUFFICIENT_COVERAGE"


def test_black76_iv_validation_is_shared_by_pricing_and_surface_coverage():
    from src.gex import valid_iv_for_black76

    assert not valid_iv_for_black76(1e-320)
    assert not valid_iv_for_black76(1e-6)
    assert valid_iv_for_black76(1.000001e-6)
    assert valid_iv_for_black76(500.0)
    assert not valid_iv_for_black76(500.0001)

    rows = [
        {"strike": 4200 + i * 20, "vol": 1e-6, "oiCall": 100, "oiPut": 80}
        for i in range(6)
    ]
    result = calculate_gex(rows, 4300, dte_days=30)
    assert result["gamma_flip_status"] == "INSUFFICIENT_COVERAGE"
    assert result["gamma_flip_details"]["surface_rows"] == 0


def test_iv_surface_coverage_accepts_the_same_iv_upper_boundary_as_black76():
    rows = [
        {"strike": 4200 + i * 20, "vol": 500.0, "oiCall": 100, "oiPut": 80}
        for i in range(6)
    ]
    result = calculate_gex(rows, 4300, dte_days=30)
    assert result["gamma_flip_details"]["surface_rows"] == 6
    assert result["gamma_flip_details"]["coverage"] == 1.0
