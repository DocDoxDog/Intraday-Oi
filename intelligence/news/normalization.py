from __future__ import annotations
import hashlib
import re
from decimal import Decimal, InvalidOperation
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


_MEASUREMENT_RE = re.compile(
    r"^\\s*([+-]?(?:\\d{1,3}(?:,\\d{3})+|\\d+)(?:\\.\\d+)?|[+-]?\\.\\d+)\\s*([A-Za-z%]+)?\\s*$"
)


def validate_surprise(
    actual: str | None,
    forecast: str | None,
    *,
    actual_source: str | None,
    forecast_source: str | None,
) -> dict[str, str | None]:
    """Compare actual vs forecast only when both source and units are verifiable.

    The result is numerical and neutral (above/below/in-line); it does not
    infer whether the outcome is bullish or bearish for gold.
    """
    if not actual:
        return {
            "status": "NOT_RELEASED",
            "value": None,
            "unit": None,
            "direction": None,
        }
    if not forecast:
        return {
            "status": "FORECAST_UNAVAILABLE",
            "value": None,
            "unit": None,
            "direction": None,
        }
    if not str(actual_source or "").strip() or not str(forecast_source or "").strip():
        return {
            "status": "SOURCE_UNVERIFIED",
            "value": None,
            "unit": None,
            "direction": None,
        }

    actual_match = _MEASUREMENT_RE.fullmatch(str(actual).strip())
    forecast_match = _MEASUREMENT_RE.fullmatch(str(forecast).strip())
    if actual_match is None or forecast_match is None:
        return {
            "status": "NON_NUMERIC",
            "value": None,
            "unit": None,
            "direction": None,
        }

    try:
        actual_value = Decimal(actual_match.group(1).replace(",", ""))
        forecast_value = Decimal(forecast_match.group(1).replace(",", ""))
    except InvalidOperation:
        return {
            "status": "NON_NUMERIC",
            "value": None,
            "unit": None,
            "direction": None,
        }
    if not actual_value.is_finite() or not forecast_value.is_finite():
        return {
            "status": "NON_FINITE",
            "value": None,
            "unit": None,
            "direction": None,
        }

    actual_unit = (actual_match.group(2) or "").casefold()
    forecast_unit = (forecast_match.group(2) or "").casefold()
    if actual_unit != forecast_unit:
        return {
            "status": "UNIT_MISMATCH",
            "value": None,
            "unit": None,
            "direction": None,
        }

    difference = actual_value - forecast_value
    direction = "ABOVE" if difference > 0 else "BELOW" if difference < 0 else "IN_LINE"
    return {
        "status": "VALIDATED",
        "value": format(difference.normalize(), "f"),
        "unit": actual_unit or None,
        "direction": direction,
    }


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

    actual = _calendar_value("actual")
    forecast_value, forecast_key = _calendar_field(calendar, "forecast", "consensus", "estimate")
    actual_source = calendar.get("actual_source")
    forecast_source = calendar.get("forecast_source")
    surprise = validate_surprise(
        actual,
        forecast_value,
        actual_source=actual_source,
        forecast_source=forecast_source,
    )

    return NewsItem(
        news_id=nid,
        headline=headline,
        source=source,
        url=url,
        published_at=published,
        detected_at=detected_at,
        event_time=raw.get("event_time"),
        actual=actual,
        forecast=forecast_value,
        previous=_calendar_field(calendar, "previous", "prev")[0],
        calendar_data_status=str(calendar.get("data_status") or "UNKNOWN"),
        actual_source=actual_source,
        forecast_source=forecast_source,
        surprise_status=str(surprise["status"]),
        surprise_value=surprise["value"],
        surprise_unit=surprise["unit"],
        surprise_direction=surprise["direction"],
        previous_source=calendar.get("previous_source") or _calendar_field(calendar, "previous", "prev")[1],
        calendar_retrieved_at=calendar_retrieved_at,
        language=str(raw.get("language") or "en"),
        category=str(raw.get("category") or "UNKNOWN"),
        entities=tuple(raw.get("entities") or ()),
        assets=tuple(raw.get("assets") or ()),
        severity=NewsSeverity(str(raw.get("severity") or "MEDIUM").upper()),
        market_channels=tuple(str(x).upper() for x in (raw.get("market_channels") or ())),
    )
