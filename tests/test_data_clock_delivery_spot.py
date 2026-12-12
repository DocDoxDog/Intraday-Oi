from src.data_clock import build_data_clock


def test_data_clock_separates_delivery_spot_from_cfd_equivalent_basis():
    parsed = {
        "observed_at": "2026-12-12T03:55:00+00:00",
        "future_price": 3805.0,
        "cfd_price": 3744.9,
        "spot_source": "twelve_data",
        "price_conversion": {
            "source": "twelve_data",
            "source_timestamp": "2026-12-12T03:50:00+00:00",
            "used_diff": 60.1,
            "age_seconds": 300,
            "delivery_reference": {
                "source": "twelve_data",
                "source_timestamp": "2026-12-12T04:00:00+00:00",
                "age_seconds": 5,
                "source_endpoint": "quote",
            },
        },
        "delivery_price_snapshot": {
            "snapshot_id": "same-snapshot-id",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-12T04:00:00+00:00",
            "quality_status": "FRESH",
            "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
        },
        "raw_series": {},
    }

    entries = {item["name"]: item for item in build_data_clock(parsed)["entries"]}

    assert entries["cfd_equivalent"]["as_of"] == "2026-12-12T03:50:00+00:00"
    assert entries["spot_reference"]["as_of"] == "2026-12-12T04:00:00+00:00"
    assert entries["spot_reference"]["source"] == "twelve_data"
    assert entries["spot_reference"]["status"] == "OK"
    assert entries["spot_reference"]["freshness_seconds"] == 5
    assert entries["spot_reference"]["provenance"]["snapshot_id"] == "same-snapshot-id"


def test_data_clock_marks_failed_delivery_spot_as_stale():
    parsed = {
        "future_price": 3805.0,
        "cfd_price": 3744.9,
        "raw_series": {},
        "delivery_price_snapshot": {
            "snapshot_id": "stale-snapshot-id",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-12T02:00:00+00:00",
            "quality_status": "STALE",
        },
    }

    entries = {item["name"]: item for item in build_data_clock(parsed)["entries"]}

    assert entries["spot_reference"]["status"] == "STALE"
    assert entries["spot_reference"]["provenance"]["quality_status"] == "STALE"
