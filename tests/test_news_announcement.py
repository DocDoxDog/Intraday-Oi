from datetime import datetime, timezone

import requests
import pytest

from src.news_announcement import (
    NewsItem,
    _category,
    _relevance,
    format_news_announcement,
)


def test_gold_relevant_news_is_classified():
    text = "Federal Reserve interest rate and inflation"
    assert _category(text) == "MONETARY_POLICY"
    assert _relevance(text) == "HIGH"


def test_news_announcement_is_source_only():
    item = NewsItem(
        source="FED_MONETARY",
        external_id="abc",
        headline="Federal Reserve statement",
        summary="details",
        url="https://www.federalreserve.gov/example",
        published_at=datetime(2026, 10, 2, tzinfo=timezone.utc).isoformat(),
        detected_at=datetime(2026, 10, 2, tzinfo=timezone.utc).isoformat(),
        category="MONETARY_POLICY",
        relevance="HIGH",
        rights_status="SOURCE_POLICY_REVIEW",
    )
    text = format_news_announcement([item])
    assert "NEWS ANNOUNCEMENT" in text
    assert item.headline in text
    assert item.url in text
    assert "source announcement เท่านั้น" in text
    assert "details" not in text


def test_xml_rows_handles_leading_bom_and_whitespace():
    from src.news_announcement import _xml_rows
    xml = "\ufeff  \n<rss><channel><item><title>Fed</title><link>https://example.com/fed</link></item></channel></rss>"
    rows = list(_xml_rows(xml))
    assert rows[0]["title"] == "Fed"
    assert rows[0]["link"] == "https://example.com/fed"


def test_collect_news_keeps_valid_feeds_when_one_source_is_broken(monkeypatch):
    from src.news_announcement import collect_news
    good = "<rss><channel><item><title>Federal Reserve interest rate decision</title><link>https://example.com/1</link><pubDate>Thu, 02 Oct 2026 10:00:00 GMT</pubDate></item></channel></rss>"

    class Response:
        def __init__(self, body):
            self.text = body
            self.status_code = 200
        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        if url.endswith("press_monetary.xml"):
            return Response("<html>blocked</html>")
        return Response(good)

    monkeypatch.setattr("src.news_announcement.requests.get", fake_get)
    items = collect_news(
        detected_at=datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc),
        max_items_per_source=1,
    )
    assert items
    assert any(item.source != "FED_MONETARY" for item in items)


def test_free_calendar_values_survive_normalization():
    from datetime import datetime, timezone
    from intelligence.news.normalization import normalize_news

    detected = datetime(2026, 10, 8, 4, 0, tzinfo=timezone.utc)
    event_time = datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc)
    item = normalize_news(
        {
            "headline": "USD — FOMC Meeting Minutes",
            "source": "Forex Factory",
            "url": "https://www.forexfactory.com/calendar/",
            "published_at": event_time,
            "event_time": event_time,
            "category": "MACRO",
            "severity": "HIGH",
            "calendar": {"actual": "", "forecast": "-", "previous": "4.50%"},
        },
        detected_at=detected,
    )
    row = item.as_legacy_dict()
    assert row["actual"] is None
    assert row["forecast"] is None
    assert row["previous"] == "4.50%"
    assert row["event_time"] == event_time.isoformat()


def test_news_announcement_renders_actual_forecast_previous_without_invention():
    item = {
        "category": "MACRO",
        "headline": "USD — FOMC Meeting Minutes",
        "source": "Forex Factory",
        "published_at": "2026-10-08T05:00:00+00:00",
        "event_time": "2026-10-08T05:00:00+00:00",
        "detected_at": "2026-10-08T04:00:00+00:00",
        "actual": None,
        "forecast": "-",
        "previous": "4.50%",
        "url": "https://www.forexfactory.com/calendar/",
    }
    text = format_news_announcement([item])
    assert "สถานะ: UPCOMING" in text
    assert "Actual: —" in text
    assert "Forecast: -" in text
    assert "Previous: 4.50%" in text


def test_forex_factory_provider_keeps_actual_forecast_previous(monkeypatch):
    from intelligence.news import providers

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return [{
                "title": "FOMC Meeting Minutes",
                "country": "USD",
                "date": "2026-10-08T05:00:00+00:00",
                "impact": "High",
                "actual": "4.00%",
                "forecast": "4.25%",
                "previous": "4.50%",
            }]

    monkeypatch.setattr(providers, "_get", lambda *args, **kwargs: Response())
    rows = providers.fetch_forex_factory_calendar()
    assert rows[0]["calendar"]["actual"] == "4.00%"
    assert rows[0]["calendar"]["forecast"] == "4.25%"
    assert rows[0]["calendar"]["previous"] == "4.50%"


def test_forex_factory_html_enriches_released_actual_without_api_key(monkeypatch):
    from intelligence.news import providers

    class JsonResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return [{
                "title": "Crude Oil Inventories",
                "country": "USD",
                "date": "2026-10-07T18:00:00+00:00",
                "impact": "High",
                "actual": "",
                "forecast": "1.9M",
                "previous": "0.9M",
            }]

    html = """
    <table class="calendar__table">
      <tr class="calendar__row calendar_row">
        <td class="calendar__cell calendar__date date">Wed Oct 7</td>
        <td class="calendar__cell calendar__time time">7:00pm</td>
        <td class="calendar__cell calendar__currency currency">USD</td>
        <td class="calendar__cell calendar__impact impact"><span title="High Impact Expected"></span></td>
        <td class="calendar__cell calendar__event event">Crude Oil Inventories</td>
        <td class="calendar__cell calendar__actual actual"><span>-3.2M</span></td>
        <td class="calendar__cell calendar__forecast forecast"><span class="calendar-forecast">1.9M</span></td>
        <td class="calendar__cell calendar__previous previous"><span class="calendar-previous">0.9M</span></td>
      </tr>
    </table>
    """

    class Response:
        def __init__(self, payload=None, body=""):
            self._payload = payload
            self.text = body
        def raise_for_status(self):
            return None
        def json(self):
            return self._payload

    def fake_get(url, **kwargs):
        if url.endswith("ff_calendar_thisweek.json"):
            return Response(JsonResponse().json())
        return Response(body=html)

    monkeypatch.setattr(providers, "_get", fake_get)
    rows = providers.fetch_forex_factory_calendar()
    assert rows[0]["calendar"]["actual"] == "-3.2M"
    assert rows[0]["calendar"]["actual_source"] == "forexfactory_html"
    assert rows[0]["calendar"]["data_status"] == "HTML_ENRICHED"


def test_missing_calendar_placeholders_are_unknown_not_literal_dash():
    from intelligence.news.normalization import normalize_news

    detected = datetime(2026, 10, 8, 4, 0, tzinfo=timezone.utc)
    event_time = datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc)
    item = normalize_news(
        {
            "headline": "USD — FOMC Meeting Minutes",
            "source": "Forex Factory",
            "url": "https://www.forexfactory.com/calendar/",
            "published_at": event_time,
            "event_time": event_time,
            "category": "MACRO",
            "severity": "HIGH",
            "calendar": {
                "actual": "",
                "forecast": "-",
                "previous": "4.50%",
                "data_status": "HTML_ENRICHED",
                "actual_source": None,
                "forecast_source": "forexfactory_json",
                "previous_source": "forexfactory_html",
            },
        },
        detected_at=detected,
    )
    row = item.as_legacy_dict()
    assert row["actual"] is None
    assert row["forecast"] is None
    assert row["previous"] == "4.50%"
    assert row["event_status"] == "UPCOMING"
    assert row["calendar_data_status"] == "HTML_ENRICHED"
    assert row["previous_source"] == "forexfactory_html"



def test_forex_factory_html_preserves_event_id(monkeypatch):
    from intelligence.news import providers

    class JsonResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return [{
                "title": "Consumer Price Index y/y",
                "country": "USD",
                "date": "2026-10-08T05:00:00+00:00",
                "impact": "High",
                "actual": "",
                "forecast": "2.7%",
                "previous": "2.9%",
            }]

    html = """
    <table class="calendar__table">
      <tr class="calendar__row" data-eventid="991234">
        <td class="calendar__cell calendar__date date">Thu Oct 8</td>
        <td class="calendar__cell calendar__time time">1:00am</td>
        <td class="calendar__cell calendar__currency currency">USD</td>
        <td class="calendar__cell calendar__impact impact"><span title="High Impact Expected"></span>High</td>
        <td class="calendar__cell calendar__event event">Consumer Price Index y/y</td>
        <td class="calendar__cell calendar__actual actual"><span>2.8%</span></td>
        <td class="calendar__cell calendar__forecast forecast"><span>2.7%</span></td>
        <td class="calendar__cell calendar__previous previous"><span>2.9%</span></td>
      </tr>
    </table>
    """

    class Response:
        def __init__(self, payload=None, body=""):
            self._payload = payload
            self.text = body
        def raise_for_status(self):
            return None
        def json(self):
            return self._payload

    def fake_get(url, **kwargs):
        if url.endswith("ff_calendar_thisweek.json"):
            return Response(JsonResponse().json())
        return Response(body=html)

    monkeypatch.setattr(providers, "_get", fake_get)
    rows = providers.fetch_forex_factory_calendar()
    assert rows[0]["calendar"]["event_id"] == "991234"
    assert rows[0]["calendar"]["actual_source"] == "forexfactory_html"


def test_normalization_uses_stable_calendar_event_identity():
    from intelligence.news.normalization import normalize_news
    detected = datetime(2026, 10, 8, 4, 0, tzinfo=timezone.utc)
    base = {
        "headline": "USD — CPI",
        "source": "Forex Factory",
        "url": "https://www.forexfactory.com/calendar/",
        "published_at": detected,
        "event_time": detected,
        "calendar": {"event_id": "991234"},
        "severity": "HIGH",
    }
    first = normalize_news(base, detected_at=detected)
    changed = dict(base)
    changed["published_at"] = datetime(2026, 10, 8, 4, 15, tzinfo=timezone.utc)
    changed["headline"] = "USD — CPI (revised)"
    second = normalize_news(changed, detected_at=detected)
    assert first.news_id == second.news_id


def test_normalization_preserves_rich_market_channels():
    from intelligence.news.normalization import normalize_news
    detected = datetime(2026, 10, 8, 4, 0, tzinfo=timezone.utc)
    item = normalize_news(
        {
            "headline": "Federal Reserve interest rate decision",
            "source": "FED_MONETARY",
            "url": "https://www.federalreserve.gov/example",
            "published_at": detected,
            "category": "MONETARY_POLICY",
            "severity": "HIGH",
            "market_channels": ["RATES", "USD", "LIQUIDITY"],
        },
        detected_at=detected,
    )
    row = item.as_legacy_dict()
    assert set(["RATES", "USD", "LIQUIDITY"]).issubset(set(row["market_channels"]))



def test_forex_factory_retry_policy_does_not_retry_permanent_4xx(monkeypatch):
    from intelligence.news import providers

    response = requests.Response()
    response.status_code = 403

    calls = {"count": 0}

    def fake_get(*args, **kwargs):
        calls["count"] += 1
        raise requests.HTTPError("forbidden", response=response)

    monkeypatch.setattr(providers.requests, "get", fake_get)
    with pytest.raises(requests.HTTPError):
        providers._get("https://example.com")
    assert calls["count"] == 1


def test_forex_factory_retry_policy_retries_transient_503(monkeypatch):
    from intelligence.news import providers

    response = requests.Response()
    response.status_code = 503

    calls = {"count": 0}

    def fake_get(*args, **kwargs):
        calls["count"] += 1
        raise requests.HTTPError("temporarily unavailable", response=response)

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda *_: None)
    with pytest.raises(requests.HTTPError):
        providers._get("https://example.com")
    assert calls["count"] == 3


def test_forex_factory_provider_maps_consensus_and_prev_aliases(monkeypatch):
    from intelligence.news import providers

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return [{
                "title": "ADP Employment",
                "country": "USD",
                "date": "2026-10-08T05:00:00+00:00",
                "impact": "High",
                "actual": "",
                "consensus": "95K",
                "prev": "90K",
            }]

    monkeypatch.setattr(providers, "_get", lambda *args, **kwargs: Response())
    rows = providers.fetch_forex_factory_calendar(enrich_html=False)
    assert rows[0]["calendar"]["forecast"] == "95K"
    assert rows[0]["calendar"]["previous"] == "90K"


def test_normalization_maps_estimate_and_prev_aliases():
    from datetime import datetime, timezone
    from intelligence.news.normalization import normalize_news

    detected = datetime(2026, 10, 8, 4, 0, tzinfo=timezone.utc)
    item = normalize_news(
        {
            "headline": "USD — ADP Employment",
            "source": "Free Feed",
            "url": "https://example.com/adp",
            "published_at": detected,
            "event_time": detected,
            "category": "MACRO",
            "severity": "HIGH",
            "calendar": {"estimate": "95K", "prev": "90K"},
        },
        detected_at=detected,
    )
    row = item.as_legacy_dict()
    assert row["forecast"] == "95K"
    assert row["previous"] == "90K"


def test_news_collection_health_distinguishes_partial_failure_from_no_news(monkeypatch):
    from src.news_announcement import (
        NewsSource,
        collect_news_with_health,
    )

    sources = (
        NewsSource("EMPTY_OK", "https://feed.test/empty.xml", "rss"),
        NewsSource("BLOCKED", "https://feed.test/blocked.xml", "rss"),
    )
    monkeypatch.setattr("src.news_announcement.NEWS_SOURCES", sources)

    class Response:
        def __init__(self, body, content_type="application/rss+xml"):
            self.text = body
            self.headers = {"content-type": content_type}
        def raise_for_status(self):
            return None

    def fake_get(url, **_kwargs):
        if url.endswith("blocked.xml"):
            return Response("<html>blocked</html>", "text/html")
        return Response("<rss><channel></channel></rss>")

    monkeypatch.setattr("src.news_announcement.requests.get", fake_get)
    result = collect_news_with_health(
        detected_at=datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    )

    assert result.items == []
    assert result.status == "PARTIAL"
    assert result.sources_attempted == 2
    assert result.sources_succeeded == 1
    assert result.sources_failed == 1
    assert result.source_errors == ("BLOCKED:ValueError",)


def test_news_collection_health_reports_no_news_only_when_all_sources_healthy(monkeypatch):
    from src.news_announcement import (
        NewsSource,
        collect_news_with_health,
    )

    sources = (
        NewsSource("EMPTY_A", "https://feed.test/a.xml", "rss"),
        NewsSource("EMPTY_B", "https://feed.test/b.xml", "rss"),
    )
    monkeypatch.setattr("src.news_announcement.NEWS_SOURCES", sources)

    class Response:
        text = "<rss><channel></channel></rss>"
        headers = {"content-type": "application/rss+xml"}
        def raise_for_status(self):
            return None

    monkeypatch.setattr("src.news_announcement.requests.get", lambda *_args, **_kwargs: Response())
    result = collect_news_with_health()

    assert result.status == "NO_NEWS"
    assert result.sources_attempted == 2
    assert result.sources_succeeded == 2
    assert result.sources_failed == 0
