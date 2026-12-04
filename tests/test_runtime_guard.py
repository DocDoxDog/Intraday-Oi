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

def test_missing_cfd_blocks_customer_delivery():
    out = audit_runtime_payload(_payload(cfd_price=None), now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "BLOCKED"
    assert "CFD_PRICE_MISSING" in out["issues"]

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