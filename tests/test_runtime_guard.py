from datetime import datetime, timezone

from src.runtime_guard import audit_runtime_payload

def _payload(**overrides):
    payload = {
        "future_price": 3848.64,
        "cfd_price": 3788.50,
        "market_price": 3788.50,
        "spot_price": 3788.50,
        "price_source": "twelve_data",
        "price_timestamp": "2026-12-04T10:29:00+00:00",
        "price_source_status": {"status": "LIVE", "source": "twelve_data"},
        "technical_context": {"ohlcv": {"m1": [{"bar_time": "2026-12-04T10:29:00+00:00", "open": 3788, "high": 3789, "low": 3787, "close": 3788}]}, "data_quality": {"status": "VALID", "timeframes": {"h4": {"status": "VALID", "latest": "2026-12-04T10:29:00+00:00"}, "h1": {"status": "VALID", "latest": "2026-12-04T10:29:00+00:00"}, "m15": {"status": "VALID", "latest": "2026-12-04T10:29:00+00:00"}, "m5": {"status": "VALID", "latest": "2026-12-04T10:29:00+00:00"}}}},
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

def test_missing_canonical_twelve_data_price_blocks_customer_delivery():
    out = audit_runtime_payload(_payload(market_price=None, spot_price=None), now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "BLOCKED"
    assert "TWELVEDATA_PRICE_MISSING" in out["issues"]

def test_stale_required_twelve_data_timeframe_blocks_customer_delivery():
    payload = _payload()
    payload["technical_context"]["data_quality"]["timeframes"]["m5"]["latest"] = "2026-12-04T10:00:00+00:00"
    out = audit_runtime_payload(payload, now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "BLOCKED"
    assert "TWELVEDATA_OHLC_M5_STALE" in out["issues"]


def test_degraded_twelve_data_ohlc_blocks_customer_delivery():
    payload = _payload()
    payload["technical_context"]["data_quality"]["status"] = "DEGRADED"
    out = audit_runtime_payload(payload, now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "BLOCKED"
    assert "TWELVEDATA_OHLC_DEGRADED" in out["issues"]


def test_wrong_price_provider_is_rejected_even_when_the_number_is_present():
    out = audit_runtime_payload(_payload(price_source="quikstrike"), now=datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
    assert out["status"] == "BLOCKED"
    assert "PRICE_SOURCE_NOT_TWELVEDATA" in out["issues"]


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
    assert "TWELVEDATA_PRICE_STALE" not in out["issues"]
    assert out["critical_fields"]["price_timestamp"] is True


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
    assert out["critical_fields"]["price_timestamp"] is True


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

    assert "TWELVEDATA_PRICE_STALE" in out["issues"]
    assert out["critical_fields"]["price_timestamp"] is False



def test_market_closed_allows_last_known_evidence_for_reporting_but_never_entries():
    now = datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)  # Saturday in New York
    payload = _payload(
        delivery_price_snapshot={
            "snapshot_id": "closed-last-known",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "price": 3788.50,
            "market_timestamp": "2026-12-04T10:29:00+00:00",
            "quality_status": "STALE",
        },
        price_source_status={"status": "STALE", "source": "twelve_data"},
        price_timestamp="2026-12-04T10:29:00+00:00",
        observed_at=now.isoformat(),
    )

    out = audit_runtime_payload(payload, now=now)

    assert out["status"] == "CLOSED_LAST_KNOWN"
    assert out["freshness_state"] == "CLOSED_LAST_KNOWN"
    assert out["market_status"] == "CLOSED"
    assert out["delivery_allowed"] is True
    assert out["new_entries_allowed"] is False
    assert "TWELVEDATA_PRICE_STALE" not in out["issues"]
    assert "TWELVEDATA_PRICE_LAST_KNOWN" in out["warnings"]
    assert out["source_freshness"]["OHLC"] == "LAST_KNOWN"


def test_market_closed_does_not_allow_missing_price_or_missing_ohlc():
    now = datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)
    payload = _payload(
        market_price=None,
        spot_price=None,
        delivery_price_snapshot={
            "source": "twelve_data",
            "price": None,
            "market_timestamp": "2026-12-04T10:29:00+00:00",
            "quality_status": "STALE",
        },
        price_source_status={"status": "STALE", "source": "twelve_data"},
        technical_context={},
        observed_at=now.isoformat(),
    )

    out = audit_runtime_payload(payload, now=now)

    assert out["status"] == "BLOCKED"
    assert out["delivery_allowed"] is False
    assert out["new_entries_allowed"] is False
    assert "TWELVEDATA_PRICE_MISSING" in out["issues"]
    assert "TWELVEDATA_OHLC_UNAVAILABLE" in out["issues"]



def test_stale_quote_after_reopen_is_explicitly_reopening_pending():
    now = datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc)
    payload = _payload(
        market_price=None,
        spot_price=None,
        delivery_price_snapshot={
            "source": "twelve_data",
            "price": None,
            "market_timestamp": None,
            "quality_status": "STALE",
        },
        price_source_status={"status": "REOPENING_PENDING", "source": "twelve_data"},
        observed_at=now.isoformat(),
    )

    out = audit_runtime_payload(payload, now=now)

    assert out["freshness_state"] == "REOPENING_PENDING"
    assert out["status"] == "BLOCKED"
    assert out["delivery_allowed"] is False
    assert out["new_entries_allowed"] is False



def test_unknown_market_calendar_fails_closed(monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("calendar unavailable")

    monkeypatch.setattr("src.runtime_guard.market_status", unavailable)
    now = datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc)

    out = audit_runtime_payload(_payload(), now=now)

    assert out["status"] == "BLOCKED"
    assert out["delivery_allowed"] is False
    assert out["new_entries_allowed"] is False
    assert "MARKET_STATUS_UNKNOWN" in out["issues"]


def test_open_market_stale_price_does_not_get_mislabelled_as_unknown_market():
    now = datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc)
    payload = _payload(
        delivery_price_snapshot={
            "source": "twelve_data",
            "price": 3788.50,
            "market_timestamp": "2026-12-04T09:00:00+00:00",
            "quality_status": "STALE",
        },
        price_source_status={"status": "STALE", "source": "twelve_data"},
        price_timestamp="2026-12-04T09:00:00+00:00",
        observed_at=now.isoformat(),
    )

    out = audit_runtime_payload(payload, now=now)

    assert out["freshness_state"] == "STALE_MARKET_OPEN"
    assert "TWELVEDATA_PRICE_STALE" in out["issues"]
    assert "MARKET_STATUS_UNKNOWN_PRICE_FRESHNESS" not in out["issues"]


def test_price_121_to_180_seconds_old_allows_report_but_blocks_new_entries():
    now = datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc)
    payload = _payload(
        price_timestamp="2026-12-04T10:27:30+00:00",
        price_source_status={"status": "LIVE", "source": "twelve_data"},
        delivery_price_snapshot={
            "snapshot_id": "snapshot-report-fresh-entry-stale",
            "source": "twelve_data",
            "price": 3788.50,
            "market_timestamp": "2026-12-04T10:27:30+00:00",
            "quality_status": "FRESH",
        },
        observed_at=now.isoformat(),
    )

    out = audit_runtime_payload(payload, now=now)

    assert out["status"] == "PASS"
    assert out["delivery_allowed"] is True
    assert out["new_entries_allowed"] is False
    assert out["issues"] == []
    assert out["entry_issues"] == ["TWELVEDATA_PRICE_TOO_OLD_FOR_NEW_ENTRY"]
    assert out["price_age_seconds"] == 150.0
