from src.dex import calculate_dex


def test_dex_keeps_observed_and_modeled_views_separate():
    result = calculate_dex(
        [
            {
                "strike": 4300,
                "oiCall": 100,
                "oiPut": 50,
                "callDelta": 0.60,
                "putDelta": -0.40,
            }
        ],
        4300,
    )
    row = result["rows"][0]
    assert row["observed_portfolio_dex_units"] == 4000
    assert row["modeled_dealer_dex_units"] == 8000
    assert result["observed_portfolio_dex_usd"] == 17_200_000
    assert result["modeled_dealer_dex_usd"] == 34_400_000
    assert result["convention"] == "dealer_call_positive_put_negative"
    assert result["inventory_assumption_class"] == "MODEL_ASSUMPTION"


def test_dex_does_not_replace_missing_delta_with_zero():
    result = calculate_dex(
        [{"strike": 4300, "oiCall": 100, "oiPut": 50, "callDelta": None, "putDelta": -0.40}],
        4300,
    )
    row = result["rows"][0]
    assert row["observed_portfolio_dex_units"] == -2000
    assert row["modeled_dealer_dex_units"] == 2000


def test_dex_fails_closed_without_future():
    result = calculate_dex(
        [{"strike": 4300, "oiCall": 100, "oiPut": 50, "callDelta": 0.6, "putDelta": -0.4}],
        None,
    )
    assert result["status"] == "unavailable"
    assert result["rows"] == []
