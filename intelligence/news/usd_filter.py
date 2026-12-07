"""Central USD-only relevance gate for the news pipeline.

The GOLD bot now treats USD / U.S. macro news as the supported news universe.
Explicit non-USD calendar identity always wins over generic source names.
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
    r"\b(?:usd|us\$|u\.s\.?\s+dollar|u\.s\.?\s+(?:cpi|ppi|pce|gdp|nfp|payrolls?)|"
    r"us\s+(?:cpi|ppi|pce|gdp|nfp|payrolls?)|dollar|federal reserve|fomc|treasury|"
    r"nonfarm payrolls?|non-farm payrolls?|employment situation|consumer price index|"
    r"producer price index|personal consumption expenditures|core pce|"
    r"unemployment rate|average hourly earnings)\b",
    re.IGNORECASE,
)

_NON_USD_CHANNELS = frozenset({"EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD", "CNY"})


def usd_relevance(item: dict[str, Any]) -> tuple[bool, str]:
    """Return (is_usd_relevant, reason) conservatively.

    Explicit currency/country/entities are evaluated before source allowlists,
    so a Forex Factory EUR row cannot become USD news merely because the source
    itself is approved.
    """
    source = str(item.get("source") or "").strip()

    calendar = item.get("calendar") or {}
    currency = str(
        item.get("currency")
        or item.get("country")
        or calendar.get("country")
        or ""
    ).strip().upper()
    if currency:
        return (
            currency == "USD",
            "currency:USD" if currency == "USD" else "currency:not_USD",
        )

    entities = {str(x).strip().upper() for x in (item.get("entities") or ()) if str(x).strip()}
    if entities:
        if "USD" in entities:
            return True, "entity:USD"
        if entities & _NON_USD_CHANNELS:
            return False, "entity:not_USD"

    channels = {str(x).strip().upper() for x in (item.get("market_channels") or ())}
    if "USD" in channels:
        return True, "channel:USD"
    if channels & _NON_USD_CHANNELS:
        return False, "channel:not_USD"

    if source in USD_OFFICIAL_SOURCES:
        return True, f"source:{source}"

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
