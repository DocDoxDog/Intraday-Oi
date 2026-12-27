from src.multi_expiry import (
    build_gamma_matrix,
    merge_expected_expirations,
    summarize_gamma_zones,
)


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
            {"strike": 4620, "net_gex": 5},
            {"strike": 4630, "net_gex": -3},
            {"strike": 4640, "net_gex": 1},
        ]),
        snapshot("G4RQ6", 2.0, [
            {"strike": 4600, "net_gex": 10},
            {"strike": 4610, "net_gex": -50},
            {"strike": 4620, "net_gex": 2},
            {"strike": 4630, "net_gex": -1},
            {"strike": 4640, "net_gex": 0},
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


def test_multi_expiry_rejects_non_gold_and_malformed_expiration_roots():
    import pytest

    for code in ("GCZ6", "GCU6", "ESZ6", "CLZ6", "G5TZ6W", "G6TZ6", "OGQ6X", "OG0V6"):
        with pytest.raises(ValueError, match="GOLD_EXPIRATION_ROOT_INVALID"):
            build_gamma_matrix([snapshot(code, 1.0, [
                {"strike": 4200, "net_gex": 100},
                {"strike": 4210, "net_gex": 90},
                {"strike": 4220, "net_gex": 80},
                {"strike": 4230, "net_gex": 70},
                {"strike": 4240, "net_gex": 60},
            ])])


def test_multi_expiry_duplicate_strikes_reduce_coverage_and_are_excluded():
    result = build_gamma_matrix([snapshot("OGU6", 1.0, [
        {"strike": 4200, "net_gex": 100},
        {"strike": 4210, "net_gex": 90},
        {"strike": 4220, "net_gex": 80},
        {"strike": 4230, "net_gex": 70},
        {"strike": 4240, "net_gex": 60},
        {"strike": 4240, "net_gex": 100000},
    ])])
    quality = result["column_quality"]["OGU6"]
    assert quality["input_strike_rows"] == 6
    assert quality["observed_strikes"] == 4
    assert quality["duplicate_strikes"] == [4240.0]
    assert quality["coverage_pct"] == round(4 / 6 * 100, 2)
    assert quality["status"] == "PARTIAL"
    assert result["totals"]["OGU6"] is None
    assert 4240.0 not in result["strikes"]


def test_multi_expiry_latest_snapshot_replaces_older_strike_cells():
    first = snapshot("OGU6", 4.0, [
        {"strike": 4200, "net_gex": 100},
        {"strike": 4210, "net_gex": 90},
        {"strike": 4220, "net_gex": 80},
        {"strike": 4230, "net_gex": 70},
        {"strike": 4240, "net_gex": 60},
    ], observed_at="2026-12-20T00:00:00+00:00")
    second = snapshot("OGU6", 3.0, [
        {"strike": 4300, "net_gex": 50},
        {"strike": 4310, "net_gex": 40},
        {"strike": 4320, "net_gex": 30},
        {"strike": 4330, "net_gex": 20},
        {"strike": 4340, "net_gex": 10},
    ], observed_at="2026-12-21T00:00:00+00:00")

    result = build_gamma_matrix([first, second])
    assert result["columns"][0]["observed_at"] == "2026-12-21T00:00:00+00:00"
    assert result["strikes"] == [4300.0, 4310.0, 4320.0, 4330.0, 4340.0]
    assert result["totals"]["OGU6"] == 150.0
    assert result["column_quality"]["OGU6"]["status"] == "VALID"


def test_multi_expiry_rejects_negative_dte():
    import pytest

    invalid = snapshot("OGU6", -1.0, [
        {"strike": 4200, "net_gex": 100},
        {"strike": 4210, "net_gex": 90},
        {"strike": 4220, "net_gex": 80},
        {"strike": 4230, "net_gex": 70},
        {"strike": 4240, "net_gex": 60},
    ])
    with pytest.raises(ValueError, match="GOLD_EXPIRATION_DTE_INVALID"):
        build_gamma_matrix([invalid])


def test_gold_weekly_calendar_window_produces_only_valid_gold_roots():
    from src.multi_expiry import build_gold_weekly_series_window, is_gold_options_expiration_code

    expected = build_gold_weekly_series_window(
        as_of="2026-12-25T00:00:00+07:00",
        count=10,
    )
    assert len(expected) == 10
    assert all(is_gold_options_expiration_code(item["code"]) for item in expected)


def test_gold_expiration_root_validator_accepts_month_code_tuple():
    from src.multi_expiry import _GOLD_MONTH_CODES, is_gold_options_expiration_code

    assert isinstance(_GOLD_MONTH_CODES, tuple)
    assert is_gold_options_expiration_code("OGU6")
    assert is_gold_options_expiration_code("OG1V6")
    assert is_gold_options_expiration_code("G4RQ6")


def test_summarize_gamma_zones_excludes_columns_without_explicit_coverage_status():
    matrix = {
        "current_price": 4300,
        "columns": [
            {"code": "OGU6"},  # Legacy column: it never passed the current coverage gate.
            {"code": "OGV6", "gex_status": "VALID"},
        ],
        "matrix": [
            {"strike": 4300, "OGU6": 100000, "OGV6": -100},
            {"strike": 4310, "OGU6": 100000, "OGV6": 50},
        ],
    }
    result = summarize_gamma_zones(matrix)

    assert result["status"] == "PARTIAL"
    assert result["excluded_expirations"] == ["OGU6"]
    assert result["positive_concentrations"] == [
        {"strike": 4310.0, "aggregate_gex": 50.0}
    ]
    assert result["negative_concentrations"] == [
        {"strike": 4300.0, "aggregate_gex": -100.0}
    ]


def test_merge_expected_expirations_does_not_promote_missing_coverage_to_valid():
    matrix = {
        "columns": [{"code": "OGU6", "dte": 10}],
        "matrix": [
            {"strike": 4300, "OGU6": 100000},
            {"strike": 4310, "OGU6": -50000},
        ],
        "totals": {"OGU6": 50000},
        "status": "VALID",
    }
    result = merge_expected_expirations(
        matrix,
        as_of="2026-12-27T00:00:00+00:00",
        count=3,
    )
    assert result["columns"][0].get("gex_status") == "UNKNOWN"
    assert result["totals"]["OGU6"] is None
    assert result["status"] == "UNKNOWN"
    assert summarize_gamma_zones(result)["status"] == "UNKNOWN"


def test_gold_weekly_series_symbols_include_weekday_code_monday_to_thursday():
    from src.multi_expiry import build_gold_weekly_series_window, is_gold_options_expiration_code

    result = build_gold_weekly_series_window(
        as_of="2026-11-02T00:00:00+07:00",  # First Monday of November
        count=5,
    )
    assert [item["code"] for item in result] == [
        "G1MX6", "G1TX6", "G1WX6", "G1RX6", "OG1X6"
    ]
    assert all(is_gold_options_expiration_code(item["code"]) for item in result)


def test_expiry_minimum_strike_gate_counts_only_valid_gex_rows():
    result = build_gamma_matrix([snapshot("OGU6", 1.0, [
        {"strike": 4200, "net_gex": 100},
        {"strike": 4210, "net_gex": 90},
        {"strike": 4220, "net_gex": 80},
        {"strike": 4230, "net_gex": 70},
        {"strike": 4240, "net_gex": None},
    ])])

    quality = result["column_quality"]["OGU6"]
    assert quality["input_strike_rows"] == 5
    assert quality["valid_gex_strikes"] == 4
    assert quality["coverage_pct"] == 80.0
    assert quality["status"] == "PARTIAL"
    assert result["totals"]["OGU6"] is None
