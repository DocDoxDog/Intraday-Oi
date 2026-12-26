from datetime import datetime, timezone
from types import SimpleNamespace

from intelligence.news import providers


def test_forex_factory_html_enrichment_only_receives_usd_events(monkeypatch):
    events = [
        {
            "title": "ECB Rate Decision",
            "country": "EUR",
            "date": "2026-12-25T10:00:00+00:00",
            "impact": "High",
        },
        {
            "title": "Core PCE Price Index m/m",
            "country": "USD",
            "date": "2026-12-25T13:30:00+00:00",
            "impact": "High",
        },
        {
            "title": "BoE Rate Decision",
            "country": "GBP",
            "date": "2026-12-25T14:00:00+00:00",
            "impact": "High",
        },
        {
            "title": "GDP q/q",
            "country": "USD",
            "date": "2026-12-25T15:00:00+00:00",
            "impact": "Medium",
        },
    ]
    responses = [
        SimpleNamespace(json=lambda: events),
        SimpleNamespace(text="<html></html>"),
    ]
    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        return responses.pop(0)

    seen = []

    def fake_enrich(payload, html_text, *, year):
        seen.extend((row["country"], row["title"]) for row in payload)
        for event in payload:
            event.setdefault("calendar", {})["match"] = "EXACT_OR_UNIQUE"
            event["calendar"]["actual"] = f"actual-{event['title']}"
        return len(payload), len(payload)

    monkeypatch.setattr(providers, "_get", fake_get)
    monkeypatch.setattr(providers, "_enrich_calendar_from_html", fake_enrich)

    rows = providers.fetch_forex_factory_calendar(
        url="https://example.test/calendar.json",
        html_url="https://example.test/calendar.html",
        enrich_html=True,
    )

    assert seen == [
        ("USD", "Core PCE Price Index m/m"),
        ("USD", "GDP q/q"),
    ]
    assert [row["headline"] for row in rows] == [
        "USD — Core PCE Price Index m/m",
        "USD — GDP q/q",
    ]
    assert rows[0]["calendar"]["actual"] == "actual-Core PCE Price Index m/m"
    assert rows[1]["calendar"]["actual"] == "actual-GDP q/q"
    assert all(row["calendar"]["data_status"] == "HTML_ENRICHED" for row in rows)
    assert requested == [
        "https://example.test/calendar.json",
        "https://example.test/calendar.html",
    ]


def test_forex_factory_no_usd_events_does_not_fail_html_enrichment(monkeypatch):
    events = [{
        "title": "ECB Rate Decision",
        "country": "EUR",
        "date": "2026-12-25T10:00:00+00:00",
        "impact": "High",
    }]
    responses = [SimpleNamespace(json=lambda: events)]
    monkeypatch.setattr(providers, "_get", lambda url, **kwargs: responses.pop(0))

    rows = providers.fetch_forex_factory_calendar(enrich_html=True)
    assert rows == []
