"""Forex Factory breaking-news collector.

This is a lightweight, source-backed discovery layer. It stores only headline
metadata and uses a relevance gate before customer delivery; it does not copy
article bodies.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from typing import Any
import json
import os
import re
from pathlib import Path

import requests


FF_NEWS_URL = "https://www.forexfactory.com/news"
STATE_PATH = Path(".runtime/ff_breaking_delivery.json")
RELEVANCE_TERMS = (
    "gold", "xau", "fed", "powell", "fomc", "treasury", "yield", "yields",
    "inflation", "cpi", "pce", "nfp", "payroll", "tariff", "sanction",
    "geopolit", "central bank", "dollar", "usd", "rate cut", "rate hike",
    "war", "iran", "israel", "ukraine", "russia", "china", "trade war",
)


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _normalize_headline(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _news_id(url: str, headline: str) -> str:
    match = re.search(r"/news/[^/?#]+", url or "")
    if match:
        return match.group(0).split("/")[-1]
    return "ff-" + sha256(_normalize_headline(headline).encode("utf-8")).hexdigest()[:20]


def _is_relevant(headline: str) -> bool:
    text = headline.casefold()
    return any(term in text for term in RELEVANCE_TERMS)


class _NewsParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._href = ""
        self._text: list[str] = []
        self._in_anchor = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        if "/news/" not in href:
            return
        self._href = href
        self._text = []
        self._in_anchor = True

    def handle_data(self, data: str) -> None:
        if self._in_anchor:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_anchor:
            headline = _clean(" ".join(self._text))
            href = self._href
            if headline:
                self.items.append({"headline": headline, "url": href})
            self._href = ""
            self._text = []
            self._in_anchor = False


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {"seen": []}
    try:
        value = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {"seen": []}
    except (OSError, json.JSONDecodeError):
        return {"seen": []}


def _save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    seen = list(dict.fromkeys(state.get("seen") or []))[-500:]
    STATE_PATH.write_text(
        json.dumps({"seen": seen}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fetch_ff_breaking_news(
    *,
    now: datetime | None = None,
    timeout: int = 15,
    url: str = FF_NEWS_URL,
) -> list[dict[str, Any]]:
    detected_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    response = requests.get(
        url,
        timeout=(6, timeout),
        headers={
            "User-Agent": "Intraday-Oi-BreakingNews/1.0",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    response.raise_for_status()

    parser = _NewsParser()
    parser.feed(response.text)
    parser.close()

    rows: list[dict[str, Any]] = []
    seen_local: set[str] = set()
    for raw in parser.items:
        headline = raw["headline"]
        if not _is_relevant(headline):
            continue
        news_id = _news_id(raw["url"], headline)
        if news_id in seen_local:
            continue
        seen_local.add(news_id)
        rows.append({
            "news_id": news_id,
            "headline": headline,
            "source": "Forex Factory",
            "url": raw["url"] if raw["url"].startswith("http") else "https://www.forexfactory.com" + raw["url"],
            "published_at_utc": detected_at.isoformat(),
            "impact_tag": "BREAKING",
            "summary_snippet": "",
            "detected_at_utc": detected_at.isoformat(),
        })
    return rows[:5]


def collect_new_ff_breaking(
    *,
    now: datetime | None = None,
    timeout: int = 15,
) -> list[dict[str, Any]]:
    try:
        rows = fetch_ff_breaking_news(now=now, timeout=timeout)
    except requests.RequestException as exc:
        print(f"⚠️ Forex Factory breaking feed unavailable: {type(exc).__name__}: {exc}")
        return []
    except Exception as exc:
        print(f"⚠️ Forex Factory breaking parser failed: {type(exc).__name__}: {exc}")
        return []

    state = _load_state()
    seen = set(str(x) for x in state.get("seen") or [])
    fresh = [row for row in rows if str(row.get("news_id")) not in seen]
    if fresh:
        state["seen"] = list(seen | {str(row.get("news_id")) for row in fresh})
        _save_state(state)
    return fresh
