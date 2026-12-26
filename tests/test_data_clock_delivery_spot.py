from src.data_clock import build_data_clock


def test_data_clock_exposes_one_canonical_twelve_data_market_price():
    parsed = {
        "observed_at": "2026-12-12T03:55:00+00:00",
        "market_price": 3744.9,
        "spot_price": 3744.9,
        "cfd_price": 3744.9,
        "future_price": 3805.0,
        "price_source": "twelve_data",
        "price_timestamp": "2026-12-12T04:00:00+00:00",
        "price_source_status": {"status": "LIVE", "source": "twelve_data"},
        "price_conversion": {
            "basis_aligned": False,
            "delivery_reference": {"age_seconds": 5, "source_endpoint": "quote"},
        },
        "delivery_price_snapshot": {
            "snapshot_id": "same-snapshot-id",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "price": 3744.9,
            "market_timestamp": "2026-12-12T04:00:00+00:00",
            "quality_status": "FRESH",
            "price_role": "SOLE_DECISION_PRICE_NOT_BROKER_EXECUTION_QUOTE",
        },
        "raw_series": {
            "totals": {"open_interest_total": 1000},
            "gex": {"rows": [{"strike": 3800, "net_gex": 50}]},
        },
    }

    entries = {item["name"]: item for item in build_data_clock(parsed)["entries"]}

    assert entries["market_price"]["as_of"] == "2026-12-12T04:00:00+00:00"
    assert entries["market_price"]["source"] == "twelve_data"
    assert entries["market_price"]["status"] == "OK"
    assert entries["market_price"]["provenance"]["price"] == 3744.9
    assert entries["market_price"]["provenance"]["snapshot_id"] == "same-snapshot-id"
    assert entries["options_oi"]["source"] == "quikstrike"
    assert entries["options_gex"]["source"] == "quikstrike"
    assert "futures_price" not in entries
    assert "cfd_equivalent" not in entries
    assert "spot_reference" not in entries


def test_data_clock_marks_failed_delivery_price_as_stale():
    parsed = {
        "market_price": 3744.9,
        "price_source": "twelve_data",
        "price_source_status": {"status": "STALE", "source": "twelve_data"},
        "raw_series": {},
        "delivery_price_snapshot": {
            "snapshot_id": "stale-snapshot-id",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "price": 3744.9,
            "market_timestamp": "2026-12-12T02:00:00+00:00",
            "quality_status": "STALE",
        },
    }

    entries = {item["name"]: item for item in build_data_clock(parsed)["entries"]}

    assert entries["market_price"]["status"] == "STALE"
    assert entries["market_price"]["provenance"]["quality_status"] == "STALE"
    assert entries["options_oi"]["status"] == "UNKNOWN"
