"""Deterministic macro/news announcement ingestion for the GOLD OI bot.

This phase intentionally separates:
- source collection
- relevance filtering
- deduplication
- customer announcement

LLM interpretation is not performed here. Headlines and timestamps stay tied
to the source item so later analyst claims can cite the exact evidence.
"""

from __future__ import annotations

import hashlib
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable

import requests

from intelligence.news.usd_filter import is_usd_news


@dataclass(frozen=True)
class NewsSource:
    key: str
    url: str
    kind: str
    rights_status: str = "SOURCE_POLICY_REVIEW"


@dataclass(frozen=True)
class NewsCollectionResult:
    """Collection health distinguishes an empty healthy feed set from outages."""

    items: list[NewsItem]
    status: str
    sources_attempted: int
    sources_succeeded: int
    sources_failed: int
    source_errors: tuple[str, ...]
    items_returned: int


@dataclass(frozen=True)
class NewsItem:
    source: str
    external_id: str
    headline: str
    summary: str | None
    url: str
    published_at: str | None
    detected_at: str
    category: str
    relevance: str
    rights_status: str
    market_channels: tuple[str, ...] = ()
    freshness: str = "UNKNOWN"

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "external_id": self.external_id,
            "headline": self.headline,
            "summary": self.summary,
            "url": self.url,
            "published_at": self.published_at,
            "detected_at": self.detected_at,
            "category": self.category,
            "relevance": self.relevance,
            "rights_status": self.rights_status,
            "market_channels": list(self.market_channels),
            "freshness": self.freshness,
        }


NEWS_SOURCES = (
    NewsSource("FED_MONETARY", "https://www.federalreserve.gov/feeds/press_monetary.xml", "rss"),
    NewsSource("BLS_EMPLOYMENT", "https://www.bls.gov/feed/empsit.rss", "rss"),
    NewsSource("BLS_CPI", "https://www.bls.gov/feed/cpi.rss", "rss"),
    NewsSource("BLS_PPI", "https://www.bls.gov/feed/ppi.rss", "rss"),
    NewsSource("BLS_JOLTS", "https://www.bls.gov/feed/jolts.rss", "rss"),
    NewsSource("BEA_RELEASES", "https://apps.bea.gov/rss/rss.xml", "rss"),
)

_CATEGORY_KEYWORDS = {
    "MONETARY_POLICY": (
        "federal reserve", "fomc", "fed ", "interest rate", "policy rate",
        "monetary policy", "rate decision", "rate cut", "rate hike",
    ),
    "INFLATION": (
        "consumer price index", "cpi", "producer price index", "ppi",
        "inflation", "prices", "personal consumption expenditures", "pce",
    ),
    "LABOR": (
        "employment situation", "nonfarm payroll", "payroll", "unemployment",
        "job openings", "jolts", "wages", "labor market",
    ),
    "GROWTH": (
        "gross domestic product", "gdp", "personal income", "personal outlays",
        "consumer spending", "economic growth",
    ),
    "RATES_LIQUIDITY": (
        "treasury", "yield", "liquidity", "balance sheet", "policy rates",
    ),
}

_GOLD_RELEVANCE_KEYWORDS = (
    "gold", "dollar", "dxy", "yield", "treasury", "real yield",
    "federal reserve", "fomc", "interest rate", "inflation", "cpi", "ppi",
    "pce", "employment", "payroll", "unemployment", "jolts", "gdp",
    "liquidity", "central bank", "geopolit", "recession",
)


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def _parse_time(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def _market_channels(text: str) -> list[str]:
    haystack = text.lower()
    channels: list[str] = []
    rules = {
        "RATES": ("interest rate", "policy rate", "fomc", "fed ", "rate cut", "rate hike"),
        "REAL_YIELD": ("real yield", "tips", "real rate"),
        "USD": ("dollar", "dxy", "usd", "exchange rate"),
        "INFLATION": ("cpi", "ppi", "pce", "inflation", "prices"),
        "LABOR": ("employment", "payroll", "unemployment", "jolts", "wages"),
        "GROWTH": ("gdp", "growth", "consumer spending", "personal income"),
        "LIQUIDITY": ("liquidity", "balance sheet", "treasury", "yield curve"),
        "RISK_SENTIMENT": ("geopolit", "sanctions", "war", "crisis", "recession", "financial stability"),
        "GOLD_DEMAND": ("gold", "central bank", "reserve", "etf"),
    }
    for channel, keywords in rules.items():
        if any(keyword in haystack for keyword in keywords):
            channels.append(channel)
    return channels


def _freshness(published_at: str | None, detected_at: datetime) -> str:
    if not published_at:
        return "UNKNOWN"
    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        age_hours = max(0.0, (detected_at.astimezone(timezone.utc) - published.astimezone(timezone.utc)).total_seconds() / 3600.0)
    except (TypeError, ValueError):
        return "UNKNOWN"
    if age_hours <= 6:
        return "FRESH"
    if age_hours <= 24:
        return "RECENT"
    if age_hours <= 72:
        return "AGING"
    return "STALE"


def _category(text: str) -> str:
    haystack = text.lower()
    for category, keywords in _CATEGORY_KEYWORDS.items():
        if any(keyword in haystack for keyword in keywords):
            return category
    return "OTHER"


def _relevance(text: str) -> str:
    haystack = text.lower()
    hits = sum(1 for keyword in _GOLD_RELEVANCE_KEYWORDS if keyword in haystack)
    if hits >= 2:
        return "HIGH"
    if hits == 1:
        return "MEDIUM"
    return "LOW"


def _xml_rows(xml_text: str) -> Iterable[dict]:
    cleaned = (xml_text or "").lstrip("\ufeff\x00 \t\r\n")
    # Public feeds occasionally contain XML-invalid control bytes. Remove only
    # characters forbidden by XML 1.0; never alter printable feed content.
    cleaned = "".join(
        ch for ch in cleaned
        if ch in "\t\n\r" or ord(ch) >= 0x20
    )
    # Some public feeds/proxies prepend a few bytes before the XML declaration.
    # Remove only leading junk; never invent feed content.
    xml_start = cleaned.find("<")
    if xml_start > 0:
        cleaned = cleaned[xml_start:]
    root = ET.fromstring(cleaned)
    # RSS 2.0 and Atom both appear in public economic feeds.
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag not in {"item", "entry"}:
            continue
        row = {}
        for child in list(node):
            key = child.tag.rsplit("}", 1)[-1].lower()
            if key == "link" and child.attrib.get("href"):
                row["link"] = child.attrib["href"]
            elif child.text:
                row[key] = child.text
        if row:
            yield row


def _to_item(source: NewsSource, row: dict, detected_at: datetime) -> NewsItem | None:
    headline = _clean_text(row.get("title"))
    url = (row.get("link") or row.get("guid") or "").strip()
    summary = _clean_text(row.get("description") or row.get("summary") or row.get("content"))
    if not headline or not url:
        return None

    external_raw = (row.get("guid") or row.get("id") or url or headline).strip()
    external_id = hashlib.sha256(external_raw.encode("utf-8")).hexdigest()[:40]
    text = f"{headline} {summary}"
    return NewsItem(
        source=source.key,
        external_id=external_id,
        headline=headline,
        summary=summary or None,
        url=url,
        published_at=_parse_time(row.get("pubdate") or row.get("published") or row.get("updated")),
        detected_at=detected_at.isoformat(),
        category=_category(text),
        relevance=_relevance(text),
        rights_status=source.rights_status,
        market_channels=tuple(_market_channels(text)),
        freshness=_freshness(_parse_time(row.get("pubdate") or row.get("published") or row.get("updated")), detected_at),
    )


def collect_news_with_health(
    *,
    detected_at: datetime | None = None,
    timeout_seconds: int = 15,
    max_items_per_source: int = 8,
) -> NewsCollectionResult:
    now = detected_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("DETECTED_AT_MUST_BE_TIMEZONE_AWARE")

    output: list[NewsItem] = []
    seen: set[tuple[str, str]] = set()
    source_errors: list[str] = []
    sources_succeeded = 0

    for source in NEWS_SOURCES:
        try:
            response = requests.get(
                source.url,
                timeout=timeout_seconds,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; Intraday-Oi-News/1.0)",
                    "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.1",
                },
            )
            response.raise_for_status()
            headers = getattr(response, "headers", {}) or {}
            content_type = (headers.get("content-type") or "").lower()
            body = response.text
            body_prefix = str(body or "").lstrip().lower()
            is_html = (
                "html" in content_type
                or body_prefix.startswith("<html")
                or body_prefix.startswith("<!doctype html")
            )
            if is_html and source.key != "BEA_RELEASES":
                raise ValueError("UNEXPECTED_HTML_RESPONSE")
            if "html" in content_type and source.key == "BEA_RELEASES":
                # BEA may serve its releases page instead of the RSS document.
                # Keep the source-backed page usable without inventing dates.
                links = re.findall(
                    r'href=["\']([^"\']*/news/[^"\']+)["\'][^>]*>(.*?)</a>',
                    body,
                    flags=re.I | re.S,
                )
                rows = [
                    {
                        "title": _clean_text(title),
                        "link": ("https://www.bea.gov" + href) if href.startswith("/") else href,
                    }
                    for href, title in links
                    if _clean_text(title)
                ]
            else:
                rows = list(_xml_rows(body))
            sources_succeeded += 1
            for row in rows[: max(1, int(max_items_per_source))]:
                item = _to_item(source, row, now)
                if item is None or item.relevance == "LOW":
                    continue
                if not is_usd_news(item.as_dict()):
                    continue
                key = (item.source, item.external_id)
                if key in seen:
                    continue
                seen.add(key)
                output.append(item)
        except Exception as exc:
            source_errors.append(f"{source.key}:{type(exc).__name__}")

    output.sort(
        key=lambda item: (
            item.published_at is not None,
            item.published_at or "",
        ),
        reverse=True,
    )
    if source_errors:
        # Preserve partial success; diagnostics are returned to logs, never to
        # customer-facing text as if they were market facts.
        print("⚠️  News source errors: " + " | ".join(source_errors)[:1800])

    sources_attempted = len(NEWS_SOURCES)
    sources_failed = len(source_errors)
    if sources_failed == 0:
        status = "HEALTHY" if output else "NO_NEWS"
    elif sources_succeeded:
        status = "PARTIAL"
    else:
        status = "FAILED"
    return NewsCollectionResult(
        items=output,
        status=status,
        sources_attempted=sources_attempted,
        sources_succeeded=sources_succeeded,
        sources_failed=sources_failed,
        source_errors=tuple(source_errors),
        items_returned=len(output),
    )


def collect_news(
    *,
    detected_at: datetime | None = None,
    timeout_seconds: int = 15,
    max_items_per_source: int = 8,
) -> list[NewsItem]:
    """Backward-compatible list API; use collect_news_with_health for diagnostics."""
    result = collect_news_with_health(
        detected_at=detected_at,
        timeout_seconds=timeout_seconds,
        max_items_per_source=max_items_per_source,
    )
    return result.items


def _event_status(actual: object, event_time: object, detected_at: object) -> str:
    if actual not in (None, ""):
        return "RELEASED"
    if event_time:
        try:
            event_dt = datetime.fromisoformat(str(event_time).replace("Z", "+00:00"))
            if event_dt.tzinfo is None:
                return "UNKNOWN"
            ref_dt = (
                datetime.fromisoformat(str(detected_at).replace("Z", "+00:00"))
                if detected_at
                else datetime.now(timezone.utc)
            )
            if ref_dt.tzinfo is None:
                return "UNKNOWN"
            return "UPCOMING" if event_dt.astimezone(timezone.utc) > ref_dt.astimezone(timezone.utc) else "RELEASED"
        except (TypeError, ValueError):
            return "UNKNOWN"
    return "SCHEDULED"


def format_news_announcement(items: list[NewsItem | dict], *, limit: int = 3) -> str:
    """Render source-backed announcements with verified calendar fields when available."""
    rows = items[: max(1, int(limit))]
    lines = ["<b>🚨 NEWS ANNOUNCEMENT</b>", ""]
    for row in rows:
        actual = forecast = previous = event_time = None
        if isinstance(row, dict):
            category = row.get("category") or "OTHER"
            headline = row.get("headline") or "UNKNOWN"
            source = row.get("source") or "UNKNOWN"
            published = row.get("published_at") or "UNKNOWN"
            url = row.get("url") or ""
            actual = row.get("actual")
            forecast = row.get("forecast")
            previous = row.get("previous")
            event_time = row.get("event_time")
        else:
            category = row.category
            headline = row.headline
            source = row.source
            published = row.published_at or "UNKNOWN"
            url = row.url

        status = _event_status(actual, event_time, row.get("detected_at") if isinstance(row, dict) else None)
        impact_tier = row.get("impact_tier") if isinstance(row, dict) else None
        news_score = row.get("news_score") if isinstance(row, dict) else None
        gold_bias = row.get("gold_bias") if isinstance(row, dict) else None
        why_it_matters = row.get("why_it_matters") if isinstance(row, dict) else None
        cross_source = row.get("cross_source_count") if isinstance(row, dict) else None

        lines.extend([
            f"<b>{html.escape(str(category))}</b>",
            html.escape(str(headline)),
            f"Source: {html.escape(str(source))} | {html.escape(str(published))}",
            f"สถานะ: {status}",
            f"Impact: {html.escape(str(impact_tier)) if impact_tier else '—'}"
            + (f" | Score: {html.escape(str(news_score))}" if news_score is not None else ""),
            f"Gold bias: {html.escape(str(gold_bias)) if gold_bias else 'UNKNOWN'}",
            f"Cross-source: {html.escape(str(cross_source)) if cross_source else '1'}",
            f"Actual: {html.escape(str(actual)) if actual not in (None, '') else '—'}",
            f"Forecast: {html.escape(str(forecast)) if forecast not in (None, '') else '—'}",
            f"Previous: {html.escape(str(previous)) if previous not in (None, '') else '—'}",
            f"Why it matters: {html.escape(str(why_it_matters))}" if why_it_matters else "",
            html.escape(str(url)),
            "",
        ])
    lines.append("หมายเหตุ: source announcement เท่านั้น • Analyst จะนำ Actual/Forecast/Previous ไปพิจารณาร่วมกับ market evidence เมื่อมีข้อมูลยืนยัน")
    return "\n".join(lines).strip()
