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
