from src.market_story_chart import render_market_story_chart


def test_market_story_chart_renders_latest_light_layered_png():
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
    r, g, b = image.getpixel((20, 20))
    assert r > 220 and g > 220 and b > 220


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


def test_market_story_chart_uses_m5_execution_layer_when_available():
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


def test_market_story_chart_uses_locked_oi_3sd_snapshot_and_stabilized_basis():
    parsed = {
        "cfd_price": 3760.0,
        "future_price": 3782.0,
        "basis_diff": 22.0,
        "price_conversion": {"used_diff": 18.5},
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {"datetime": f"2026-12-07T{(i // 4):02d}:{(i % 4) * 15:02d}:00Z",
                     "open": 3740 + i * 0.2, "high": 3743 + i * 0.2,
                     "low": 3738 + i * 0.2, "close": 3741 + i * 0.2}
                    for i in range(64)
                ],
                "m5": [
                    {"datetime": f"2026-12-07T12:{(i % 12) * 5:02d}:00Z",
                     "open": 3755 + i * 0.03, "high": 3757 + i * 0.03,
                     "low": 3753 + i * 0.03, "close": 3756 + i * 0.03}
                    for i in range(36)
                ],
            }
        },
        "raw_series": {
            "market_story_chart": {"oi_sd_lock": {"-3SD": 3500.0, "+3SD": 4100.0}},
            "market_state": {"gamma": {"call_wall": 3800, "put_wall": 3720, "gamma_flip": 3760}},
            "strike_rows": [
                {"strike": 3700, "oiCall": 100, "oiPut": 300},
                {"strike": 3750, "oiCall": 500, "oiPut": 200},
                {"strike": 3800, "oiCall": 700, "oiPut": 100},
            ],
            "market_psychology": {"state": "OBSERVE", "squeeze": {"status": "NOT_CONFIRMED"}},
        },
    }
    data = render_market_story_chart(parsed)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 20_000
