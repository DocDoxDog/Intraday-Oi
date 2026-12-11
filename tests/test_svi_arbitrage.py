from src.options_surface_lab import (
    black76_greeks,
    black76_price,
    gex_price_profile,
    implied_vol_black76,
)


def test_black76_round_trip_iv():
    price = black76_price(3800, 3800, 0.25, 30)
    iv = implied_vol_black76(price, 3800, 3800, 30)
    assert price is not None
    assert iv is not None
    assert abs(iv - 0.25) < 1e-6


def test_black76_greeks_are_finite():
    result = black76_greeks(3800, 3800, 0.25, 30)
    assert all(value is not None and value == value for value in result.values())


def test_gex_profile_finds_price_window_and_sign_change():
    rows = [
        {"strike": 3700, "iv": 0.25, "call_oi": 100, "put_oi": 300},
        {"strike": 3800, "iv": 0.25, "call_oi": 300, "put_oi": 100},
    ]
    result = gex_price_profile(rows, 3750, 30, price_low=3650, price_high=3850, steps=41)
    assert result["status"] == "OK"
    assert len(result["points"]) == 41
    assert result["price_window"] == [3650, 3850]


def test_svi_static_arbitrage_check_passes_valid_raw_svi_parameters():
    from src.options_surface_lab import svi_static_arbitrage_check

    result = svi_static_arbitrage_check((0.04, 0.10, -0.20, 0.0, 0.20))
    assert result["status"] == "OK"
    assert result["static_arbitrage_free"] is True
    assert result["checks"]["positive_total_variance"] is True
    assert result["checks"]["butterfly_on_grid"] is True
    assert result["checks"]["lee_left_wing"] is True
    assert result["checks"]["lee_right_wing"] is True


def test_svi_static_arbitrage_check_flags_butterfly_violation():
    from src.options_surface_lab import svi_static_arbitrage_check

    result = svi_static_arbitrage_check(
        (0.0531287110, 1.8817705778, -0.0245378474, 0.3466215320, 0.02850176697)
    )
    assert result["status"] == "OK"
    assert result["static_arbitrage_free"] is False
    assert result["checks"]["butterfly_on_grid"] is False
    assert result["butterfly_violations"] > 0


def test_svi_static_arbitrage_check_rejects_invalid_parameter_domains():
    from src.options_surface_lab import svi_static_arbitrage_check

    assert svi_static_arbitrage_check((0.1, -0.1, 0.0, 0.0, 0.2))["status"] == "INVALID_PARAMETERS"
    assert svi_static_arbitrage_check((0.1, 0.1, 1.0, 0.0, 0.2))["status"] == "INVALID_PARAMETERS"
    assert svi_static_arbitrage_check((0.1, 0.1, 0.0, 0.0, 0.0))["status"] == "INVALID_PARAMETERS"


def test_svi_calendar_arbitrage_check_requires_non_decreasing_total_variance():
    from src.options_surface_lab import svi_calendar_arbitrage_check

    valid = svi_calendar_arbitrage_check([
        {"dte_days": 30, "params": (0.04, 0.10, -0.20, 0.0, 0.20)},
        {"dte_days": 90, "params": (0.08, 0.10, -0.20, 0.0, 0.20)},
    ])
    invalid = svi_calendar_arbitrage_check([
        {"dte_days": 30, "params": (0.08, 0.10, -0.20, 0.0, 0.20)},
        {"dte_days": 90, "params": (0.04, 0.10, -0.20, 0.0, 0.20)},
    ])
    assert valid["status"] == "OK"
    assert valid["calendar_arbitrage_free"] is True
    assert invalid["status"] == "OK"
    assert invalid["calendar_arbitrage_free"] is False
    assert invalid["violations"] > 0
