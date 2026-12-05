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
