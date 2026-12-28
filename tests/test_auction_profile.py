from src.auction import build_auction_profile


def test_auction_profile_exposes_tpo_levels_without_claiming_real_volume():
    candles = [
        {"datetime": "2026-12-29 00:00:00", "open": 3600, "high": 3602, "low": 3599, "close": 3601, "volume": 0},
        {"datetime": "2026-12-29 00:15:00", "open": 3601, "high": 3604, "low": 3600, "close": 3603, "volume": 0},
        {"datetime": "2026-12-29 00:30:00", "open": 3603, "high": 3605, "low": 3601, "close": 3604, "volume": 0},
        {"datetime": "2026-12-29 00:45:00", "open": 3604, "high": 3605, "low": 3602, "close": 3603, "volume": 0},
    ]

    result = build_auction_profile(candles, bin_size=0.5)

    assert result["status"] == "OK"
    assert result["tpo"]
    assert result["tpo_poc"] in [row["price"] for row in result["tpo"]]
    assert result["tpo_val"] <= result["tpo_poc"] <= result["tpo_vah"]
    assert result["volume_profile_status"] == "UNAVAILABLE"


def test_auction_profile_rejects_invalid_bars_and_handles_empty_input():
    result = build_auction_profile([
        {"datetime": "2026-12-29 00:00:00", "high": 2, "low": 3, "close": 2, "volume": 10},
    ])
    assert result["status"] == "UNKNOWN"
    assert build_auction_profile([])["status"] == "UNKNOWN"
