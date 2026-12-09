from src.macro_event_engine import gold_transmission, normalize_release


def _stance(name: str, actual: float, forecast: float) -> dict:
    return gold_transmission(
        normalize_release(
            {"name": name, "actual": actual, "forecast": forecast}
        )
    )


def test_strong_payrolls_above_forecast_is_gold_negative_hypothesis():
    result = _stance("Nonfarm Payrolls", 200_000, 150_000)
    assert result["event_kind"] == "LABOR_STRENGTH"
    assert result["stance"] == "GOLD_NEGATIVE_IF_ABOVE_FORECAST"


def test_higher_jobless_claims_are_gold_positive_hypothesis():
    result = _stance("Initial Jobless Claims", 240_000, 220_000)
    assert result["event_kind"] == "LABOR_WEAKNESS"
    assert result["stance"] == "GOLD_POSITIVE_IF_ABOVE_FORECAST"


def test_lower_unemployment_rate_is_gold_negative_hypothesis():
    result = _stance("Unemployment Rate", 4.0, 4.2)
    assert result["event_kind"] == "LABOR_WEAKNESS"
    assert result["stance"] == "GOLD_NEGATIVE_IF_BELOW_FORECAST"


def test_hotter_cpi_is_gold_negative_hypothesis():
    result = _stance("CPI", 3.2, 3.0)
    assert result["event_kind"] == "INFLATION"
    assert result["stance"] == "GOLD_NEGATIVE_IF_ABOVE_FORECAST"


def test_fed_decision_does_not_use_numeric_surprise_as_direction():
    result = _stance("FOMC Interest Rate Decision", 4.5, 4.5)
    assert result["event_kind"] == "FED"
    assert result["stance"] == "UNKNOWN"
    assert result["market_response"] == "OBSERVE_POLICY_AND_PRICE_RESPONSE"


def test_at_forecast_is_neutral():
    result = _stance("Nonfarm Payrolls", 150_000, 150_000)
    assert result["stance"] == "NEUTRAL"
