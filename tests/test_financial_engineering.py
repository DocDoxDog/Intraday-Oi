import math

import pytest

from src.financial_engineering import (
    american_futures_option_greeks,
    american_futures_option_price,
    black76_greeks,
    black76_price,
    historical_var_es,
    implied_vol_american_futures,
    implied_vol_black76,
    realized_volatility,
)


@pytest.mark.parametrize("side", ["call", "put"])
def test_black76_implied_volatility_round_trip(side):
    price = black76_price(3800.0, 3825.0, 0.27, 21.0, rate=0.04, option_type=side)
    assert price is not None
    recovered = implied_vol_black76(
        price, 3800.0, 3825.0, 21.0, rate=0.04, option_type=side
    )
    assert recovered is not None
    assert recovered == pytest.approx(0.27, abs=1e-6)


def test_black76_put_call_parity_and_contract_multiplier():
    call = black76_price(3800.0, 3825.0, 0.25, 30.0, rate=0.05, option_type="call")
    put = black76_price(3800.0, 3825.0, 0.25, 30.0, rate=0.05, option_type="put")
    call_og = black76_price(
        3800.0,
        3825.0,
        0.25,
        30.0,
        rate=0.05,
        option_type="call",
        contract_multiplier=100.0,
    )
    assert call is not None and put is not None and call_og is not None
    assert call - put == pytest.approx(
        math.exp(-0.05 * 30 / 365) * (3800 - 3825), abs=1e-10
    )
    assert call_og == pytest.approx(call * 100.0)


def test_black76_greeks_are_finite_and_scale_by_contract_size():
    unit = black76_greeks(3800.0, 3800.0, 0.25, 30.0)
    contract = black76_greeks(3800.0, 3800.0, 0.25, 30.0, contract_multiplier=100.0)
    assert all(value is not None and math.isfinite(value) for value in unit.values())
    assert 0.0 < unit["delta"] < 1.0
    assert unit["gamma"] > 0.0
    assert unit["vega"] > 0.0
    assert unit["theta_per_day"] < 0.0
    for key, value in unit.items():
        assert contract[key] == pytest.approx(value * 100.0)


def test_black76_gamma_and_vega_match_finite_differences():
    f, k, iv, dte = 3800.0, 3820.0, 0.24, 35.0
    greeks = black76_greeks(f, k, iv, dte)
    h_price, h_iv = 0.01, 1e-5
    p_up = black76_price(f + h_price, k, iv, dte)
    p_mid = black76_price(f, k, iv, dte)
    p_down = black76_price(f - h_price, k, iv, dte)
    v_up = black76_price(f, k, iv + h_iv, dte)
    v_down = black76_price(f, k, iv - h_iv, dte)
    assert greeks["gamma"] == pytest.approx(
        (p_up - 2 * p_mid + p_down) / h_price**2, rel=2e-4
    )
    assert greeks["vega"] == pytest.approx((v_up - v_down) / (2 * h_iv), rel=2e-6)


def test_black76_rejects_invalid_domains_and_nonfinite_values():
    assert black76_price(0, 3800, 0.2, 30) is None
    assert black76_price(3800, 3800, 0, 30) is None
    assert black76_price(3800, 3800, 0.2, float("nan"), option_type="call") is None
    assert black76_price(3800, 3800, 0.2, 30, option_type="straddle") is None
    assert implied_vol_black76(-1, 3800, 3800, 30) is None
    assert implied_vol_black76(1e9, 3800, 3800, 30) is None


def test_historical_var_es_uses_positive_loss_convention():
    losses = list(range(1, 21))
    report = historical_var_es(losses, confidence=0.90)
    assert report["status"] == "OK"
    assert report["var_loss"] == pytest.approx(18.1)
    assert report["expected_shortfall_loss"] == pytest.approx(19.5)
    assert report["loss_sign_convention"] == "positive_values_are_losses"


def test_historical_var_es_fails_closed_on_short_history_and_invalid_level():
    assert historical_var_es([1, 2, 3])["status"] == "INSUFFICIENT_DATA"
    assert (
        historical_var_es(list(range(1, 21)), confidence=1.0)["status"]
        == "INVALID_INPUT"
    )
    assert historical_var_es([*range(1, 20), float("nan")])["status"] == "INVALID_DATA"


def test_realized_volatility_uses_explicit_annualization():
    prices = [100.0 * (1.001**index) for index in range(22)]
    report = realized_volatility(prices, periods_per_year=252)
    assert report["status"] == "OK"
    assert report["return_observations"] == 21
    assert report["annualized_volatility"] == pytest.approx(0.0, abs=1e-10)


def test_realized_volatility_rejects_nonpositive_prices_and_short_history():
    assert (
        realized_volatility([100, 101, 0], periods_per_year=252)["status"]
        == "INVALID_PRICES"
    )
    assert (
        realized_volatility([100, 101], periods_per_year=252)["status"]
        == "INSUFFICIENT_DATA"
    )
    assert (
        realized_volatility([100, None, 101], periods_per_year=252)["status"]
        == "INVALID_DATA"
    )


@pytest.mark.parametrize("side", ["call", "put"])
def test_american_futures_tree_price_and_iv_round_trip(side):
    price = american_futures_option_price(
        3800.0,
        3825.0,
        0.27,
        30.0,
        rate=0.05,
        option_type=side,
        steps=160,
    )
    assert price is not None
    recovered = implied_vol_american_futures(
        price,
        3800.0,
        3825.0,
        30.0,
        rate=0.05,
        option_type=side,
        steps=160,
        tol=1e-5,
    )
    assert recovered is not None
    assert recovered == pytest.approx(0.27, abs=2e-3)


def test_american_tree_respects_intrinsic_value_and_european_lower_bound():
    american = american_futures_option_price(
        5000.0,
        1000.0,
        0.10,
        365.0,
        rate=0.10,
        option_type="call",
        steps=120,
    )
    european = black76_price(5000.0, 1000.0, 0.10, 365.0, rate=0.10, option_type="call")
    assert american is not None and european is not None
    assert american >= 4000.0
    assert american >= european


def test_american_tree_greeks_are_finite_and_per_contract():
    result = american_futures_option_greeks(
        3800.0,
        3800.0,
        0.25,
        30.0,
        rate=0.03,
        option_type="put",
        contract_multiplier=100.0,
        steps=80,
    )
    assert all(value is not None and math.isfinite(value) for value in result.values())
    assert result["price"] > 0
    assert result["gamma"] > 0
    assert result["vega_per_1pct"] > 0


def test_american_tree_rejects_invalid_step_count():
    assert american_futures_option_price(3800, 3800, 0.2, 30, steps=1) is None


def test_american_tree_price_is_stable_under_step_refinement_and_contract_scaling():
    base = american_futures_option_price(
        3800.0, 3800.0, 0.25, 30.0, rate=0.03, option_type="put", steps=160
    )
    refined = american_futures_option_price(
        3800.0, 3800.0, 0.25, 30.0, rate=0.03, option_type="put", steps=320
    )
    contract = american_futures_option_price(
        3800.0,
        3800.0,
        0.25,
        30.0,
        rate=0.03,
        option_type="put",
        contract_multiplier=100.0,
        steps=320,
    )
    assert base is not None and refined is not None and contract is not None
    assert abs(refined - base) < 0.25
    assert contract == pytest.approx(refined * 100.0, rel=1e-10)


def test_american_iv_round_trip_scales_contract_multiplier():
    price = american_futures_option_price(
        3800.0,
        3825.0,
        0.27,
        30.0,
        rate=0.05,
        option_type="call",
        contract_multiplier=100.0,
        steps=160,
    )
    recovered = implied_vol_american_futures(
        price,
        3800.0,
        3825.0,
        30.0,
        rate=0.05,
        option_type="call",
        contract_multiplier=100.0,
        steps=160,
        tol=1e-4,
    )
    assert price is not None
    assert recovered == pytest.approx(0.27, abs=2e-3)
