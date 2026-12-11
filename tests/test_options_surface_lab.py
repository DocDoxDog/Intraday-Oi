import math

import pytest

from src.options_surface_lab import (
    black76_greeks,
    black76_price,
    fit_svi_slice,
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
    assert all(value is not None and math.isfinite(value) for value in result.values())


def test_gex_profile_finds_price_window_and_sign_change():
    rows = [
        {"strike": 3700, "iv": 0.25, "call_oi": 100, "put_oi": 300},
        {"strike": 3800, "iv": 0.25, "call_oi": 300, "put_oi": 100},
    ]
    result = gex_price_profile(
        rows, 3750, 30, price_low=3650, price_high=3850, steps=41
    )
    assert result["status"] == "OK"
    assert len(result["points"]) == 41
    assert result["price_window"] == [3650, 3850]


def test_gex_profile_uses_modeled_gamma_without_observed_gamma_field():
    rows = [
        {"strike": 3700, "iv": 0.25, "call_oi": 100, "put_oi": 300},
        {"strike": 3800, "iv": 0.25, "call_oi": 300, "put_oi": 100},
    ]
    result = gex_price_profile(
        rows, 3750, 30, price_low=3650, price_high=3850, steps=41
    )

    assert result["status"] == "OK"
    assert result["modeled_input_readiness"]["status"] == "AVAILABLE"
    assert (
        result["modeled_input_readiness"]["gamma_source"] == "BLACK76_FROM_OBSERVED_IV"
    )
    assert result["assumption_class"] == "MODEL_ASSUMPTION"
    assert result["data_quality"]["gates"]["gex"] is False


def test_gex_profile_accepts_decimal_or_percentage_iv_consistently():
    decimal_rows = [
        {"strike": 3700, "iv": 0.25, "call_oi": 100, "put_oi": 300},
        {"strike": 3800, "iv": 0.25, "call_oi": 300, "put_oi": 100},
    ]
    percent_rows = [
        {"strike": 3700, "iv": 25.0, "call_oi": 100, "put_oi": 300},
        {"strike": 3800, "iv": 25.0, "call_oi": 300, "put_oi": 100},
    ]
    decimal = gex_price_profile(
        decimal_rows, 3750, 30, price_low=3650, price_high=3850, steps=41
    )
    percent = gex_price_profile(
        percent_rows, 3750, 30, price_low=3650, price_high=3850, steps=41
    )

    assert decimal["status"] == percent["status"] == "OK"
    assert [p["net_gex"] for p in decimal["points"]] == [
        p["net_gex"] for p in percent["points"]
    ]


def test_gex_profile_stays_unavailable_without_paired_oi_or_iv():
    missing_iv = [
        {"strike": 3700, "call_oi": 100, "put_oi": 300},
        {"strike": 3800, "call_oi": 300, "put_oi": 100},
    ]
    missing_oi = [
        {"strike": 3700, "iv": 25.0, "call_oi": 100},
        {"strike": 3800, "iv": 25.0, "put_oi": 100},
    ]

    no_iv = gex_price_profile(missing_iv, 3750, 30)
    no_oi = gex_price_profile(missing_oi, 3750, 30)

    assert no_iv["status"] == "INSUFFICIENT_DATA"
    assert no_oi["status"] == "INSUFFICIENT_DATA"
    assert no_iv["modeled_input_readiness"]["eligible_rows"] == 0
    assert no_oi["modeled_input_readiness"]["eligible_rows"] == 0


def test_svi_fit_normalizes_decimal_and_percentage_iv_and_reports_usability():
    pytest.importorskip("scipy")

    forward = 3800.0
    strikes = [3650, 3725, 3775, 3800, 3825, 3875, 3950]
    vols_pct = [31.0, 27.0, 23.5, 22.0, 22.8, 25.5, 29.0]
    decimal_rows = [
        {"strike": strike, "iv": vol / 100.0} for strike, vol in zip(strikes, vols_pct)
    ]
    percentage_rows = [
        {"strike": strike, "iv": vol} for strike, vol in zip(strikes, vols_pct)
    ]

    decimal_fit = fit_svi_slice(decimal_rows, forward, 30.0)
    percent_fit = fit_svi_slice(percentage_rows, forward, 30.0)

    assert decimal_fit["status"] in {"OK", "FIT_WARNING"}
    assert percent_fit["status"] in {"OK", "FIT_WARNING"}
    assert decimal_fit["points"] == percent_fit["points"] == len(strikes)
    assert decimal_fit["params"] == pytest.approx(
        percent_fit["params"], rel=1e-9, abs=1e-10
    )
    for result in (decimal_fit, percent_fit):
        assert result["dte_days"] == 30.0
        assert result["forward"] == forward
        assert result["static_arbitrage"]["status"] == "OK"
        assert isinstance(result["surface_usable"], bool)
        assert result["surface_usable"] is (
            result["optimizer"]["local_success"]
            and result["static_arbitrage"]["static_arbitrage_free"]
        )
        assert result["lee_wing_ok"] is (
            result["static_arbitrage"]["checks"]["lee_left_wing"]
            and result["static_arbitrage"]["checks"]["lee_right_wing"]
        )
