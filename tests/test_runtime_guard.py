from datetime import datetime, timezone

from src.runtime_guard import audit_runtime_payload

def _payload(**overrides):
    payload = {
        "future_price": 3848.64,
        "cfd_price": 3788.50,
        "observed_at": "2026-12-04T10:15:00+00:00",
        "raw_series": {
            "market_state": {
                "volatility": {"iv": 28.4},
                "gamma": {"net_gex": -120_000_000.0},
            }
        },
    }
    payload.update(overrides)
    return payload

def test_fresh_complete_payload_allows_delivery():
    out = audit_runtime_payload(_payload(), now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "PASS"
    assert out["delivery_allowed"] is True
    assert out["issues"] == []

def test_stale_payload_blocks_delivery_but_keeps_evidence():
    out = audit_runtime_payload(_payload(), now=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc))
    assert out["status"] == "BLOCKED"
    assert out["delivery_allowed"] is False
    assert "MARKET_STATE_STALE" in out["issues"]

def test_missing_cfd_does_not_block_market_read_delivery():
    out = audit_runtime_payload(_payload(cfd_price=None), now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "PASS"
    assert out["delivery_allowed"] is True
    assert "CFD_PRICE_MISSING" not in out["issues"]
    assert "CFD_PRICE_MISSING" in out["warnings"]
    assert out["critical_fields"] == {"future_price": True, "observed_at": True}
    assert out["supplemental_fields"]["cfd_price"] is False

def test_optional_missing_inputs_only_warn():
    payload = _payload(vol=None)
    payload["raw_series"]["market_state"]["volatility"] = {}
    payload["raw_series"]["market_state"]["gamma"] = {}
    payload["news_context"] = []
    out = audit_runtime_payload(payload, now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "PASS"
    assert out["delivery_allowed"] is True
    assert "IV_MISSING" in out["warnings"]
    assert "GEX_MISSING" in out["warnings"]
    assert "NEWS_CONTEXT_MISSING" in out["warnings"]

def test_fresh_delivery_spot_timestamp_overrides_older_basis_timestamp():
    payload = _payload(
        price_conversion={
            "source_timestamp": "2026-12-04T09:00:00+00:00",
            "used_diff": 60.14,
            "age_seconds": 5400,
        },
        delivery_price_snapshot={
            "snapshot_id": "snapshot-fresh-1",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-04T10:29:50+00:00",
            "quality_status": "FRESH",
            "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
        },
    )
    out = audit_runtime_payload(
        payload,
        now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc),
    )

    assert out["price_age_seconds"] == 10.0
    assert "DELIVERY_PRICE_STALE" not in out["warnings"]
    assert out["supplemental_fields"]["spot_reference"] is True


def test_moved_delivery_spot_is_a_warning_not_a_market_data_failure():
    payload = _payload(
        delivery_price_snapshot={
            "snapshot_id": "snapshot-moved-1",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-04T10:29:50+00:00",
            "quality_status": "MOVED_AFTER_ANALYSIS",
        },
    )
    out = audit_runtime_payload(
        payload,
        now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc),
    )

    assert out["status"] == "PASS"
    assert "PRICE_MOVED_AFTER_ANALYSIS" in out["warnings"]
    assert out["supplemental_fields"]["spot_reference"] is True


def test_stale_delivery_spot_is_not_marked_as_critical_freshness():
    payload = _payload(
        delivery_price_snapshot={
            "snapshot_id": "snapshot-stale-1",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "market_timestamp": "2026-12-04T09:00:00+00:00",
            "quality_status": "STALE",
        },
    )
    out = audit_runtime_payload(
        payload,
        now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc),
    )

    assert "DELIVERY_PRICE_STALE" in out["warnings"]
    assert "SPOT_REFERENCE_NOT_CURRENT" in out["warnings"]
    assert out["supplemental_fields"]["spot_reference"] is False
