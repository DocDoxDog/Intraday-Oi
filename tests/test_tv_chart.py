from io import BytesIO

from PIL import Image

from src.tv_chart import (
    _extract_oi_profile,
    _rebase_market_state_to_spot_reference,
    _rebase_setups_to_spot_reference,
    _spot_reference_price,
    extract_setups,
    render_tv_chart,
)


def _parsed():
    candles = [
        {
            "datetime": f"2026-12-09T{i // 4:02d}:{(i % 4) * 15:02d}:00Z",
            "open": 3740 + i * 0.35,
            "high": 3744 + i * 0.35,
            "low": 3737 + i * 0.35,
            "close": 3742 + i * 0.35,
        }
        for i in range(115)
    ]
    return {
        "observed_at": "2026-12-09T06:30:00+00:00",
        "cfd_price": 3754.40,
        "future_price": 3779.50,
        "basis_diff": 25.10,
        "vol": 37.03,
        "dte": 0.43,
        "technical_context": {"ohlcv": {"m15": candles, "h1": candles}},
        "raw_series": {
            "market_state": {
                "levels": {
                    "support_current": 3749.90,
                    "resistance_current": 3764.90,
                },
                "gamma": {
                    "call_wall": 3764.90,
                    "put_wall": 3749.90,
                    "gamma_flip": 3760.00,
                    "positive_concentrations": [
                        {"strike_cfd": 3768.0, "aggregate_gex": 50_000_000}
                    ],
                    "negative_concentrations": [
                        {"strike_cfd": 3742.0, "aggregate_gex": -45_000_000}
                    ],
                },
            },
            "strike_rows": [
                {"strike": 3770, "oiCall": 500, "oiPut": 100, "oiCallChange": 90, "oiPutChange": 20},
                {"strike": 3765, "oiCall": 295, "oiPut": 174, "oiCallChange": 93, "oiPutChange": 52},
                {"strike": 3755, "oiCall": 150, "oiPut": 300, "oiCallChange": -20, "oiPutChange": 40},
                {"strike": 3745, "oiCall": 100, "oiPut": 500, "oiCallChange": 10, "oiPutChange": -15},
            ],
        },
    }


def _ai():
    return {
        "trade_plan": {
            "execution_plan": {
                "pending_orders": [
                    {
                        "role": "PRIMARY",
                        "side": "LONG",
                        "order_type": "BUY_STOP",
                        "entry": 3764.90,
                        "stop": 3757.40,
                        "targets": [3774.90, 3784.90, 3794.90],
                        "rr": [1.33, 2.67, 4.00],
                    },
                    {
                        "role": "ALT",
                        "side": "SHORT",
                        "order_type": "SELL_STOP",
                        "entry": 3749.90,
                        "stop": 3757.40,
                        "targets": [3742.40, 3734.90],
                        "rr": [1.0, 2.0],
                    },
                ]
            }
        }
    }


def test_tv_chart_reads_only_canonical_execution_plan():
    parsed = _parsed()
    ai = _ai()
    setups = extract_setups(parsed, ai_result=ai)
    assert len(setups) == 2
    assert setups[0]["order_type"] == "BUY STOP"
    assert setups[1]["order_type"] == "SELL STOP"


def test_tv_chart_does_not_import_legacy_chart_modules():
    import inspect
    import src.tv_chart as tv_chart

    source = inspect.getsource(tv_chart)
    assert "from src.market_story_chart import" not in source
    assert "import src.market_story_chart" not in source
    assert "from src.volatility_profile_chart import" not in source
    assert "import src.volatility_profile_chart" not in source


def test_tv_chart_renders_high_resolution_two_axis_png():
    data = render_tv_chart(_parsed(), "m15", ai_result=_ai())
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.width >= 4000
    assert image.height >= 2400


def test_tv_chart_h1_uses_h1_bars_and_rejects_missing_timeframe():
    import pytest

    parsed = _parsed()
    assert render_tv_chart(parsed, "h1", ai_result=_ai())[:8] == b"\x89PNG\r\n\x1a\n"
    parsed["technical_context"]["ohlcv"]["h1"] = parsed["technical_context"]["ohlcv"]["h1"][:5]
    with pytest.raises(ValueError, match="TV_CHART_H1_NOT_ENOUGH_CANDLES"):
        render_tv_chart(parsed, "h1", ai_result=_ai())


def test_tv_chart_keeps_sub_one_r_pending_setup_for_visualisation():
    parsed = _parsed()
    ai = _ai()
    ai["trade_plan"]["execution_plan"]["pending_orders"][0]["rr"] = [0.33, 1.67, 3.0]
    ai["trade_plan"]["execution_plan"]["pending_orders"][0]["risk_status"] = "RR_BELOW_MIN"
    setups = extract_setups(parsed, ai_result=ai, min_rr=None)
    assert len(setups) == 2
    assert setups[0]["side"] == "LONG"
    assert setups[0]["risk_status"] == "RR_BELOW_MIN"
    assert setups[0]["confirmed"] is False


def test_tv_chart_uses_reference_history_and_future_lane_constants():
    import src.tv_chart as tv_chart
    assert tv_chart.BARS["m15"] == 115
    assert tv_chart.BARS["h1"] == 115
    assert tv_chart.FUTURE_SLOTS == 18


def test_tv_chart_filters_flat_dead_candles_before_latest_slice():
    from datetime import datetime, timedelta, timezone
    import src.tv_chart as tv_chart

    start = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
    rows = []
    for index in range(192):
        stamp = start + timedelta(minutes=15 * index)
        rows.append({
            "datetime": stamp.isoformat().replace("+00:00", "Z"),
            "open": 3740.0 + index * 0.1,
            "high": 3744.0 + index * 0.1,
            "low": 3737.0 + index * 0.1,
            "close": 3742.0 + index * 0.1,
            "volume": 1000 + index,
        })
    rows.insert(0, {
        "datetime": "2026-12-08T00:00:00Z",
        "open": 3600.0, "high": 3600.0, "low": 3600.0, "close": 3600.0,
    })
    rows.insert(1, {
        "datetime": "2026-12-08T00:15:00Z",
        "open": 3600.0, "high": 3600.0, "low": 3600.0, "close": 3600.0,
    })
    parsed = {"technical_context": {"ohlcv": {"m15": rows}}}
    candles = tv_chart._extract_candles(parsed, "m15", 115)
    assert len(candles) == 115
    assert all(not (c["high"] == c["low"] and c["open"] == c["close"]) for c in candles)

def test_tv_chart_oi_profile_is_right_anchored_and_both_bars_extend_left():
    import matplotlib.pyplot as plt
    from src.tv_chart import _draw_oi_profile

    fig, ax = plt.subplots()
    rows = [
        {"strike": 3800.0, "call": 500, "put": 300, "call_change": 20, "put_change": -10},
        {"strike": 3795.0, "call": 200, "put": 450, "call_change": -5, "put_change": 12},
    ]
    _draw_oi_profile(ax, rows, 3790.0, 3805.0)

    assert ax.get_xlim()[1] == 0.0
    bars = [patch for patch in ax.patches if patch.get_width() != 0]
    assert bars
    assert all(patch.get_width() < 0 for patch in bars)
    assert [label.get_text() for label in ax.get_yticklabels()] == ["3,790", "3,800", "3,810"]
    plt.close(fig)


def test_tv_chart_renders_risk_blocked_setup_in_future_lane():
    parsed = _parsed()
    ai = _ai()
    ai["trade_plan"]["execution_plan"]["pending_orders"][0]["rr"] = [0.33, 0.50, 1.0]
    ai["trade_plan"]["execution_plan"]["pending_orders"][0]["risk_status"] = "RR_BELOW_MIN"
    ai["trade_plan"]["execution_plan"]["state"] = "WAIT"
    data = render_tv_chart(parsed, "m15", ai_result=ai)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"


def test_tv_chart_uses_directional_oi_1sd_bounds():
    import src.tv_chart as tv_chart

    parsed = _parsed()
    parsed["raw_series"]["market_story_chart"] = {
        "oi_sd_lock": {
            "expected_range_lower": 3728.0,
            "expected_range_upper": 3785.0,
            "levels": {"-1SD": 3728.0, "+1SD": 3785.0},
        }
    }
    lower, upper = tv_chart._oi_1sd_bounds(parsed, 3754.4, 27.0)
    assert (lower, upper) == (3728.0, 3785.0)


def test_tv_chart_active_range_bounds_are_source_bound():
    import src.tv_chart as tv_chart

    state = {"range": {"low": 3749.9, "high": 3764.9}}
    assert tv_chart._active_range_bounds(state) == (3749.9, 3764.9)

def test_delivery_spot_snapshot_reanchors_oi_profile_to_live_spot():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "price": 3810.0,
        "analysis_cfd_price": 3754.4,
        "quality_status": "FRESH",
    }

    profile = _extract_oi_profile(parsed, basis=25.1)
    expected_basis = parsed["future_price"] - 3810.0
    expected_strikes = {
        round(row["strike"] - expected_basis, 5)
        for row in parsed["raw_series"]["strike_rows"]
    }
    actual_strikes = {round(row["strike"], 5) for row in profile}

    original_basis_strikes = {
        round(row["strike"] - 25.1, 5)
        for row in parsed["raw_series"]["strike_rows"]
    }
    assert actual_strikes == expected_strikes
    assert actual_strikes != original_basis_strikes


def test_delivery_spot_snapshot_rebases_oi_levels_and_gamma_zones():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "price": 3810.0,
        "analysis_cfd_price": 3754.4,
        "quality_status": "FRESH",
    }
    state = {
        "range": {"low": 3749.9, "high": 3764.9},
        "levels": {
            "resistance_current": 3764.9,
            "support_current": 3749.9,
            "gamma_wall_up_chain": [3764.9, 3770.0],
        },
        "gamma": {
            "call_wall": 3764.9,
            "positive_concentrations": [
                {"strike_futures": 3779.5, "strike_cfd": 3754.4, "aggregate_gex": 10.0}
            ],
            "rows": [{"strike": 3779.5, "net_gex": 10.0}],
        },
    }

    rebased = _rebase_market_state_to_spot_reference(state, parsed)

    assert rebased["levels"]["resistance_current"] == 3820.5
    assert rebased["levels"]["support_current"] == 3805.5
    assert rebased["levels"]["gamma_wall_up_chain"][0] == 3820.5
    assert rebased["gamma"]["call_wall"] == 3820.5
    assert rebased["gamma"]["positive_concentrations"][0]["strike_cfd"] == 3810.0
    assert rebased["range"] == {"low": 3805.5, "high": 3820.5}
    assert rebased["gamma"]["rows"][0]["strike"] == 3835.1
    assert state["levels"]["resistance_current"] == 3764.9
    assert state["range"]["low"] == 3749.9


def test_stale_delivery_spot_snapshot_is_not_used_as_live_chart_price():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "price": 3810.0,
        "analysis_cfd_price": 3754.4,
        "quality_status": "STALE",
    }

    assert _spot_reference_price(parsed) is None
    assert render_tv_chart(parsed, "m15", ai_result=_ai())[:8] == b"\x89PNG\r\n\x1a\n"

def test_chart_trade_plan_overlay_uses_same_delivery_spot_coordinate_system():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "price": 3810.0,
        "analysis_cfd_price": 3754.4,
        "quality_status": "MOVED_AFTER_ANALYSIS",
    }
    setups = [{
        "entry": 3758.0,
        "stop": 3750.0,
        "targets": [3770.0, 3780.0],
        "max_chase": 3760.0,
    }]

    rebased = _rebase_setups_to_spot_reference(setups, parsed)

    assert rebased[0]["entry"] == 3813.6
    assert rebased[0]["stop"] == 3805.6
    assert rebased[0]["targets"] == [3825.6, 3835.6]
    assert rebased[0]["max_chase"] == 3815.6
    assert setups[0]["entry"] == 3758.0


def test_chart_trade_plan_overlay_does_not_rebase_against_stale_spot():
    parsed = _parsed()
    parsed["delivery_price_snapshot"] = {
        "price": 3810.0,
        "analysis_cfd_price": 3754.4,
        "quality_status": "STALE",
    }
    setups = [{"entry": 3758.0, "stop": 3750.0, "targets": [3770.0]}]

    assert _rebase_setups_to_spot_reference(setups, parsed) == setups


def test_max_pain_reads_runtime_quant_metrics_and_converts_futures_to_cfd():
    from src.tv_chart import _max_pain_cfd

    state = {"quant_metrics": {"options_surface": {"max_pain": {"strike": 3780.0}}}}
    assert _max_pain_cfd(state, basis=25.1) == 3754.9


def test_chart_gutter_and_regime_labels_use_axes_fraction_not_data_margin():
    import matplotlib.pyplot as plt
    import src.tv_chart as tv_chart

    fig, ax = plt.subplots()
    try:
        ax.set_xlim(-tv_chart.LEFT_MARGIN, 130)
        ax.set_ylim(3600, 3900)
        tv_chart._gutter_pill(ax, 3750, "SD", "#fff", column=1)
        tv_chart._draw_regime_zones(
            ax,
            {"gamma": {"gamma_flip": 3750.0, "net_gex": 1_000_000}},
            3600.0,
            3900.0,
            3760.0,
        )

        x_positions = [annotation.xy[0] for annotation in ax.texts]
        assert x_positions[0] == 0.135
        assert x_positions[1:] == [0.015, 0.015]
        assert all(0.0 <= x < 1.0 for x in x_positions)
    finally:
        plt.close(fig)


def test_tv_chart_uses_only_fully_open_session_bars():
    import src.tv_chart as tv_chart
    parsed = _parsed()
    rows = parsed["technical_context"]["ohlcv"]["m15"]
    rows.extend([
        {"datetime":"2026-12-11T21:30:00Z","open":3790,"high":3792,"low":3789.5,"close":3791.5},
        {"datetime":"2026-12-11T21:45:00Z","open":3791.5,"high":3794,"low":3790.5,"close":3793},
        {"datetime":"2026-12-12T10:00:00Z","open":3793,"high":3810,"low":3780,"close":3805},
        {"datetime":"2026-12-13T23:15:00Z","open":3805,"high":3810,"low":3800,"close":3808},
    ])
    candles = tv_chart._extract_candles(parsed, "m15", 200)
    assert candles[-2]["datetime"] == "2026-12-11T21:30:00Z"
    assert candles[-1]["datetime"] == "2026-12-13T23:15:00Z"
    assert all(c["datetime"] not in {"2026-12-11T21:45:00Z","2026-12-12T10:00:00Z"} for c in candles)


def test_tv_chart_live_overlay_is_blocked_during_weekend_even_with_fresh_snapshot():
    import src.tv_chart as tv_chart

    parsed = _parsed()
    parsed["observed_at"] = "2026-12-13T22:55:00Z"
    parsed["delivery_price_snapshot"] = {
        "price": 3800.0,
        "market_timestamp": "2026-12-13T22:54:00Z",
        "received_at": "2026-12-13T22:54:05Z",
        "quality_status": "FRESH",
    }
    candles = [{
        "datetime": "2026-12-13T22:45:00Z",
        "open": 3791.5, "high": 3794.0, "low": 3790.5, "close": 3793.0,
    }]
    assert tv_chart._has_live_chart_quote(parsed, "m15", candles) is False

    parsed["observed_at"] = "2026-12-10T05:30:00Z"
    parsed["delivery_price_snapshot"]["market_timestamp"] = "2026-12-10T05:29:00Z"
    candles[0]["datetime"] = "2026-12-10T05:15:00Z"
    assert tv_chart._has_live_chart_quote(parsed, "m15", candles) is True



def test_tv_chart_preserves_and_draws_all_five_targets():
    import matplotlib.pyplot as plt
    from src.tv_chart import _draw_setup, _normalise_setup

    setup = _normalise_setup(
        {
            "side": "LONG",
            "entry": 100.0,
            "stop": 90.0,
            "targets": [110.0, 120.0, 130.0, 140.0, 150.0],
            "rr": [1.0, 2.0, 3.0, 4.0, 5.0],
        },
        "PRIMARY",
        min_rr=None,
    )
    assert setup is not None
    assert setup["targets"] == [110.0, 120.0, 130.0, 140.0, 150.0]

    fig, ax = plt.subplots()
    try:
        _draw_setup(ax, setup, 0, 10, 85, 155)
        labels = [item.get_text() for item in ax.texts]
        assert any(label.startswith("TP5 150.00") for label in labels)
    finally:
        plt.close(fig)


def test_tv_chart_fallback_target_fields_include_tp5():
    from src.tv_chart import _normalise_setup

    setup = _normalise_setup(
        {
            "side": "LONG",
            "entry": 100.0,
            "stop": 90.0,
            "tp1": 110.0,
            "tp2": 120.0,
            "tp3": 130.0,
            "tp4": 140.0,
            "tp5": 150.0,
        },
        "PRIMARY",
        min_rr=None,
    )
    assert setup is not None
    assert setup["targets"] == [110.0, 120.0, 130.0, 140.0, 150.0]


def test_tv_chart_price_window_keeps_tp5_visible():
    from src.tv_chart import _price_window

    candles = [{"low": 98.0, "high": 102.0, "close": 100.0} for _ in range(40)]
    setup = {"entry": 101.0, "stop": 95.0, "targets": [110.0, 120.0, 130.0, 140.0, 180.0]}
    low, high = _price_window(candles, 100.0, None, [setup], timeframe="m15")
    assert low <= 95.0
    assert high >= 180.0


def test_gamma_blocks_use_muted_low_opacity_fills():
    import matplotlib.pyplot as plt
    from src.tv_chart import _draw_gamma_blocks, GAMMA_POS_SOFT, GAMMA_NEG_SOFT

    fig, ax = plt.subplots()
    try:
        _draw_gamma_blocks(
            ax,
            {
                "gamma": {
                    "positive_concentrations": [{"strike_cfd": 105.0, "aggregate_gex": 10.0}],
                    "negative_concentrations": [{"strike_cfd": 95.0, "aggregate_gex": -10.0}],
                }
            },
            80.0,
            120.0,
        )
        spans = [patch for patch in ax.patches if patch.get_alpha() is not None]
        assert len(spans) == 2
        assert all(collection.get_alpha() <= 0.12 for collection in spans)
        assert GAMMA_POS_SOFT != "#22c55e"
        assert GAMMA_NEG_SOFT != "#ef4444"
    finally:
        plt.close(fig)


def test_price_revalidation_hides_new_candidate_but_keeps_locked_pending_plan():
    from src.trade_plan_engine import apply_active_trade_state

    parsed = _parsed()
    ai = _ai()
    execution = ai["trade_plan"]["execution_plan"]
    execution["state"] = "WAIT"
    execution["trade_permission"] = "WAIT_PRICE_REVALIDATION"

    assert extract_setups(parsed, ai_result=ai, min_rr=None) == []

    active = {
        "plan_id": "original-sell-limit",
        "status": "PENDING",
        "side": "SHORT",
        "route": "SHORT_REJECTION",
        "order_type": "SELL_LIMIT",
        "entry": 3690.77,
        "original_stop": 3695.77,
        "active_stop": 3695.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "rr": [1.0, 2.0, 2.75, 3.0, 5.0],
        "origin_as_of": "2026-12-17T06:32:00+00:00",
        "expires_at_ict": "17 Dec 2026 14:15",
    }
    locked = apply_active_trade_state(execution, active)
    ai["trade_plan"]["execution_plan"] = locked

    setups = extract_setups(parsed, ai_result=ai, min_rr=None)
    assert len(setups) == 1
    assert setups[0]["side"] == "SHORT"
    assert setups[0]["order_type"] == "SELL LIMIT"
    assert setups[0]["entry"] == 3690.77
    assert setups[0]["stop"] == 3695.77
    assert setups[0]["targets"] == [3685.77, 3680.77, 3677.02, 3675.77, 3665.77]
