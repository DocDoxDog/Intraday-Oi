from src.auction import build_auction_context, build_auction_profile


def test_auction_profile_exposes_tpo_levels_without_claiming_real_volume():
    candles = [
        {"datetime": "2026-12-29T00:00:00+00:00", "open": 3600, "high": 3602, "low": 3599, "close": 3601, "volume": 0},
        {"datetime": "2026-12-29T00:15:00+00:00", "open": 3601, "high": 3604, "low": 3600, "close": 3603, "volume": 0},
        {"datetime": "2026-12-29T00:30:00+00:00", "open": 3603, "high": 3605, "low": 3601, "close": 3604, "volume": 0},
        {"datetime": "2026-12-29T00:45:00+00:00", "open": 3604, "high": 3605, "low": 3602, "close": 3603, "volume": 0},
    ]
    result = build_auction_profile(candles, bin_size=0.5)
    assert result["status"] == "OK"
    assert result["tpo"]
    assert result["tpo_poc"] in [row["price"] for row in result["tpo"]]
    assert result["tpo_val"] <= result["tpo_poc"] <= result["tpo_vah"]
    assert result["volume_profile_status"] == "UNAVAILABLE"


def test_auction_profile_rejects_invalid_bars_and_handles_empty_input():
    result = build_auction_profile([
        {"datetime": "2026-12-29T00:00:00+00:00", "high": 2, "low": 3, "close": 2, "volume": 10},
    ])
    assert result["status"] == "UNKNOWN"
    assert build_auction_profile([])["status"] == "UNKNOWN"


def test_auction_context_uses_only_completed_m15_bars_and_marks_value_location():
    candles = [
        {"datetime": "2026-12-29T00:00:00+00:00", "open": 3600, "high": 3602, "low": 3599, "close": 3601, "volume": 0},
        {"datetime": "2026-12-29T00:15:00+00:00", "open": 3601, "high": 3603, "low": 3600, "close": 3602, "volume": 0},
        {"datetime": "2026-12-29T00:30:00+00:00", "open": 3602, "high": 3604, "low": 3601, "close": 3603, "volume": 0},
        {"datetime": "2026-12-29T00:45:00+00:00", "open": 3603, "high": 3605, "low": 3602, "close": 3604, "volume": 0},
        # This bar has not closed at 01:00 UTC and must not enter the profile.
        {"datetime": "2026-12-29T01:00:00+00:00", "open": 3604, "high": 3610, "low": 3603, "close": 3609, "volume": 0},
    ]
    result = build_auction_context(
        candles, current_price=3604.5, observed_at="2026-12-29T01:00:00+00:00"
    )
    assert result["status"] == "VALID"
    assert result["bars_used"] == 4
    assert result["spot_location"] in {"ABOVE_VALUE", "INSIDE_VALUE"}
    assert result["volume_interpretation"] == "TPO_TIME_AT_PRICE_NOT_TRADED_VOLUME"
    assert result["condition"] in {
        "ACCEPTANCE_ABOVE_VALUE", "ACCEPTANCE_BELOW_VALUE",
        "TESTING_ABOVE_VALUE", "TESTING_BELOW_VALUE",
        "REJECTION_FROM_ABOVE", "REJECTION_FROM_BELOW", "BALANCE_IN_VALUE",
    }


def test_auction_context_fails_closed_when_closed_bar_history_is_short():
    result = build_auction_context([
        {"datetime": "2026-12-29T00:45:00+00:00", "high": 3602, "low": 3599, "close": 3601, "volume": 0},
        {"datetime": "2026-12-29T01:00:00+00:00", "high": 3604, "low": 3600, "close": 3603, "volume": 0},
    ], observed_at="2026-12-29T01:00:00+00:00")
    assert result["status"] == "INSUFFICIENT"
