"""Gold-relevance gate for the news pipeline.

Scheduled macro calendar rows remain conservative: explicit non-USD calendar
identity is rejected. Unscheduled geopolitical/global-risk and gold-specific
stories are allowed because their transmission to Gold is not USD-only.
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


_GLOBAL_RISK_RE = re.compile(
    r"\b(?:war|conflict|missile|airstrike|invasion|sanctions|ceasefire|"
    r"military|attack|escalat|geopolitical|shipping disruption|strait|"
    r"blockade|default|bank failure|banking stress|credit stress|liquidity crisis)\w*\b",
    re.IGNORECASE,
)

_GOLD_RE = re.compile(
    r"\b(?:gold|bullion|central bank reserves?|gold etf|safe haven|safe-haven)\b",
    re.IGNORECASE,
)


def gold_relevance(item: dict[str, Any]) -> tuple[bool, str]:
    """Return (is_gold_relevant, reason) without forcing every story into USD.

    Calendar identity is explicit and therefore stricter than free-form
    headline discovery. Global-risk and gold-specific stories bypass the
    USD-only calendar gate because their transmission can be safe-haven,
    liquidity, fiscal, trade, or supply-chain driven.
    """
    source = str(item.get("source") or "").strip()
    category = str(item.get("category") or "").strip().upper()
    event_type = str(item.get("event_type") or "").strip().upper()
    text = " ".join(str(item.get(key) or "") for key in ("headline", "summary", "title"))

    calendar = item.get("calendar") or {}
    currency = str(
        item.get("currency")
        or item.get("country")
        or calendar.get("country")
        or ""
    ).strip().upper()

    is_calendar = (
        event_type == "SCHEDULED_CALENDAR"
        or category == "MACRO"
        or "forex factory" in source.lower()
    )
    if is_calendar and currency:
        return (
            currency == "USD",
            "calendar:USD" if currency == "USD" else "calendar:not_USD",
        )

    entities = {str(x).strip().upper() for x in (item.get("entities") or ()) if str(x).strip()}
    channels = {str(x).strip().upper() for x in (item.get("market_channels") or ())}
    if "USD" in entities or "USD" in channels:
        return True, "usd_channel"

    if is_calendar and (entities & _NON_USD_CHANNELS or channels & _NON_USD_CHANNELS):
        return False, "calendar:not_USD"

    if category in {"GEOPOLITICAL", "GLOBAL_RISK", "FINANCIAL_STRESS"} or _GLOBAL_RISK_RE.search(text):
        return True, "global_risk"

    if category in {"GOLD_DEMAND", "GOLD_SPECIFIC"} or _GOLD_RE.search(text):
        return True, "gold_specific"

    if _USD_TEXT_RE.search(text):
        return True, "text:USD_MACRO"

    if source in USD_OFFICIAL_SOURCES:
        return True, f"source:{source}"

    if channels & _NON_USD_CHANNELS:
        return False, "channel:not_USD"

    return False, "not_gold_relevant"


def is_usd_news(item: dict[str, Any]) -> bool:
    return usd_relevance(item)[0]


__all__ = ["USD_OFFICIAL_SOURCES", "usd_relevance", "gold_relevance", "is_usd_news"]
