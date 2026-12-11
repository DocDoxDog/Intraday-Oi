import pytest

from src.svi_arbitrage import (
    svi_calendar_arbitrage_check,
    svi_static_arbitrage_check,
)


def test_svi_static_arbitrage_check_passes_valid_raw_svi_parameters():
    result = svi_static_arbitrage_check((0.04, 0.10, -0.20, 0.0, 0.20))
    assert result["status"] == "OK"
    assert result["static_arbitrage_free"] is True
    assert result["checks"]["positive_total_variance"] is True
    assert result["checks"]["butterfly_on_grid"] is True
    assert result["checks"]["lee_left_wing"] is True
    assert result["checks"]["lee_right_wing"] is True


def test_svi_static_arbitrage_check_flags_butterfly_violation():
    result = svi_static_arbitrage_check(
        (0.0531287110, 1.8817705778, -0.0245378474, 0.3466215320, 0.02850176697)
    )
    assert result["status"] == "OK"
    assert result["static_arbitrage_free"] is False
    assert result["checks"]["butterfly_on_grid"] is False
    assert result["butterfly_violations"] > 0


@pytest.mark.parametrize(
    "params",
    [
        (0.1, -0.1, 0.0, 0.0, 0.2),
        (0.1, 0.1, 1.0, 0.0, 0.2),
        (0.1, 0.1, 0.0, 0.0, 0.0),
    ],
)
def test_svi_static_arbitrage_check_rejects_invalid_parameter_domains(params):
    assert svi_static_arbitrage_check(params)["status"] == "INVALID_PARAMETERS"


def test_svi_calendar_arbitrage_check_requires_non_decreasing_total_variance():
    valid = svi_calendar_arbitrage_check(
        [
            {"dte_days": 30, "params": (0.04, 0.10, -0.20, 0.0, 0.20)},
            {"dte_days": 90, "params": (0.08, 0.10, -0.20, 0.0, 0.20)},
        ]
    )
    invalid = svi_calendar_arbitrage_check(
        [
            {"dte_days": 30, "params": (0.08, 0.10, -0.20, 0.0, 0.20)},
            {"dte_days": 90, "params": (0.04, 0.10, -0.20, 0.0, 0.20)},
        ]
    )
    assert valid["status"] == "OK"
    assert valid["calendar_arbitrage_free"] is True
    assert invalid["status"] == "OK"
    assert invalid["calendar_arbitrage_free"] is False
    assert invalid["violations"] > 0


def test_svi_calendar_arbitrage_check_rejects_duplicate_maturities():
    result = svi_calendar_arbitrage_check(
        [
            {"dte_days": 30, "params": (0.04, 0.10, -0.20, 0.0, 0.20)},
            {"dte_days": 30, "params": (0.08, 0.10, -0.20, 0.0, 0.20)},
        ]
    )
    assert result["status"] == "DUPLICATE_MATURITY"
