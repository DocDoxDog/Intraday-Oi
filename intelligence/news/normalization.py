from __future__ import annotations
import hashlib,re
from datetime import datetime
from intelligence.news.models import NewsItem,NewsSeverity

def _calendar_field(calendar: dict, *keys: str) -> tuple[str | None, str | None]:
    for key in keys:
        value = calendar.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text in {"", "-", "—", "–", "n/a", "N/A", "NA"}:
            continue
        return text, key
    return None, None


def normalize_news(raw:dict, *,detected_at:datetime)->NewsItem:
    headline=str(raw.get("headline") or "").strip(); source=str(raw.get("source") or "").strip(); url=str(raw.get("url") or "").strip(); published=raw.get("published_at")
    if not headline or not source or not url or not isinstance(published,datetime) or published.tzinfo is None: raise ValueError("INVALID_NEWS_ITEM")
    canonical=re.sub(r"\\s+"," ",headline).strip().lower()
    calendar = raw.get("calendar") or {}
    source_event_id = str(
        raw.get("external_id")
        or calendar.get("event_id")
        or ""
    ).strip()
    identity_seed = (
        f"{source}|EVENT:{source_event_id}"
        if source_event_id
        else f"{source}|{url}|{published.isoformat()}|{canonical}"
    )
    nid=hashlib.sha256(identity_seed.encode()).hexdigest()[:32]
    def _calendar_value(key: str) -> str | None:
        value = calendar.get(key)
        if value is None:
            return None
        text = str(value).strip()
        if text in {"", "-", "—", "–", "n/a", "N/A", "NA"}:
            return None
        return text or None

    retrieved_raw = calendar.get("retrieved_at")
    calendar_retrieved_at = None
    if retrieved_raw:
        try:
            calendar_retrieved_at = (
                retrieved_raw
                if isinstance(retrieved_raw, datetime)
                else datetime.fromisoformat(str(retrieved_raw).replace("Z", "+00:00"))
            )
            if calendar_retrieved_at.tzinfo is None:
                calendar_retrieved_at = None
        except (TypeError, ValueError):
            calendar_retrieved_at = None

    return NewsItem(
        news_id=nid,
        headline=headline,
        source=source,
        url=url,
        published_at=published,
        detected_at=detected_at,
        event_time=raw.get("event_time"),
        actual=_calendar_value("actual"),
        forecast=_calendar_field(calendar, "forecast", "consensus", "estimate")[0],
        previous=_calendar_field(calendar, "previous", "prev")[0],
        calendar_data_status=str(calendar.get("data_status") or "UNKNOWN"),
        actual_source=calendar.get("actual_source"),
        forecast_source=calendar.get("forecast_source") or _calendar_field(calendar, "forecast", "consensus", "estimate")[1],
        previous_source=calendar.get("previous_source") or _calendar_field(calendar, "previous", "prev")[1],
        calendar_retrieved_at=calendar_retrieved_at,
        language=str(raw.get("language") or "en"),
        category=str(raw.get("category") or "UNKNOWN"),
        entities=tuple(raw.get("entities") or ()),
        assets=tuple(raw.get("assets") or ()),
        severity=NewsSeverity(str(raw.get("severity") or "MEDIUM").upper()),
        market_channels=tuple(str(x).upper() for x in (raw.get("market_channels") or ())),
    )
