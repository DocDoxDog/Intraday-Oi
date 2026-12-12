from src.volatility_profile_chart import render_volatility_profile


def test_render_volatility_profile_png():
    candles = []
    for i in range(30):
        base = 3700 + i * 0.5
        candles.append({
            "datetime": f"2026-12-04T{i:02d}:00:00+00:00",
            "open": base,
            "high": base + 3,
            "low": base - 2,
            "close": base + 1,
        })
    parsed = {
        "future_price": 3725,
        "cfd_price": 3700,
        "basis_diff": 25,
        "dte": 0.18,
        "vol": 22.5,
        "observed_at": "2026-12-04T14:00:00+00:00",
        "technical_context": {"ohlcv": {"h1": candles}},
        "raw_series": {
            "strike_rows": [
                {"strike": 3720, "oiCall": 500, "oiPut": 200, "oiCallChange": 84, "oiPutChange": 26},
                {"strike": 3710, "oiCall": 250, "oiPut": 700, "oiCallChange": -12, "oiPutChange": 70},
            ],
            "market_state": {
                "gamma": {
                    "call_wall": 3720,
                    "put_wall": 3695,
                    "net_gex": 1_500_000,
                },
                "volatility": {},
                "quant_metrics": {},
            },
        },
    }
    image = render_volatility_profile(parsed, timeframe="h1", sd_window=24, dpi=100)
    assert image[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(image) > 10_000


def test_profile_keeps_oi_change_fields_in_source_rows():
    from src.volatility_profile_chart import _profile
    parsed = {"raw_series": {"strike_rows": [
        {"strike": 3720, "oiCall": 500, "oiPut": 200, "oiCallChange": 84, "oiPutChange": 26},
    ]}}
    anchor = {"anchor_basis": 25}
    rows = _profile(parsed, anchor)
    assert rows == [{"strike": 3695.0, "call": 500.0, "put": 200.0, "call_change": 84.0, "put_change": 26.0}]


def test_walls_respect_cfd_coordinate_contract_without_double_basis_shift():
    from src.volatility_profile_chart import _walls

    parsed = {
        "raw_series": {
            "gex": {
                "call_wall": 3720,
                "put_wall": 3690,
                "gamma_flip": 3710,
            },
            "market_state": {
                "gamma": {
                    # market_state gamma is already CFD-normalized.
                    "call_wall": 3695.0,
                    "put_wall": 3665.0,
                    "gamma_flip": 3685.0,
                }
            },
        }
    }
    anchor = {"anchor_basis": 25}
    assert _walls(parsed, anchor) == {
        "call": 3695.0,
        "put": 3665.0,
        "gamma": 3685.0,
    }


def test_walls_convert_raw_gex_once_when_canonical_gamma_is_missing():
    from src.volatility_profile_chart import _walls

    parsed = {
        "raw_series": {
            "gex": {
                "call_wall": 3720,
                "put_wall": 3690,
                "gamma_flip": 3710,
            },
            "market_state": {"gamma": {}},
        }
    }
    anchor = {"anchor_basis": 25}
    assert _walls(parsed, anchor) == {
        "call": 3695.0,
        "put": 3665.0,
        "gamma": 3685.0,
    }


def test_profile_geometry_is_symmetric():
    from src.volatility_profile_chart import _profile_geometry

    g = _profile_geometry()
    call_span = g["call_bar_right"] - g["call_bar_left"]
    put_span = g["put_bar_right"] - g["put_bar_left"]
    assert abs(call_span - put_span) < 1e-9
    assert g["call_bar_right"] < g["strike_x"] < g["put_bar_left"]
    assert abs((g["call_bar_right"] + g["put_bar_left"]) / 2 - g["strike_x"]) < 1e-9



def test_price_window_uses_hilo_and_zooms_when_hilo_is_tighter():
    from src.volatility_profile_chart import _price_window_from_hilo

    candles = [
        {"low": 3800, "high": 3900},
        {"low": 3820, "high": 3950},
    ]
    low, high = _price_window_from_hilo(candles, 3900, target_range=300)
    assert low < 3820
    assert high > 3950
    assert high - low < 300


def test_price_window_is_three_hundred_dollars_for_wide_hilo():
    from src.volatility_profile_chart import _price_window_from_hilo

    candles = [
        {"low": 3600, "high": 4050},
        {"low": 3650, "high": 4000},
    ]
    low, high = _price_window_from_hilo(candles, 3900, target_range=300)
    assert round(high - low, 6) == 300.0
    assert low <= 3900 <= high


def test_locked_oi_3sd_is_renderable():
    from src.market_story_chart import _chart_oi_sd
    live = {"status": "VALID", "std": 12.0, "levels": {"-3SD": 3650.0, "+3SD": 3725.0}}
    parsed = {"raw_series": {"market_story_chart": {
        "oi_sd_lock": {
            "status": "LOCKED",
            "source": "oi_weighted_current_snapshot",
            "levels": {"-3SD": 3660.0, "+3SD": 3740.0},
        }
    }}}
    out = _chart_oi_sd(parsed, live)
    assert out["status"] == "LOCKED_3SD"
    assert out["levels"]["-3SD"] == 3660.0
    assert out["levels"]["+3SD"] == 3740.0


def test_market_story_window_is_200_dollars_around_live_price():
    from src.market_story_chart import _fixed_price_window
    low, high = _fixed_price_window(
        [{"low": 3600, "high": 3900}],
        3760.0,
        200.0,
    )
    assert low == 3660.0
    assert high == 3860.0


def test_volatility_profile_live_quote_requires_fresh_open_session_recent_bar():
    from src.volatility_profile_chart import _has_live_profile_quote

    candles = [{
        "datetime": "2026-12-13T03:00:00Z",
        "open": 3790.0, "high": 3794.0, "low": 3789.0, "close": 3793.0,
    }]
    parsed = {
        "observed_at": "2026-12-13T03:05:00Z",
        "delivery_price_snapshot": {
            "price": 3793.5,
            "market_timestamp": "2026-12-13T03:04:00Z",
            "received_at": "2026-12-13T03:05:00Z",
            "quality_status": "FRESH",
        },
    }
    assert _has_live_profile_quote(parsed, "h1", candles) is False

    parsed["observed_at"] = "2026-12-10T04:15:00Z"
    parsed["delivery_price_snapshot"]["market_timestamp"] = "2026-12-10T04:14:00Z"
    candles[0]["datetime"] = "2026-12-10T04:00:00Z"
    assert _has_live_profile_quote(parsed, "h1", candles) is True
