from src.oi_intelligence import delta_adjusted_exposure, classify_flow, oi_migration

def test_delta_adjusted_exposure():
    r=delta_adjusted_exposure([{"strike":4300,"oiCall":10,"oiPut":5,"callDelta":0.5,"putDelta":-0.4}])
    assert r["net_delta_exposure"]==300.0

def test_oi_change_without_price_is_positioning_context_not_signed_flow():
    result = classify_flow({"oi_delta_call": 100, "oi_delta_put": 0})
    assert result["label"] == "OI_EXPANSION"
    assert result["classification_type"] == "OBSERVED_PATTERN_NOT_SIGNED_FLOW"
    assert result["confidence"] == 0.0
    assert "new longs" in result["interpretation"]

def test_migration():
    r=oi_migration([{"strike":4300,"oiCall":100},{"strike":4350,"oiCall":0}],
                   [{"strike":4300,"oiCall":50},{"strike":4350,"oiCall":50}])
    assert r["shifts"][0]["from_strike"]==4300
    assert r["shifts"][0]["to_strike"]==4350


def test_delta_exposure_unknown_when_greeks_missing():
    result = delta_adjusted_exposure([{"strike": 4300, "oiCall": 10, "oiPut": 5}])
    assert result["status"] == "UNKNOWN"
    assert result["net_delta_exposure"] is None
    assert result["rows"][0]["net_delta_exposure"] is None


def test_flow_unknown_when_delta_oi_is_missing():
    assert classify_flow({"oi_delta_call": None, "oi_delta_put": None})["label"] == "UNKNOWN"


def test_price_and_oi_co_movement_never_claims_new_longs_or_short_cover():
    up = classify_flow({"oi_delta_call": 100, "oi_delta_put": 0}, price_change=5.0)
    down = classify_flow({"oi_delta_call": -100, "oi_delta_put": 0}, price_change=5.0)
    assert up["label"] == "OI_EXPANSION_PRICE_UP"
    assert down["label"] == "OI_CONTRACTION_PRICE_UP"
    assert up["confidence"] == down["confidence"] == 0.0
    assert up["classification_type"] == down["classification_type"] == "OBSERVED_PATTERN_NOT_SIGNED_FLOW"


def test_oi_positioning_does_not_invent_delta_without_baseline():
    from src.oi_positioning import enrich
    current = {"raw_series": {"oi_positioning_rows": [{"strike": 4300, "oiCall": 1804, "oiPut": 4212}]}}
    result = enrich(current, None)
    totals = result["raw_series"]["totals"]
    row = result["raw_series"]["oi_positioning_rows"][0]
    assert result["raw_series"]["oi_baseline"]["available"] is False
    assert row["oi_delta_call"] is None
    assert row["oi_delta_put"] is None
    assert totals["oi_delta_total"] is None
    assert totals["quikstrike_churn_put"] is None
    assert totals["quikstrike_churn_call"] is None
    assert totals["churn"] is None


def test_missing_oi_is_not_treated_as_zero_exposure():
    result = delta_adjusted_exposure([{"strike": 4300, "oiCall": None, "oiPut": 5, "callDelta": 0.5, "putDelta": -0.4}])
    assert result["status"] == "UNKNOWN"
    assert result["rows"][0]["net_delta_exposure"] is None


def test_migration_ignores_unknown_oi_instead_of_treating_it_as_zero():
    result = oi_migration(
        [{"strike": 4300, "oiCall": 100}, {"strike": 4350, "oiCall": None}],
        [{"strike": 4300, "oiCall": None}, {"strike": 4350, "oiCall": 50}],
    )
    assert result["shifts"] == []


def test_source_oi_change_and_churn_survive_without_baseline():
    from src.oi_positioning import enrich
    current = {
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 50,
                 "oiCallChange": 12, "oiPutChange": 8,
                 "churnCall": 2.5, "churnPut": 1.5}
            ],
            "totals": {
                "oi_change_call": 12, "oi_change_put": 8,
                "quikstrike_churn_call": 2.5, "quikstrike_churn_put": 1.5,
            }
        }
    }
    result = enrich(current, None)
    totals = result["raw_series"]["totals"]
    assert totals["oi_delta_call"] is None
    assert totals["oi_delta_put"] is None
    assert totals["oi_change_call"] == 12
    assert totals["oi_change_put"] == 8
    assert totals["churn"] == 4


def test_enrich_recovers_from_null_raw_series():
    from src.oi_intelligence import enrich
    current = {"raw_series": None, "future_price": 4200.0}
    result = enrich(current, None)
    assert isinstance(result["raw_series"], dict)
    assert result["raw_series"]["delta_exposure"]["status"] == "UNKNOWN"
    assert result["raw_series"]["flow_hypotheses"]["unknown_rate"] == 1.0


def test_enrich_recovers_from_null_previous_raw_series():
    from src.oi_intelligence import enrich
    current = {
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 50}
            ]
        },
        "future_price": 4200.0,
    }
    result = enrich(current, {"raw_series": None})
    assert result["raw_series"]["oi_migration"]["shifts"] == []
    assert result["raw_series"]["history_delta_1h"]["status"] == "UNKNOWN"


def test_history_delta_reports_actual_previous_snapshot_interval():
    from src.oi_intelligence import enrich
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "future_price": 4205.0,
        "raw_series": {"oi_positioning_rows": [{"strike": 4300, "oiCall": 110, "oiPut": 50}]},
    }
    previous = {
        "captured_at": "2026-12-11T10:00:00+00:00",
        "future_price": 4200.0,
        "raw_series": {"oi_positioning_rows": [{"strike": 4300, "oiCall": 100, "oiPut": 50}]},
    }
    result = enrich(current, previous)["raw_series"]
    assert result["history_delta_since_previous_snapshot"]["interval_seconds"] == 900
    assert result["history_delta_since_previous_snapshot"]["interval_label"] == "UNDER_30M"
    assert result["history_delta_1h"]["interval_seconds"] == 900


def test_oi_migration_never_reuses_a_destination_increase_pool():
    result = oi_migration(
        [
            {"strike": 4300, "oiCall": 100},
            {"strike": 4350, "oiCall": 100},
            {"strike": 4400, "oiCall": 0},
        ],
        [
            {"strike": 4300, "oiCall": 0},
            {"strike": 4350, "oiCall": 0},
            {"strike": 4400, "oiCall": 100},
        ],
    )

    shifts = result["shifts"]
    totals = result["totals"]["call"]
    assert sum(item["estimated_oi"] for item in shifts) == 100
    assert totals["decreased_oi"] == 200
    assert totals["increased_oi"] == 100
    assert totals["matched_oi"] == 100
    assert totals["unmatched_decrease_oi"] == 100
    assert totals["unmatched_increase_oi"] == 0
    assert result["confidence"] == "low_without_trade_volume"


def test_oi_migration_matches_pools_deterministically_when_multiple_targets_exist():
    previous = [
        {"strike": 4300, "oiCall": 100},
        {"strike": 4350, "oiCall": 100},
        {"strike": 4400, "oiCall": 100},
        {"strike": 4450, "oiCall": 0},
        {"strike": 4500, "oiCall": 0},
    ]
    current = [
        {"strike": 4300, "oiCall": 0},
        {"strike": 4350, "oiCall": 100},
        {"strike": 4400, "oiCall": 0},
        {"strike": 4450, "oiCall": 100},
        {"strike": 4500, "oiCall": 100},
    ]

    first = oi_migration(previous, current)
    second = oi_migration(previous, current)

    assert first == second
    assert sum(item["estimated_oi"] for item in first["shifts"]) == 200
    assert first["totals"]["call"]["matched_oi"] == 200
    assert first["totals"]["call"]["unmatched_decrease_oi"] == 0


def test_oi_migration_excludes_duplicate_strikes_instead_of_overwriting():
    result = oi_migration(
        [
            {"strike": 4300, "oiCall": 100},
            {"strike": 4300, "oiCall": 10},
            {"strike": 4350, "oiCall": 0},
        ],
        [
            {"strike": 4300, "oiCall": 0},
            {"strike": 4350, "oiCall": 100},
        ],
    )
    assert result["shifts"] == []
    assert result["coverage"]["previous"]["duplicate_strikes"] == 1
    assert result["status"] == "VALID"  # 4350 remains a common known strike; no move there.


def test_oi_migration_rejects_non_finite_or_negative_oi():
    result = oi_migration(
        [
            {"strike": 4300, "oiCall": float("nan")},
            {"strike": 4350, "oiCall": -1},
            {"strike": 4400, "oiCall": 100},
        ],
        [
            {"strike": 4300, "oiCall": 10},
            {"strike": 4350, "oiCall": 10},
            {"strike": 4400, "oiCall": 0},
        ],
    )
    assert result["shifts"] == []
    assert result["totals"]["call"]["decreased_oi"] == 100
    assert result["totals"]["call"]["matched_oi"] == 0
    assert result["totals"]["call"]["unmatched_decrease_oi"] == 100


def test_oi_migration_unknown_when_no_common_strikes():
    result = oi_migration(
        [{"strike": 4300, "oiCall": 100}],
        [{"strike": 4350, "oiCall": 100}],
    )
    assert result["status"] == "UNKNOWN"
    assert result["shifts"] == []
    assert result["coverage"]["common_strikes"] == 0


def test_oi_migration_matches_call_and_put_pools_independently():
    result = oi_migration(
        [
            {"strike": 4300, "oiCall": 100, "oiPut": 0},
            {"strike": 4350, "oiCall": 0, "oiPut": 100},
        ],
        [
            {"strike": 4300, "oiCall": 0, "oiPut": 100},
            {"strike": 4350, "oiCall": 100, "oiPut": 0},
        ],
    )
    assert result["totals"]["call"]["matched_oi"] == 100
    assert result["totals"]["put"]["matched_oi"] == 100
    assert len(result["shifts"]) == 2


def test_oi_migration_unknown_when_common_strikes_have_no_comparable_oi():
    result = oi_migration(
        [
            {"strike": 4300, "oiCall": None, "oiPut": None},
            {"strike": 4350, "oiCall": float("nan"), "oiPut": None},
        ],
        [
            {"strike": 4300, "oiCall": 100, "oiPut": None},
            {"strike": 4350, "oiCall": 200, "oiPut": float("inf")},
        ],
    )
    assert result["coverage"]["common_strikes"] == 2
    assert result["coverage"]["comparable_oi_pairs"] == 0
    assert result["status"] == "UNKNOWN"
    assert result["shifts"] == []


def test_runtime_derives_delta_oi_before_flow_hypotheses_and_ignores_daily_change():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "symbol": "XAU/USD",
        "contract": "OGU6",
        "captured_at": "2026-12-11T10:00:00+00:00",
        "cfd_price": 4300.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4400.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "symbol": "XAUUSD",
        "contract": "OGU6",
        "captured_at": "2026-12-11T10:15:00+00:00",
        "cfd_price": 4305.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4390.0,  # QuikStrike GC reference is deliberately down.
        "future_chg": -25.0,  # Daily/session change must not be used for this 15m OI pair.
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": "160", "oiPut": "100"}
            ]
        },
    }

    current = enrich_positioning(current, baseline)
    result = enrich_intelligence(current, baseline)["raw_series"]

    row = result["oi_positioning_rows"][0]
    event = result["flow_hypotheses"]["events"][0]
    reference = result["flow_hypotheses"]["price_change_reference"]

    assert row["oi_delta_call"] == 60.0
    assert row["oi_delta_put"] == 20.0
    assert event["positioning_state"] == "OI_EXPANSION"
    assert event["price_state"] == "UP"
    assert event["label"] == "OI_EXPANSION_PRICE_UP"
    assert reference["price_change"] == 5.0
    assert reference["interval_seconds"] == 900
    assert reference["status"] == "VALID"
    assert reference["price_basis"] == "TWELVE_DATA_XAUUSD_SPOT_CANONICAL"
    assert result["history_delta_since_previous_snapshot"]["future_price_change"] is None
    assert result["history_delta_since_previous_snapshot"]["canonical_spot_price_change"] == 5.0


def test_oi_flow_price_leg_is_unknown_when_snapshot_pair_exceeds_two_hours():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "captured_at": "2026-12-11T07:00:00+00:00",
        "cfd_price": 4300.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4400.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "cfd_price": 4305.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4500.0,
        "future_chg": 20.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 160, "oiPut": 80}
            ]
        },
    }

    current = enrich_positioning(current, baseline)
    raw = enrich_intelligence(current, baseline)["raw_series"]
    event = raw["flow_hypotheses"]["events"][0]
    reference = raw["flow_hypotheses"]["price_change_reference"]

    assert event["positioning_state"] == "OI_EXPANSION"
    assert event["price_state"] == "UNKNOWN"
    assert event["label"] == "OI_EXPANSION"
    assert reference["status"] == "INTERVAL_TOO_LONG"
    assert reference["interval_seconds"] == 11700
    assert reference["price_change"] is None


def test_oi_baseline_must_match_product_and_expiration_identity():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "symbol": "ES",
        "contract": "OGU6",
        "captured_at": "2026-12-11T10:00:00+00:00",
        "cfd_price": 4300.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4400.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "symbol": "XAU/USD",
        "contract": "OGU6",
        "captured_at": "2026-12-11T10:15:00+00:00",
        "cfd_price": 4305.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4410.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 160, "oiPut": 100}
            ]
        },
    }

    current = enrich_positioning(current, baseline)
    raw = enrich_intelligence(current, baseline)["raw_series"]
    row = raw["oi_positioning_rows"][0]
    reference = raw["flow_hypotheses"]["price_change_reference"]

    assert current["raw_series"]["oi_baseline"]["available"] is False
    assert row["oi_delta_call"] is None
    assert raw["flow_hypotheses"]["events"] == []
    assert raw["flow_hypotheses"]["unknown_rate"] == 1.0
    assert reference["status"] == "BASELINE_IDENTITY_MISMATCH"
    assert reference["price_change"] is None
    assert raw["oi_migration"]["shifts"] == []


def test_oi_positioning_excludes_duplicate_invalid_and_non_finite_strikes():
    from src.oi_positioning import enrich as enrich_positioning

    baseline = {
        "captured_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80},
                {"strike": 4300, "oiCall": 90, "oiPut": 70},
                {"strike": float("nan"), "oiCall": 500, "oiPut": 500},
            ]
        },
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 160, "oiPut": 100},
                {"strike": 4350, "oiCall": float("inf"), "oiPut": -1},
                {"strike": -1, "oiCall": 1000, "oiPut": 1000},
            ]
        },
    }

    result = enrich_positioning(current, baseline)
    raw = result["raw_series"]

    assert [row["strike"] for row in raw["oi_positioning_rows"]] == [4300]
    assert raw["oi_positioning_rows"][0]["oi_delta_call"] is None
    assert raw["oi_positioning_rows"][0]["oi_delta_put"] is None
    assert raw["oi_baseline"]["current_quality"]["invalid_rows"] == 2
    assert raw["oi_baseline"]["baseline_quality"]["duplicate_strikes"] == [4300.0]
    assert raw["oi_baseline"]["available"] is False
    assert raw["totals"]["oi_delta_call"] is None
    assert raw["totals"]["oi_delta_put"] is None


def test_oi_positioning_null_raw_series_recovers_without_inventing_delta():
    from src.oi_positioning import enrich as enrich_positioning

    current = {"raw_series": None}
    result = enrich_positioning(current, {"raw_series": None})

    assert result["raw_series"]["oi_baseline"]["available"] is False
    assert result["raw_series"]["oi_positioning_rows"] == []
    assert result["raw_series"]["totals"]["oi_delta_call"] is None
    assert result["raw_series"]["totals"]["oi_delta_put"] is None


def test_main_orchestrator_derives_positioning_before_flow_intelligence():
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[1] / "src" / "main.py").read_text())
    run_function = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run"
    )
    positioning_calls = [
        node.lineno for node in ast.walk(run_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "enrich_oi_positioning"
    ]
    intelligence_calls = [
        node.lineno for node in ast.walk(run_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "enrich_oi_intelligence"
    ]

    assert len(positioning_calls) == 1
    assert len(intelligence_calls) == 1
    assert sorted(positioning_calls)[0] < sorted(intelligence_calls)[0]


def test_oi_flow_does_not_fallback_to_quikstrike_future_when_twelvedata_spot_missing():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "captured_at": "2026-12-11T10:00:00+00:00",
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4300.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "future_price": 4310.0,
        "future_chg": 10.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 160, "oiPut": 80}
            ]
        },
    }

    current = enrich_positioning(current, baseline)
    raw = enrich_intelligence(current, baseline)["raw_series"]
    reference = raw["flow_hypotheses"]["price_change_reference"]

    assert reference["status"] == "TWELVEDATA_SPOT_UNAVAILABLE"
    assert reference["price_change"] is None
    assert raw["flow_hypotheses"]["events"][0]["price_state"] == "UNKNOWN"
    assert raw["history_delta_since_previous_snapshot"]["canonical_spot_price_change"] is None
    assert raw["history_delta_since_previous_snapshot"]["future_price_change"] is None


def test_oi_flow_price_leg_requires_fresh_twelvedata_status_on_both_snapshots():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "captured_at": "2026-12-11T10:00:00+00:00",
        "cfd_price": 4300.0,
        "price_source_status": {"source": "twelve_data", "status": "LIVE"},
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "cfd_price": 4305.0,
        "price_source_status": {"source": "twelve_data", "status": "STALE"},
        "future_price": 4500.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 160, "oiPut": 80}
            ]
        },
    }

    current = enrich_positioning(current, baseline)
    raw = enrich_intelligence(current, baseline)["raw_series"]
    event = raw["flow_hypotheses"]["events"][0]
    reference = raw["flow_hypotheses"]["price_change_reference"]

    assert event["positioning_state"] == "OI_EXPANSION"
    assert event["price_state"] == "UNKNOWN"
    assert reference["status"] == "TWELVEDATA_SPOT_NOT_FRESH"
    assert reference["price_change"] is None
