from src.multi_expiry import build_gamma_matrix, summarize_gamma_zones


def snapshot(code, dte, rows, observed_at="2026-10-02T06:00:00+00:00"):
    return {
        "expiration_code": code,
        "dte": dte,
        "observed_at": observed_at,
        "raw_series": {"strike_rows": rows},
    }


def test_multi_expiry_keeps_real_expiration_identity():
    result = build_gamma_matrix([
        snapshot("OGU6", 1.38, [{"strike": 4600, "net_gex": 10}]),
        snapshot("G4RQ6", 2.38, [{"strike": 4600, "net_gex": -4}]),
    ])
    assert result["expiration_count"] == 2
    assert [x["code"] for x in result["columns"]] == ["OGU6", "G4RQ6"]
    assert result["matrix"] == [
        {"strike": 4600.0, "OGU6": 10.0, "G4RQ6": -4.0}
    ]


def test_missing_cell_is_unknown_not_zero():
    result = build_gamma_matrix([
        snapshot("OGU6", 1.38, [{"strike": 4600, "net_gex": 10}]),
        snapshot("G4RQ6", 2.38, [{"strike": 4610, "net_gex": 5}]),
    ])
    assert result["matrix"] == [
        {"strike": 4600.0, "OGU6": 10.0, "G4RQ6": None},
        {"strike": 4610.0, "OGU6": None, "G4RQ6": 5.0},
    ]


def test_zone_summary_is_deterministic():
    result = build_gamma_matrix([
        snapshot("OGU6", 1.0, [
            {"strike": 4600, "net_gex": 100},
            {"strike": 4610, "net_gex": -20},
        ]),
        snapshot("G4RQ6", 2.0, [
            {"strike": 4600, "net_gex": 10},
            {"strike": 4610, "net_gex": -50},
        ]),
    ], current_price=4605)
    zones = summarize_gamma_zones(result)
    assert zones["highest_positive_gamma"] == 4600
    assert zones["highest_negative_gamma"] == 4610


def test_empty_expiration_total_is_unknown_not_zero():
    result = build_gamma_matrix([snapshot("OGU6", 1.0, [{"strike": 4600, "net_gex": None}])])
    assert result["totals"]["OGU6"] is None



def test_multi_expiry_marks_columns_partial_when_gex_coverage_is_low():
    result = build_gamma_matrix([
        snapshot("OGU6", 1.0, [
            {"strike": 4200, "net_gex": 100},
            {"strike": 4210, "net_gex": None},
            {"strike": 4220, "net_gex": None},
            {"strike": 4230, "net_gex": None},
            {"strike": 4240, "net_gex": None},
        ]),
        snapshot("G5TZ6", 2.0, [
            {"strike": 4200, "net_gex": 50},
            {"strike": 4210, "net_gex": 20},
            {"strike": 4220, "net_gex": 30},
            {"strike": 4230, "net_gex": 40},
            {"strike": 4240, "net_gex": 60},
        ]),
    ])
    columns = {col["code"]: col for col in result["columns"]}
    assert result["status"] == "PARTIAL"
    assert columns["OGU6"]["gex_status"] == "PARTIAL"
    assert columns["OGU6"]["gex_coverage_pct"] == 20.0
    assert columns["G5TZ6"]["gex_status"] == "VALID"
    assert result["totals"]["OGU6"] is None
    assert result["totals"]["G5TZ6"] == 200.0

    zones = summarize_gamma_zones(result)
    assert zones["status"] == "PARTIAL"
    assert "OGU6" in zones["excluded_expirations"]


def test_multi_expiry_unknown_column_does_not_become_zero_or_valid_after_merge():
    from src.multi_expiry import merge_expected_expirations

    result = build_gamma_matrix([
        snapshot("OGU6", 1.0, [
            {"strike": 4200, "net_gex": None},
            {"strike": 4210, "net_gex": None},
        ])
    ])
    merged = merge_expected_expirations(
        result,
        as_of="2026-12-25T00:00:00+07:00",
        count=1,
    )
    assert result["status"] == "UNKNOWN"
    assert merged["columns"][0]["gex_status"] == "UNKNOWN"
    assert merged["totals"]["OGU6"] is None
    assert merged["status"] == "UNKNOWN"


def test_nonfinite_and_boolean_gex_values_do_not_count_as_coverage():
    result = build_gamma_matrix([
        snapshot("OGU6", 1.0, [
            {"strike": 4200, "net_gex": 100},
            {"strike": 4210, "net_gex": float("nan")},
            {"strike": 4220, "net_gex": float("inf")},
            {"strike": 4230, "net_gex": True},
            {"strike": 4240, "net_gex": None},
        ])
    ])
    assert result["columns"][0]["gex_status"] == "PARTIAL"
    assert result["columns"][0]["gex_coverage_pct"] == 20.0
    assert result["totals"]["OGU6"] is None
