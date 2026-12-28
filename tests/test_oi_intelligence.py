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


def test_runtime_oi_pipeline_derives_delta_before_flow_hypotheses():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "captured_at": "2026-12-11T10:00:00+00:00",
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "future_price": 4305,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 160, "oiPut": 100}
            ]
        },
    }

    positioned = enrich_positioning(current, baseline)
    result = enrich_intelligence(positioned, baseline)
    raw = result["raw_series"]

    assert raw["oi_positioning_rows"][0]["oi_delta_call"] == 60
    assert raw["oi_positioning_rows"][0]["oi_delta_put"] == 20
    assert raw["flow_hypotheses"]["events"][0]["positioning_state"] == "OI_EXPANSION"
    assert (
        raw["flow_hypotheses"]["events"][0]["classification_type"]
        == "OBSERVED_PATTERN_NOT_SIGNED_FLOW"
    )
    assert raw["oi_positioning"]["baseline"]["available"] is True


def test_non_directional_oi_flow_labels_are_persisted_as_unknown_without_losing_evidence():
    from src.supabase_client import _oi_flow_event_row

    row = _oi_flow_event_row(
        {
            "strike": 3590,
            "label": "OI_UNCHANGED",
            "confidence": 0.0,
            "evidence": ["call_oi_unchanged", "put_oi_unchanged"],
            "limitations": ["OI does not identify the aggressor"],
        },
        snapshot_id=30,
        contract="OGF7",
    )

    assert row["label"] == "UNKNOWN"
    assert row["strike"] == 3590
    assert row["evidence"] == [
        "call_oi_unchanged", "put_oi_unchanged", {"source_classification": "OI_UNCHANGED"}
    ]
    assert any("OI_UNCHANGED" in item for item in row["limitations"])


def test_supported_directional_oi_flow_label_is_preserved():
    from src.supabase_client import _oi_flow_event_row

    row = _oi_flow_event_row(
        {"label": "SHORT_COVER", "evidence": [], "limitations": []},
        snapshot_id=30,
        contract="OGF7",
    )
    assert row["label"] == "SHORT_COVER"
