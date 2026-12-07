"""Central USD-only relevance gate for the news pipeline.

The GOLD bot now treats USD / U.S. macro news as the supported news universe.
The gate is deterministic and intentionally conservative: explicit USD calendar
identity or an unambiguous U.S. macro signal is required.
"""
from __future__ import annotations

import re
from typing import Any

USD_OFFICIAL_SOURCES = frozenset({
    "FED_MONETARY",
    "BLS_EMPLOYMENT",
    "BLS_CPI",
    "BLS_PPI",
    "BLS_JOLTS",
    "BEA_RELEASES",
    "CME",
    "Forex Factory",
})

_USD_TEXT_RE = re.compile(
    r"\b(?:usd|us\$|u\.s\.?\s+dollar|dollar|federal reserve|fomc|treasury|"
    r"nonfarm payrolls?|non-farm payrolls?|employment situation|consumer price index|"
    r"producer price index|personal consumption expenditures|core pce|"
    r"unemployment rate|average hourly earnings)\b",
    re.IGNORECASE,
)


def usd_relevance(item: dict[str, Any]) -> tuple[bool, str]:
    """Return (is_usd_relevant, reason) without guessing from generic 'US' tokens."""
    source = str(item.get("source") or "").strip()
    if source in USD_OFFICIAL_SOURCES:
        return True, f"source:{source}"

    calendar = item.get("calendar") or {}
    currency = str(
        item.get("currency")
        or item.get("country")
        or calendar.get("country")
        or ""
    ).strip().upper()
    if currency == "USD":
        return True, "currency:USD"

    entities = {str(x).strip().upper() for x in (item.get("entities") or ())}
    if "USD" in entities:
        return True, "entity:USD"

    channels = {str(x).strip().upper() for x in (item.get("market_channels") or ())}
    if "USD" in channels:
        return True, "channel:USD"

    text = " ".join(
        str(item.get(key) or "")
        for key in ("headline", "summary", "title")
    )
    if _USD_TEXT_RE.search(text):
        return True, "text:USD_MACRO"

    return False, "not_usd"


def is_usd_news(item: dict[str, Any]) -> bool:
    return usd_relevance(item)[0]


__all__ = ["USD_OFFICIAL_SOURCES", "usd_relevance", "is_usd_news"]
