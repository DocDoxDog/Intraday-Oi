from datetime import datetime, timedelta, timezone

import pytest

import src.twelve_data as td


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self):
        return self._payload


def _stamp(seconds_ago=5):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat()


def test_fetch_spot_prefers_quote_endpoint(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return FakeResponse(
            payload={
                "symbol": "XAU/USD",
                "price": "4211.25",
                "datetime": _stamp(),
                "status": "ok",
            }
        )

    monkeypatch.setattr(td.requests, "get", fake_get)
    monkeypatch.setattr(td.time, "sleep", lambda *_: None)

    result = td.fetch_spot(api_key="test")

    assert result["spot_price"] == 4211.25
    assert result["source_endpoint"] == "quote"
    assert calls == [td.QUOTE_URL]


def test_fetch_spot_falls_back_to_time_series_after_quote_500s(monkeypatch):
    calls = []
    responses = [
        FakeResponse(status_code=500),
        FakeResponse(status_code=500),
        FakeResponse(status_code=500),
        FakeResponse(
            payload={
                "status": "ok",
                "values": [
                    {
                        "close": "4208.50",
                        "datetime": _stamp(),
                    }
                ],
            }
        ),
    ]

    def fake_get(url, **kwargs):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(td.requests, "get", fake_get)
    monkeypatch.setattr(td.time, "sleep", lambda *_: None)

    result = td.fetch_spot(api_key="test")

    assert result["spot_price"] == 4208.50
    assert result["source_endpoint"] == "time_series"
    assert calls[:3] == [td.QUOTE_URL] * 3
    assert calls[3] == td.API_URL


def test_fetch_spot_rejects_stale_quote_and_uses_timestamped_series(monkeypatch):
    calls = []
    stale = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    responses = [
        FakeResponse(
            payload={
                "symbol": "XAU/USD",
                "price": "4190.0",
                "datetime": stale,
                "status": "ok",
            }
        ),
        FakeResponse(
            payload={
                "status": "ok",
                "values": [{"close": "4201.0", "datetime": _stamp()}],
            }
        ),
    ]

    def fake_get(url, **kwargs):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(td.requests, "get", fake_get)
    monkeypatch.setattr(td.time, "sleep", lambda *_: None)

    result = td.fetch_spot(api_key="test")

    assert result["spot_price"] == 4201.0
    assert result["source_endpoint"] == "time_series"
    assert calls == [td.QUOTE_URL, td.API_URL]


def test_enrich_with_canonical_price_uses_twelve_data_only_and_keeps_options_reference():
    parsed = {"future_price": 4200.0, "cfd_price": 1.0, "basis_diff": 99.0, "raw_series": {}}
    timestamp = _stamp()
    out = td.enrich_with_canonical_price(parsed, {
        "spot_price": 4188.25,
        "timestamp": timestamp,
        "age_seconds": 5,
        "max_age_seconds": 180,
        "symbol": "XAU/USD",
        "source_endpoint": "quote",
    })
    assert out["market_price"] == 4188.25
    assert out["spot_price"] == 4188.25
    assert out["cfd_price"] == 4188.25
    assert out["price_source"] == "twelve_data"
    assert out["basis_diff"] is None
    assert out["options_reference_price"] == 4200.0
    assert out["price_conversion"]["basis_aligned"] is False
    assert out["delivery_price_snapshot"]["source"] == "twelve_data"


def test_enrich_with_canonical_price_rejects_stale_twelve_data_snapshot():
    parsed = {"future_price": 4200.0}
    with pytest.raises(td.TwelveDataError, match="stale"):
        td.enrich_with_canonical_price(parsed, {
            "spot_price": 4188.25,
            "timestamp": _stamp(600),
            "age_seconds": 600,
            "max_age_seconds": 180,
        })


def test_fetch_spot_reports_all_provider_failures(monkeypatch):
    monkeypatch.setattr(
        td.requests,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code=500),
    )
    monkeypatch.setattr(td.time, "sleep", lambda *_: None)

    with pytest.raises(td.TwelveDataError) as excinfo:
        td.fetch_spot(api_key="test")

    message = str(excinfo.value)
    assert "quote:" in message
    assert "time_series:" in message



def test_fetch_spot_can_return_timestamped_last_known_quote_only_when_allowed(monkeypatch):
    stale = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    monkeypatch.setattr(
        td.requests,
        "get",
        lambda *args, **kwargs: FakeResponse(
            payload={
                "symbol": "XAU/USD",
                "price": "4190.0",
                "datetime": stale,
                "status": "ok",
            }
        ),
    )

    with pytest.raises(td.TwelveDataError, match="stale"):
        td.fetch_spot(api_key="test")

    result = td.fetch_spot(api_key="test", allow_stale=True)
    assert result["spot_price"] == 4190.0
    assert result["quality_status"] == "STALE"


def test_enrich_marks_closed_session_last_known_price_as_stale_not_live():
    parsed = {}
    timestamp = _stamp(3600)
    out = td.enrich_with_canonical_price(parsed, {
        "spot_price": 4188.25,
        "timestamp": timestamp,
        "age_seconds": 3600,
        "max_age_seconds": 180,
        "symbol": "XAU/USD",
        "source_endpoint": "quote",
        "quality_status": "STALE",
    })
    assert out["market_price"] == 4188.25
    assert out["price_source_status"]["status"] == "STALE"
    assert out["delivery_price_snapshot"]["quality_status"] == "STALE"


def test_quote_uses_last_update_at_utc_instead_of_exchange_datetime():
    now = datetime.now(timezone.utc)
    last_update = (now - timedelta(seconds=7)).isoformat()
    exchange_datetime = (now + timedelta(hours=2, minutes=44)).replace(
        tzinfo=None
    ).isoformat(sep=" ")
    payload = {
        "symbol": "XAU/USD",
        "price": "3632.69",
        "datetime": exchange_datetime,
        "timestamp": (now + timedelta(hours=2, minutes=44)).timestamp(),
        "last_update_at": last_update,
        "status": "ok",
    }

    result = td._validate_spot_payload(
        payload,
        source_endpoint="quote",
        symbol="XAU/USD",
        max_age=120,
    )

    assert result["timestamp"] == td._parse_timestamp(last_update).isoformat()
    assert result["timestamp_field"] == "last_update_at"
    assert result["age_seconds"] <= 15


def test_quote_does_not_hide_stale_last_update_at_with_fresh_datetime():
    stale_utc = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    payload = {
        "symbol": "XAU/USD",
        "price": "3632.69",
        "datetime": _stamp(5),
        "timestamp": datetime.now(timezone.utc).timestamp(),
        "last_update_at": stale_utc,
        "status": "ok",
    }

    with pytest.raises(td.TwelveDataError, match="stale"):
        td._validate_spot_payload(
            payload,
            source_endpoint="quote",
            symbol="XAU/USD",
            max_age=120,
        )


def test_quote_falls_back_to_unix_timestamp_when_last_update_at_is_absent():
    now = datetime.now(timezone.utc)
    payload = {
        "symbol": "XAU/USD",
        "price": "3632.69",
        "datetime": (now + timedelta(hours=2)).replace(tzinfo=None).isoformat(sep=" "),
        "timestamp": now.timestamp(),
        "status": "ok",
    }

    result = td._validate_spot_payload(
        payload,
        source_endpoint="quote",
        symbol="XAU/USD",
        max_age=120,
    )

    assert result["timestamp_field"] == "timestamp"
    assert result["age_seconds"] <= 15
