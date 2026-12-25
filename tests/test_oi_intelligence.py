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


def test_runtime_oi_pipeline_derives_delta_oi_before_flow_hypotheses():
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
    current = enrich_positioning(current, baseline)
    result = enrich_intelligence(current, baseline)
    raw = result["raw_series"]

    assert raw["oi_positioning_rows"][0]["oi_delta_call"] == 60
    assert raw["oi_positioning_rows"][0]["oi_delta_put"] == 20
    assert raw["flow_hypotheses"]["events"][0]["positioning_state"] == "OI_EXPANSION"
    assert raw["flow_hypotheses"]["events"][0]["classification_type"] == "OBSERVED_PATTERN_NOT_SIGNED_FLOW"


def test_oi_migration_does_not_reuse_the_same_increase_pool():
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
    assert sum(row["estimated_oi"] for row in shifts) == 100
    assert result["totals"]["call"]["matched_oi"] == 100
    assert result["totals"]["call"]["unmatched_decrease_oi"] == 100
    assert result["totals"]["call"]["unmatched_increase_oi"] == 0


def test_oi_price_co_movement_uses_the_same_snapshot_interval():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "captured_at": "2026-12-11T10:00:00+00:00",
        "future_price": 4300.0,
        "raw_series": {
            "oi_positioning_rows": [
                {"strike": 4300, "oiCall": 100, "oiPut": 80}
            ]
        },
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "future_price": 4305.0,
        "future_chg": -10.0,  # Daily/session change deliberately disagrees.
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
    assert event["price_state"] == "UP"
    assert event["label"] == "OI_EXPANSION_PRICE_UP"
    assert reference["price_change"] == 5.0
    assert reference["interval_seconds"] == 900
    assert reference["status"] == "VALID"


def test_oi_price_co_movement_is_unknown_when_snapshot_interval_is_too_long():
    from src.oi_positioning import enrich as enrich_positioning
    from src.oi_intelligence import enrich as enrich_intelligence

    baseline = {
        "captured_at": "2026-12-11T07:00:00+00:00",
        "future_price": 4300.0,
        "raw_series": {"oi_positioning_rows": [{"strike": 4300, "oiCall": 100, "oiPut": 80}]},
    }
    current = {
        "captured_at": "2026-12-11T10:15:00+00:00",
        "future_price": 4305.0,
        "future_chg": 20.0,
        "raw_series": {"oi_positioning_rows": [{"strike": 4300, "oiCall": 160, "oiPut": 80}]},
    }
    current = enrich_positioning(current, baseline)
    raw = enrich_intelligence(current, baseline)["raw_series"]

    event = raw["flow_hypotheses"]["events"][0]
    reference = raw["flow_hypotheses"]["price_change_reference"]
    assert event["positioning_state"] == "OI_EXPANSION"
    assert event["price_state"] == "UNKNOWN"
    assert event["label"] == "OI_EXPANSION"
    assert reference["status"] == "UNKNOWN"
    assert reference["price_change"] is None
