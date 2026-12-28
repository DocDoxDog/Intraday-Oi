from src.market_state import enrich_market_state, normalize_analyst_output


def _snapshot(captured_at, future, put, call, gex=-100.0, vol=20.0):
    return {
        "captured_at": captured_at,
        "future_price": future,
        "market_price": future - 3,
        "spot_price": future - 3,
        "cfd_price": future - 3,
        "basis_diff": 3.0,
        "price_conversion": {"basis_aligned": True, "source_age_seconds": 0, "basis_filter": {"outlier": False, "stale_futures": False}},
        "vol": vol,
        "raw_series": {
            "totals": {
                "open_interest_view_put": put,
                "open_interest_view_call": call,
                "open_interest_view_total": put + call,
                "oi_delta_put": 10,
                "oi_delta_call": 20,
                "oi_delta_total": 30,
                "churn": 5,
            },
            "gex": {
                "net_gex": gex,
                "call_wall": 4400,
                "put_wall": 4200,
                "gamma_flip": 4300,
                "call_gex_total": 1000,
                "put_gex_total": -1100,
                "rows": [
                    {"strike": 4150, "net_gex": -50},
                    {"strike": 4200, "net_gex": -100},
                    {"strike": 4250, "net_gex": 20},
                    {"strike": 4300, "net_gex": 30},
                    {"strike": 4400, "net_gex": 100},
                    {"strike": 4500, "net_gex": 80},
                ],
            },
        },
    }


def test_gamma_state_exposes_only_basis_aligned_cfd_rows():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    enrich_market_state(parsed, {})
    rows = parsed["raw_series"]["market_state"]["gamma"]["rows"]
    assert rows
    assert rows[0] == {"strike_futures": 4150.0, "strike_cfd": 4147.0, "net_gex": -50.0}

    parsed["price_conversion"]["basis_aligned"] = False
    enrich_market_state(parsed, {})
    assert parsed["raw_series"]["market_state"]["gamma"]["rows"] == []


def test_cfd_levels_are_normalized_from_futures():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    enrich_market_state(parsed, {})
    levels = parsed["raw_series"]["market_state"]["levels"]
    assert levels["resistance_main"] == 4397
    assert levels["support_main"] == 4197
    assert levels["resistance_current"] == 4397


def test_missing_cfd_never_reuses_futures_levels():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"market_price": None, "spot_price": None, "cfd_price": None, "basis_diff": None, "observed_at": "2026-10-02T13:00:00+00:00"})
    enrich_market_state(parsed, {})
    levels = parsed["raw_series"]["market_state"]["levels"]
    assert all(value is None for value in levels.values())


def test_flow_ratios_velocity_and_acceleration_are_deterministic():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 120, 260, gex=-80)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    hour = _snapshot("2026-10-02T12:00:00+00:00", 4290, 100, 220, gex=-120)
    two = _snapshot("2026-10-02T11:00:00+00:00", 4280, 90, 210, gex=-140)
    parsed = enrich_market_state(parsed, {"hour_ago": hour, "two_hours_ago": two})
    flow = parsed["raw_series"]["market_state"]["flow"]
    assert flow["call_put_oi_ratio"] == round(260 / 120, 6)
    assert flow["oi_velocity_per_hour"]["total"] == 60
    assert flow["oi_acceleration_per_hour2"]["total"] == 40


def test_history_summary_always_covers_three_horizons():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 120, 260)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    history = {
        "hour_ago": _snapshot("2026-10-02T12:00:00+00:00", 4290, 100, 220),
        "today": {
            "count": 3,
            "future_price_open": 4270,
            "vol_first": 19,
            "oi_first": {"oi_put": 90, "oi_call": 190, "oi_total": 280, "churn": 2, "gex_net": -50},
        },
        "yesterday": {
            "count": 5,
            "future_price_last": 4250,
            "vol_last": 18,
            "oi_last": {"oi_put": 80, "oi_call": 180, "oi_total": 260, "churn": 3, "gex_net": -20},
        },
    }
    parsed = enrich_market_state(parsed, history)
    summary = parsed["raw_series"]["market_state"]["history"]["summary"]
    assert "1H:" in summary
    assert "TODAY:" in summary
    assert "YESTERDAY:" in summary


def test_trade_plan_accepts_sparse_source_targets_but_needs_tp1():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    enrich_market_state(parsed, {})
    ai = normalize_analyst_output(
        parsed,
        {},
        {"analysis_status": "CONFIRMED", "bias": "WAIT", "trade_plan": {"status": "NO_TRADE"}},
    )
    trade = ai["trade_plan"]
    market_map = ai["market_map"]
    # The fixture has only one usable source target per side. That is enough
    # for a conditional roadmap; missing TP2/TP3 must remain UNKNOWN.
    assert trade["status"] == "CONDITIONAL"
    assert market_map["long_status"] == "CONDITIONAL"
    assert market_map["short_status"] == "CONDITIONAL"
    assert market_map["R1"] is not None
    assert market_map["S1"] is not None
    assert market_map["R2"] is None or market_map["R3"] is None
    # R/S describe significant structural context, not a nearest-strike
    # ladder. This fixture has only one significant downside node, so missing
    # S2/S3 must remain UNKNOWN instead of being filled from adjacent strikes.
    assert market_map["S2"] is None
    assert market_map["S3"] is None


def test_trade_plan_keeps_trigger_roadmap_without_source_tp1():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    # Remove every strike beyond both structural walls: there is no TP1,
    # but the Call/Put walls remain valid trigger/invalidation levels.
    parsed["raw_series"]["gex"]["rows"] = [
        {"strike": 4200, "net_gex": -100},
        {"strike": 4400, "net_gex": 100},
    ]
    enrich_market_state(parsed, {})
    ai = normalize_analyst_output(
        parsed,
        {},
        {"analysis_status": "CONFIRMED", "bias": "WAIT", "trade_plan": {"status": "NO_TRADE"}},
    )
    trade = ai["trade_plan"]
    market_map = ai["market_map"]
    assert trade["status"] == "CONDITIONAL"
    assert market_map["long_status"] == "CONDITIONAL"
    assert market_map["short_status"] == "CONDITIONAL"
    assert market_map["long_trigger"] == 4397.0
    assert market_map["short_trigger"] == 4197.0
    assert trade["long_tp1"] is None
    assert trade["short_tp1"] is None
    assert trade["execution_plan"]["long"]["state"] in {"WAIT", "ARMED", "TRIGGERED_WAIT_RISK_REWARD", "WAIT_LIQUIDITY_SWEEP"}
    assert trade["execution_plan"]["short"]["state"] in {"WAIT", "ARMED", "TRIGGERED_WAIT_RISK_REWARD", "WAIT_LIQUIDITY_SWEEP"}


def test_source_oi_change_churn_and_eod_are_exposed_separately():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 120, 260)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    parsed["raw_series"]["totals"].update({"oi_change_put": -70, "oi_change_call": -84, "oi_change_total": -154, "quikstrike_churn_put": 12.5, "quikstrike_churn_call": 8.5, "churn": 21.0})
    eod = _snapshot("2026-10-01T21:00:00+00:00", 4250, 100, 200)
    result = enrich_market_state(parsed, {"oi_baseline": eod})
    flow = result["raw_series"]["market_state"]["flow"]
    assert flow["oi_change_put"] == -70
    assert flow["oi_change_call"] == -84
    assert flow["oi_change_total"] == -154
    assert flow["source_churn_put"] == 12.5
    assert flow["source_churn_call"] == 8.5
    assert flow["source_churn_total"] == 21.0
    assert flow["eod_oi_put"] == 100
    assert flow["eod_oi_call"] == 200
    assert flow["eod_oi_total"] == 300


def test_decision_framework_requires_structure_and_trigger_before_direction():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 120, 260)
    parsed.update({
        "cfd_price": 4297, "basis_diff": 3,
        "observed_at": "2026-10-02T13:00:00+00:00",
        "technical_context": {
            "timeframes": {
                "h4": {"trend": "bearish"}, "h1": {"trend": "bearish"},
                "m15": {"trend": "bearish"}, "m5": {"trend": "bearish"}, "m1": {"trend": "bearish"},
            }
        },
    })
    enrich_market_state(parsed, {})
    framework = parsed["raw_series"]["market_state"]["decision_framework"]
    assert framework["steps"]["8_decision"] == "SHORT_CONDITIONAL"
    assert framework["steps"]["7_gates"]["htf_structure"] == "BEARISH"
    assert framework["steps"]["7_gates"]["trigger"] == "SHORT_LEVEL_REACHED"


def test_decision_framework_records_source_oi_change_separately_from_eod():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 120, 260)
    parsed.update({
        "cfd_price": 4297, "basis_diff": 3,
        "observed_at": "2026-10-02T13:00:00+00:00",
    })
    parsed["raw_series"]["totals"].update({
        "oi_change_put": -70, "oi_change_call": -84,
        "oi_change_total": -154, "quikstrike_churn_put": 12,
        "quikstrike_churn_call": 9, "churn": 21,
    })
    result = enrich_market_state(parsed, {})
    positioning = result["raw_series"]["market_state"]["decision_framework"]["steps"]["2_positioning"]
    assert positioning["source_oi_change"]["put"] == -70
    assert positioning["source_oi_change"]["call"] == -84
    assert positioning["churn"] == 21
    assert positioning["warning"].startswith("OI change/churn")

def test_market_map_exposes_gamma_band_location():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    enrich_market_state(parsed, {})
    ai = normalize_analyst_output(
        parsed,
        {},
        {"analysis_status": "CONFIRMED", "bias": "WAIT", "trade_plan": {"status": "NO_TRADE"}},
    )
    market_map = ai["market_map"]
    assert market_map["roles"]["long_trigger"] == "CALL_WALL_RECLAIM"
    assert market_map["roles"]["long_support_trigger"] == "PUT_WALL_REACTION"
    assert market_map["roles"]["short_trigger"] == "PUT_WALL_BREAKDOWN"
    assert market_map["location_state"] == "INSIDE_GAMMA_BAND"




def test_trade_plan_uses_nearest_structural_invalidation_not_distant_opposite_wall():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({"cfd_price": 4297, "basis_diff": 3, "observed_at": "2026-10-02T13:00:00+00:00"})
    enrich_market_state(parsed, {})
    ai = normalize_analyst_output(
        parsed,
        {},
        {"analysis_status": "CONFIRMED", "bias": "SELL", "trade_plan": {"status": "CONDITIONAL"}},
    )
    trade = ai["trade_plan"]
    assert trade["long_trigger"] == 4397
    assert trade["long_stop"] == 4297
    assert trade["long_stop"] != 4197
    assert trade["short_trigger"] == 4197
    assert trade["short_stop"] == 4247
    assert trade["short_stop"] != 4397
    # Support-reaction execution is local to price. The distant Put Wall remains
    # available as structural context but is not promoted to a local trigger.
    assert trade["long_support_trigger"] is None
    assert ai["market_map"]["put_wall"] == 4197
    assert "long_support" in trade["execution_plan"]



def test_structural_direction_is_not_replaced_by_wait_when_execution_is_pending():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({
        "cfd_price": 4297,
        "basis_diff": 3,
        "observed_at": "2026-10-02T13:00:00+00:00",
        "technical_context": {
            "timeframes": {
                "h4": {
                    "trend": "bearish",
                    "prior_high": 4310,
                    "prior_low": 4200,
                    "sweep": "none",
                    "fibonacci": {"swing_high": 4310, "swing_low": 4200},
                },
                "h1": {
                    "trend": "bearish",
                    "prior_high": 4305,
                    "prior_low": 4210,
                    "sweep": "none",
                    "fibonacci": {"swing_high": 4305, "swing_low": 4210},
                },
                "m15": {
                    "trend": "bearish",
                    "prior_high": 4300,
                    "prior_low": 4250,
                    "sweep": "none",
                    "fibonacci": {"swing_high": 4300, "swing_low": 4250},
                },
                "m5": {
                    "trend": "bearish",
                    "prior_high": 4298,
                    "prior_low": 4260,
                    "sweep": "none",
                    "fibonacci": {"swing_high": 4298, "swing_low": 4260},
                },
                "m1": {"trend": "bearish", "prior_high": 4299, "prior_low": 4265, "sweep": "none", "fibonacci": {}},
            }
        },
    })
    enrich_market_state(parsed, {})
    ai = normalize_analyst_output(
        parsed,
        {},
        {"analysis_status": "DEVELOPING", "bias": "WAIT", "trade_plan": {"status": "NO_TRADE"}},
    )
    assert ai["bias"] == "BEARISH"
    assert ai["trade_plan"]["direction"] == "SELL"
    assert ai["trade_plan"]["status"] == "CONDITIONAL"
    assert ai["liquidity_story"]
    assert "กวาดสภาพคล่องฝั่งซื้อ" in ai["liquidity_story"]




def test_market_state_exposes_evidence_contract_and_data_health():
    parsed = _snapshot("2026-10-02T13:00:00+00:00", 4300, 100, 200)
    parsed.update({
        "cfd_price": 4297,
        "basis_diff": 3,
        "observed_at": "2026-10-02T13:00:00+00:00",
    })
    result = enrich_market_state(parsed, {})
    state = result["raw_series"]["market_state"]
    assert state["version"] == "market-state-v2"
    assert state["data_health"]["overall"] == "BLOCKED"
    assert state["data_health"]["fail_closed"] is True
    assert state["data_health"]["new_entries_allowed"] is False
    assert state["evidence_contract"]["DERIVED"]
    assert "dealer_gex_sign_convention" in state["evidence_contract"]["MODEL_ASSUMPTION"]
