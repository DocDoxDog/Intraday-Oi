from src.market_story_chart import render_market_story_chart


def test_trend_price_window_is_asymmetric():
    from src.market_story_chart import _trend_price_window

    assert _trend_price_window(3760.0, "bullish") == (3698.0, 3853.0)
    assert _trend_price_window(3760.0, "bearish") == (3667.0, 3822.0)
    assert _trend_price_window(3760.0, "neutral") == (3682.5, 3837.5)


def test_chart_trend_prefers_aligned_htf_then_m15():
    from src.market_story_chart import _chart_trend_direction

    parsed = {
        "technical_context": {
            "timeframes": {
                "h4": {"trend": "bullish"},
                "h1": {"trend": "bullish"},
                "m15": {"trend": "bearish"},
            }
        }
    }
    assert _chart_trend_direction(parsed) == "bullish"

    parsed["technical_context"]["timeframes"]["h1"]["trend"] = "bearish"
    assert _chart_trend_direction(parsed) == "bearish"


def test_market_story_chart_renders_latest_dark_layered_png():
    parsed = {
        "cfd_price": 3760.0,
        "future_price": 3780.0,
        "basis_diff": 20.0,
        "vol": 22.34,
        "dte": 0.47,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": f"2026-12-0{5 + (i // 24)}T{(i * 15) % 60:02d}:00:00Z",
                        "open": 3740 + i * 0.35,
                        "high": 3744 + i * 0.35,
                        "low": 3737 + i * 0.35,
                        "close": 3742 + i * 0.35,
                    }
                    for i in range(0, 96)
                ],
                "h1": [
                    {
                        "datetime": f"2026-12-0{3 + (i // 24)}T{i % 24:02d}:00:00Z",
                        "open": 3720 + i,
                        "high": 3728 + i,
                        "low": 3718 + i,
                        "close": 3724 + i,
                    }
                    for i in range(0, 72)
                ]
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {
                    "call_wall": 3770,
                    "put_wall": 3710,
                    "gamma_flip": 3740,
                }
            },
            "market_psychology": {
                "state": "FAILED_BREAKOUT",
                "walls": {"call_wall": 3770, "put_wall": 3710, "gamma_flip": 3740},
                "wall_events": [
                    {
                        "time": "2026-12-05T18:00:00Z",
                        "wall": "CALL WALL",
                        "level": 3770,
                        "reaction": "REJECT_UP",
                    },
                    {
                        "time": "2026-12-06T06:00:00Z",
                        "wall": "PUT WALL",
                        "level": 3710,
                        "reaction": "ACCEPT_DOWN",
                    },
                ],
                "squeeze": {"status": "SQUEEZE_FAILURE", "score": 3},
            },
            "strike_rows": [
                {"strike": 3740, "oiCall": 500, "oiPut": 100, "oiCallChange": 50, "oiPutChange": 10},
                {"strike": 3760, "oiCall": 200, "oiPut": 400, "oiCallChange": -20, "oiPutChange": 40},
                {"strike": 3780, "oiCall": 700, "oiPut": 300, "oiCallChange": 70, "oiPutChange": 30},
            ],
        },
    }

    data = render_market_story_chart(parsed)

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 20_000

    from PIL import Image
    from io import BytesIO

    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.width >= 4000
    assert image.height >= 2400
    r, g, b = image.getpixel((20, 20))
    assert r < 40 and g < 50 and b < 45


def test_market_story_chart_accepts_canonical_current_boundaries_and_psychology_events():
    parsed = {
        "cfd_price": 3769.6,
        "future_price": 3797.2,
        "basis_diff": 27.6,
        "vol": 22.28,
        "dte": 0.45,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": f"2026-12-0{5 + (i // 24)}T{(i * 15) % 60:02d}:00:00Z",
                        "open": 3740 + i * 0.35,
                        "high": 3744 + i * 0.35,
                        "low": 3737 + i * 0.35,
                        "close": 3742 + i * 0.35,
                    }
                    for i in range(0, 96)
                ],
                "h1": [
                    {
                        "datetime": f"2026-12-0{3 + (i // 24)}T{i % 24:02d}:00:00Z",
                        "open": 3720 + i,
                        "high": 3728 + i,
                        "low": 3718 + i,
                        "close": 3724 + i,
                    }
                    for i in range(0, 72)
                ]
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {
                    "call_wall": 3772.4,
                    "put_wall": 3772.4,
                    "gamma_flip": 3769.0,
                },
                "levels": {
                    "support_current": 3767.4,
                    "resistance_current": 3772.4,
                },
            },
            "market_psychology": {
                "state": "FAILED_BREAKOUT",
                "wall_events": [
                    {"time": "2026-12-06T04:00:00Z", "wall": "CALL WALL", "level": 3772.4, "reaction": "REJECT_UP"},
                ],
                "squeeze": {"status": "SQUEEZE_FAILURE"},
            },
            "strike_rows": [
                {"strike": 3740, "oiCall": 500, "oiPut": 100},
                {"strike": 3760, "oiCall": 200, "oiPut": 400},
                {"strike": 3780, "oiCall": 700, "oiPut": 300},
            ],
        },
    }

    data = render_market_story_chart(parsed)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 20_000


def test_market_story_chart_ignores_m5_as_a_separate_subplot():
    parsed = {
        "cfd_price": 3795.73,
        "future_price": 3813.60,
        "basis_diff": 17.87,
        "vol": 22.35,
        "dte": 0.41,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": f"2026-12-07T{i // 4:02d}:{(i % 4) * 15:02d}:00Z",
                        "open": 3780 + i * 0.15,
                        "high": 3783 + i * 0.15,
                        "low": 3778 + i * 0.15,
                        "close": 3781 + i * 0.15,
                    }
                    for i in range(64)
                ],
                "m5": [
                    {
                        "datetime": f"2026-12-07T12:{(i * 5) % 60:02d}:00Z",
                        "open": 3790 + i * 0.04,
                        "high": 3792 + i * 0.04,
                        "low": 3788 + i * 0.04,
                        "close": 3791 + i * 0.04,
                    }
                    for i in range(72)
                ],
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {"call_wall": 3820, "put_wall": 3782.13, "gamma_flip": 3767.13},
                "levels": {"support_current": 3767.13, "resistance_current": 3782.13},
            },
            "market_psychology": {
                "state": "BREAK_ACCEPT_UP",
                "wall_events": [],
                "structure_events": [
                    {"time": "2026-12-07T12:40:00Z", "level": 3794.0, "event": "BOS"}
                ],
                "squeeze": {"status": "DEVELOPING"},
            },
            "strike_rows": [
                {"strike": 3780, "oiCall": 244, "oiPut": 61, "oiCallChange": 84, "oiPutChange": 46},
                {"strike": 3795, "oiCall": 68, "oiPut": 61, "oiCallChange": 66, "oiPutChange": 6},
                {"strike": 3820, "oiCall": 244, "oiPut": 0, "oiCallChange": 84, "oiPutChange": 0},
                {"strike": 3765, "oiCall": 20, "oiPut": 119, "oiCallChange": 4, "oiPutChange": 55},
            ],
        },
    }
    data = render_market_story_chart(parsed)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 25_000


def test_market_story_chart_prefers_m15_when_available():
    parsed = {
        "cfd_price": 3795.73,
        "future_price": 3813.60,
        "basis_diff": 17.87,
        "vol": 22.35,
        "dte": 0.41,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": f"2026-12-07T{i // 4:02d}:{(i % 4) * 15:02d}:00Z",
                        "open": 3780 + i * 0.15,
                        "high": 3783 + i * 0.15,
                        "low": 3778 + i * 0.15,
                        "close": 3781 + i * 0.15,
                    }
                    for i in range(96)
                ]
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {"call_wall": 3820, "put_wall": 3782.13, "gamma_flip": 3767.13},
                "levels": {"support_current": 3767.13, "resistance_current": 3782.13},
            },
            "market_psychology": {
                "state": "BREAK_ACCEPT_UP",
                "squeeze": {"status": "DEVELOPING"},
                "wall_events": [{"time": "2026-12-07T08:45:00Z", "level": 3782.13, "reaction": "ACCEPT_UP"}],
                "structure_events": [{"time": "2026-12-07T08:30:00Z", "level": 3790, "event": "BOS"}],
            },
            "strike_rows": [
                {"strike": 3780, "oiCall": 244, "oiPut": 61, "oiCallChange": 84, "oiPutChange": 46},
                {"strike": 3795, "oiCall": 68, "oiPut": 61, "oiCallChange": 66, "oiPutChange": 6},
                {"strike": 3820, "oiCall": 244, "oiPut": 0, "oiCallChange": 84, "oiPutChange": 0},
                {"strike": 3765, "oiCall": 20, "oiPut": 119, "oiCallChange": 4, "oiPutChange": 55},
            ],
        },
    }
    data = render_market_story_chart(parsed)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 25_000


def test_market_story_chart_uses_exact_300_dollar_context():
    from src.market_story_chart import _fixed_300_window

    candles = [
        {"high": 3800.0, "low": 3700.0},
        {"high": 3780.0, "low": 3720.0},
    ]
    low, high = _fixed_300_window(candles, 3760.0)
    assert high - low == 300.0
    assert low == 3600.0
    assert high == 3900.0


def test_market_story_chart_prefers_locked_oi_sd_snapshot():
    from src.market_story_chart import _chart_oi_sd

    live = {
        "status": "VALID",
        "mean": 3760.0,
        "std": 10.0,
        "levels": {"-3SD": 3730.0, "+3SD": 3790.0},
    }
    parsed = {
        "raw_series": {
            "market_story_chart": {
                "oi_sd_lock": {
                    "status": "LOCKED",
                    "source": "test",
                    "levels": {"-3SD": 3500.0, "+3SD": 4100.0},
                }
            }
        }
    }
    out = _chart_oi_sd(parsed, live)
    assert out["status"] == "LOCKED_3SD"
    assert out["levels"]["-3SD"] == 3500.0
    assert out["levels"]["+3SD"] == 4100.0
    assert out["lock_source"] == "test"


def test_market_story_chart_can_render_pending_setup(monkeypatch):
    import matplotlib.pyplot as plt
    from src.market_story_chart import _render_trade_setup

    fig, ax = plt.subplots()
    plan = {
        "primary_setup": {
            "side": "SHORT",
            "state": "ARMED",
            "execution_ready": False,
            "trigger": 3780.0,
            "stop": 3790.0,
            "targets": [3760.0, 3740.0],
        }
    }
    out = _render_trade_setup(ax, plan, 3700.0, 3900.0, 64)
    plt.close(fig)
    assert out["pending"] is True
    assert out["side"] == "SHORT"
    assert out["trigger"] == 3780.0


def test_market_story_chart_shows_gamma_blocks_without_technical_indicators():
    from src.market_story_chart import _draw_gamma_blocks
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    gamma = {
        "positive_concentrations": [
            {"strike_cfd": 3780.0, "aggregate_gex": 50_000_000},
            {"strike_cfd": 3790.0, "aggregate_gex": 40_000_000},
        ],
        "negative_concentrations": [
            {"strike_cfd": 3740.0, "aggregate_gex": -60_000_000},
        ],
    }
    _draw_gamma_blocks(ax, gamma, 3600.0, 3900.0)
    assert len(ax.patches) >= 3
    labels = [getattr(t, "get_text", lambda: "")() for t in ax.texts]
    assert any("+GAMMA BLOCK" in label for label in labels)
    assert any("-GAMMA BLOCK" in label for label in labels)
    plt.close(fig)


def test_market_story_trade_overlay_supports_four_targets_and_pending_order():
    import matplotlib.pyplot as plt
    from src.market_story_chart import _render_trade_order
    fig, ax = plt.subplots()
    out = _render_trade_order(
        ax,
        {
            "side": "LONG",
            "order_type": "BUY_STOP",
            "entry": 3768.34,
            "stop": 3758.34,
            "targets": [3778.34, 3788.34, 3798.34, 3808.34],
            "rr": [1.0, 2.0, 3.0, 4.0],
        },
        3700.0, 3850.0, 64
    )
    assert out["order_type"] == "BUY_STOP"
    assert len(out["targets"]) == 4
    labels = [t.get_text() for t in ax.texts]
    assert any("TP4" in label for label in labels)
    assert any("BUY STOP" in label for label in labels)  # displayed as "BUY STOP 3,768.34"
    plt.close(fig)


def test_locked_oi_sd_chart_exposes_mean_and_all_bands():
    from src.market_story_chart import _chart_oi_sd
    out = _chart_oi_sd(
        {
            "raw_series": {
                "market_story_chart": {
                    "oi_sd_lock": {
                        "status": "LOCKED",
                        "levels": {"-3SD": 3500.0, "+3SD": 4100.0},
                    }
                }
            }
        },
        {"status": "VALID", "mean": 3800.0, "std": 80.0, "levels": {
            "-3SD": 3560.0, "+3SD": 4040.0,
        }},
    )
    assert out["levels"]["-3SD"] == 3500.0
    assert out["levels"]["+3SD"] == 4100.0
    assert out["levels"]["-2SD"] is not None
    assert out["levels"]["-1SD"] is not None
    assert out["levels"]["+1SD"] is not None
    assert out["levels"]["+2SD"] is not None
    assert out["mean"] is not None

def test_profile_rows_can_be_compacted_for_readability():
    from src.market_story_chart import _pick_profile_rows

    rows = [{"strike": 3700 + i * 5, "call": i, "put": 20 - i} for i in range(31)]
    out = _pick_profile_rows(rows, 3775.0, max_rows=22)
    assert len(out) == 22
    assert out == sorted(out, key=lambda row: row["strike"])


def test_reference_style_profile_keeps_every_populated_strike_in_window():
    from src.market_story_chart import _profile_rows_for_chart

    rows = [
        {"strike": 3700 + i * 5, "call": 100 + i, "put": 200 - i}
        for i in range(31)
    ]
    out = _profile_rows_for_chart(rows, 3700.0, 3850.0)
    assert len(out) == 31
    assert [row["strike"] for row in out] == sorted(row["strike"] for row in out)


def test_reference_style_profile_excludes_strikes_outside_window_without_thinning_inside():
    from src.market_story_chart import _profile_rows_for_chart

    rows = [
        {"strike": 3600.0, "call": 900, "put": 900},
        {"strike": 3700.0, "call": 10, "put": 20},
        {"strike": 3750.0, "call": 20, "put": 30},
        {"strike": 3800.0, "call": 30, "put": 40},
        {"strike": 3900.0, "call": 1000, "put": 1000},
    ]
    out = _profile_rows_for_chart(rows, 3700.0, 3800.0)
    assert [row["strike"] for row in out] == [3700.0, 3750.0, 3800.0]


def test_oi_profile_font_sizes_adapt_to_dense_strike_ladders():
    from src.market_story_chart import _oi_profile_font_sizes

    assert _oi_profile_font_sizes(20) == (5.4, 5.8)
    assert _oi_profile_font_sizes(40) == (4.9, 5.3)
    assert _oi_profile_font_sizes(55) == (4.4, 4.9)


def test_oi_wall_candidates_detect_multiple_local_concentrations():
    from src.market_story_chart import _oi_wall_candidates

    rows = [
        {"strike": 3750.0, "call": 20, "put": 500},
        {"strike": 3760.0, "call": 30, "put": 180},
        {"strike": 3770.0, "call": 700, "put": 80},
        {"strike": 3780.0, "call": 420, "put": 60},
        {"strike": 3790.0, "call": 900, "put": 40},
        {"strike": 3800.0, "call": 300, "put": 30},
        {"strike": 3810.0, "call": 100, "put": 20},
    ]
    calls = _oi_wall_candidates(rows, 3765.0, "call", limit=5)
    puts = _oi_wall_candidates(rows, 3765.0, "put", limit=5)

    assert 3770.0 in calls
    assert 3790.0 in calls
    assert 3750.0 in puts


def test_gamma_fallback_can_expose_negative_gex_without_prebuilt_concentrations():
    from src.market_story_chart import _gamma_concentration_fallback

    rows = {
        "rows": [
            {"strike": 3780.0, "net_gex": 50_000_000},
            {"strike": 3760.0, "net_gex": -80_000_000},
            {"strike": 3740.0, "net_gex": -30_000_000},
        ]
    }
    negative = _gamma_concentration_fallback(rows, 3700.0, 3800.0, positive=False)
    assert negative
    assert negative[0]["strike_cfd"] == 3760.0


def test_trade_plan_prepares_boundary_pending_orders_when_inside_range():
    from src.trade_plan_engine import build_trade_execution_plan

    state = {
        "price": {"cfd": 3772.59},
        "levels": {
            "support_current": 3767.59,
            "resistance_current": 3777.59,
            "resistance_far": 3782.59,
            "support_deep": 3762.59,
            "gamma_wall_up_chain": [3782.59, 3802.59],
            "gamma_wall_down_chain": [3762.59, 3702.59],
        },
        "decision": {"structural_bias": "MIXED"},
        "technical": {
            "m5": {"trend": "neutral", "atr14": 5.0},
            "m15": {"trend": "neutral"},
            "h1": {"trend": "neutral"},
            "h4": {"trend": "neutral"},
        },
        "order_flow": {"book": {"spread": 0.5}},
        "action_zones": {"setups": {}},
    }

    plan = build_trade_execution_plan(state)
    assert plan["trade_permission"] == "PLACE_PENDING_ORDERS"
    assert len(plan["pending_orders"]) == 2
    assert {x["order_type"] for x in plan["pending_orders"]} == {"BUY_STOP", "SELL_STOP"}
    buy = next(x for x in plan["pending_orders"] if x["order_type"] == "BUY_STOP")
    sell = next(x for x in plan["pending_orders"] if x["order_type"] == "SELL_STOP")
    assert buy["entry"] == 3777.59
    assert buy["stop"] == 3772.59
    assert buy["targets"][:2] == [3782.59, 3802.59]
    assert sell["entry"] == 3767.59
    assert sell["stop"] == 3772.59
    assert sell["targets"][:2] == [3762.59, 3702.59]


def test_chart_labels_are_clamped_inside_price_bounds():
    from src.market_story_chart import _label_y

    assert _label_y(3600.0, 3600.0, 3900.0) > 3600.0
    assert _label_y(3900.0, 3600.0, 3900.0) < 3900.0
    assert _label_y(3750.0, 3600.0, 3900.0) == 3750.0


def _h1_parsed(n_h1=72, n_m15=0):
    return {
        "cfd_price": 3760.0, "future_price": 3780.0, "basis_diff": 20.0, "vol": 22.0, "dte": 0.4,
        "technical_context": {"ohlcv": {
            "h1": [{"datetime": f"2026-12-0{3 + (i // 24)}T{i % 24:02d}:00:00Z",
                    "open": 3700 + i, "high": 3708 + i, "low": 3694 + i, "close": 3704 + i}
                   for i in range(n_h1)],
            "m15": [{"datetime": f"2026-12-04T{(i // 4) % 24:02d}:{(i % 4) * 15:02d}:00Z",
                     "open": 3740 + i * 0.3, "high": 3744 + i * 0.3, "low": 3737 + i * 0.3, "close": 3742 + i * 0.3}
                    for i in range(n_m15)],
        }},
        "raw_series": {"strike_rows": [
            {"strike": 3760 + 20 + k * 5, "oiCall": 10 + k, "oiPut": 5 + k} for k in range(-20, 20)
        ]},
    }


def test_market_story_h1_page_renders_and_requires_h1_candles():
    import pytest
    from src.market_story_chart import render_market_story_chart as render

    assert render(_h1_parsed(), "h1")[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(ValueError, match="MARKET_STORY_H1_NO_OHLC"):
        render(_h1_parsed(n_h1=5, n_m15=60), "h1")
    with pytest.raises(ValueError, match="UNSUPPORTED_TIMEFRAME"):
        render(_h1_parsed(), "m5")


def test_h1_window_holds_candles_and_is_capped_at_300():
    from src.market_story_chart import _h1_price_window

    candles = [{"high": 3800.0, "low": 3700.0}, {"high": 3790.0, "low": 3720.0}]
    low, high = _h1_price_window(candles, 3760.0, "neutral")
    assert low <= 3700.0 and high >= 3800.0 and high - low <= 300.0

    wide = [{"high": 4200.0, "low": 3400.0}]
    low, high = _h1_price_window(wide, 3760.0, "neutral")
    assert round(high - low) == 300 and low < 3760.0 < high


def test_render_market_story_charts_returns_m15_and_optional_h1():
    from src.market_story_chart import render_market_story_charts

    both = render_market_story_charts(_h1_parsed(n_h1=72, n_m15=60))
    assert set(both) == {"m15", "h1"}
    only_m15 = render_market_story_charts(_h1_parsed(n_h1=3, n_m15=60))
    assert set(only_m15) == {"m15"}


def test_trade_scenarios_draw_boxes_with_risk_and_r_multiples():
    import matplotlib.pyplot as plt
    from src.market_story_chart import _render_pending_orders, _trade_lane_count, _trade_room

    plan = {"pending_orders": [
        {"role": "PRIMARY", "side": "SHORT", "order_type": "SELL_LIMIT", "entry": 4042.61,
         "stop": 4047.61, "targets": [4027.61, 4022.61, 4007.61], "rr": [3.0, 4.0, 7.0]},
        {"role": "ALTERNATIVE", "side": "LONG", "order_type": "BUY_STOP", "entry": 4042.61,
         "stop": 4037.61, "targets": [4057.61, 4067.61, 4076.70], "rr": [3.0, 5.0, 6.8]},
    ]}
    assert _trade_lane_count(plan) == 2
    assert _trade_lane_count({}) == 0 and _trade_room(60, 0) == 0.0
    fig, ax = plt.subplots()
    out = _render_pending_orders(ax, plan, 3950.0, 4150.0, 60)
    labels = [t.get_text() for t in ax.texts]
    plt.close(fig)
    assert len(out) == 2
    assert "PRIMARY SHORT" in labels and "ALT LONG" in labels
    assert any(l.startswith("SL 4,047.61 (5.0)") for l in labels)
    assert any("TP1 4,027.61" in l and "3.00R" in l for l in labels)
    assert any("TP3 4,007.61" in l and "7.0R" in l for l in labels)


def test_market_story_chart_uses_one_integrated_oi_profile_not_a_separate_positioning_table(monkeypatch):
    from matplotlib.figure import Figure

    original_add_axes = Figure.add_axes
    created = []

    def tracked_add_axes(self, *args, **kwargs):
        ax = original_add_axes(self, *args, **kwargs)
        created.append(ax)
        return ax

    monkeypatch.setattr(Figure, "add_axes", tracked_add_axes)

    parsed = {
        "cfd_price": 3760.0,
        "future_price": 3780.0,
        "basis_diff": 20.0,
        "vol": 22.34,
        "dte": 0.47,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": f"2026-12-08T{i // 4:02d}:{(i % 4) * 15:02d}:00Z",
                        "open": 3740 + i * 0.2,
                        "high": 3743 + i * 0.2,
                        "low": 3738 + i * 0.2,
                        "close": 3741 + i * 0.2,
                    }
                    for i in range(60)
                ]
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {"call_wall": 3775, "put_wall": 3745, "gamma_flip": 3760},
                "levels": {"support_current": 3745, "resistance_current": 3775},
            },
            "market_psychology": {
                "state": "OBSERVE",
                "squeeze": {"status": "NOT_CONFIRMED"},
            },
            "strike_rows": [
                {"strike": 3745, "oiCall": 120, "oiPut": 80, "oiCallChange": 10, "oiPutChange": 20},
                {"strike": 3760, "oiCall": 240, "oiPut": 160, "oiCallChange": 30, "oiPutChange": 15},
                {"strike": 3775, "oiCall": 420, "oiPut": 90, "oiCallChange": 55, "oiPutChange": 8},
            ],
        },
    }

    data = render_market_story_chart(parsed)

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(created) == 2


def test_market_story_chart_prefers_canonical_execution_plan(monkeypatch):
    import src.market_story_chart as chart

    parsed = _h1_parsed(n_h1=72, n_m15=60)
    parsed["raw_series"]["canonical_execution_plan"] = {
        "pending_orders": [{
            "role": "PRIMARY", "side": "LONG", "order_type": "BUY_STOP",
            "entry": 3765.0, "stop": 3760.0, "targets": [3770.0], "rr": [1.0],
        }]
    }
    monkeypatch.setattr(
        chart,
        "build_trade_execution_plan",
        lambda state: (_ for _ in ()).throw(AssertionError("chart recomputed execution plan")),
    )
    out = chart.render_market_story_chart(parsed, "m15")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"


def test_last_available_ohlc_keeps_material_weekend_bars_and_drops_tiny_closed_placeholders():
    from src.volatility_profile_chart import _cfd_ohlcv

    parsed = {
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": "2026-12-11T21:15:00Z",  # Saturday 04:15 ICT, tiny synthetic bar
                        "open": 3790.0, "high": 3790.1, "low": 3790.0, "close": 3790.1,
                    },
                    {
                        "datetime": "2026-12-11T21:30:00Z",  # Saturday 04:30 ICT, material move
                        "open": 3790.0, "high": 3792.0, "low": 3789.5, "close": 3791.5,
                    },
                    {
                        "datetime": "2026-12-13T03:00:00Z",  # Sunday 10:00 ICT source bar
                        "open": 3791.5, "high": 3794.0, "low": 3790.5, "close": 3793.0,
                    },
                ]
            }
        }
    }

    bars = _cfd_ohlcv(parsed, timeframe="m15", limit=10)

    assert [bar["datetime"] for bar in bars] == [
        "2026-12-11T21:30:00Z",
        "2026-12-13T03:00:00Z",
    ]


def test_market_story_live_overlay_requires_fresh_quote_recent_bar_and_open_session():
    from src.market_story_chart import _has_live_market_bar

    candles = [{"datetime": "2026-12-10T04:00:00Z", "close": 3790.0}]
    open_session = {
        "observed_at": "2026-12-10T04:15:00Z",
        "delivery_price_snapshot": {"quality_status": "FRESH"},
    }
    assert _has_live_market_bar(open_session, "m15", candles) is True

    weekend = {
        "observed_at": "2026-12-13T03:05:00Z",
        "delivery_price_snapshot": {"quality_status": "FRESH"},
    }
    weekend_candle = [{"datetime": "2026-12-13T03:00:00Z", "close": 3790.0}]
    assert _has_live_market_bar(weekend, "m15", weekend_candle) is False

    stale_feed = {
        "observed_at": "2026-12-13T03:05:00Z",
        "delivery_price_snapshot": {"quality_status": "STALE"},
    }
    assert _has_live_market_bar(stale_feed, "m15", weekend_candle) is False
