"""Reconcile calendar, official and discovery evidence into Gold events."""
from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
import re
from typing import Any

_OFFICIAL_PREFIXES = ("FED_", "BLS_", "BEA_", "CME", "ECB")
_CALENDAR_NAMES = {"FOREX FACTORY", "FOREX FACTORY CALENDAR"}
_DISCOVERY_NAMES = {"GDELT"}

_FAMILY_RULES = (
    ("NFP", ("nonfarm", "non-farm", "payroll", "employment situation")),
    ("UNEMPLOYMENT", ("unemployment", "jobless rate", "jobless claims", "initial claims", "continuing claims")),
    ("WAGES", ("average hourly", "hourly earnings", "wage", "pay growth")),
    ("CPI", ("consumer price", "cpi")),
    ("PCE", ("personal consumption expenditures", "core pce", "pce")),
    ("PPI", ("producer price", "ppi")),
    ("GDP", ("gross domestic product", "gdp")),
    ("FOMC", ("fomc", "federal reserve", "fed decision", "interest rate decision")),
    ("RETAIL_SALES", ("retail sales", "consumer spending")),
    ("PMI", ("pmi", "ism manufacturing", "ism services")),
    ("GEOPOLITICS", ("war", "conflict", "missile", "airstrike", "invasion", "sanctions", "ceasefire", "attack")),
)
_MATCHABLE_FAMILIES = {
    "FOMC", "GDP", "CPI", "PCE", "PPI", "NFP", "UNEMPLOYMENT",
    "WAGES", "RETAIL_SALES", "PMI",
}


def _text(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(key) or "") for key in ("headline", "summary", "title")).strip()


def _has_word(text: str, word: str) -> bool:
    """Match a complete English keyword, allowing simple plural suffixes."""
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?:s|es)?(?![a-z0-9])", text) is not None


def _family(item: dict[str, Any]) -> str:
    text = _text(item).casefold()
    for name, words in _FAMILY_RULES:
        if any(_has_word(text, word) for word in words):
            return name
    return str(item.get("category") or "OTHER").upper()


def _role(item: dict[str, Any]) -> str:
    source = str(item.get("source") or "").strip().upper()
    category = str(item.get("category") or "").upper()
    if source in _CALENDAR_NAMES or "FOREX FACTORY" in source:
        return "CALENDAR"
    if source in _DISCOVERY_NAMES or "GDELT" in source:
        return "DISCOVERY"
    if source.startswith(_OFFICIAL_PREFIXES) or source.endswith("_RELEASES"):
        return "OFFICIAL"
    if category in {"GEOPOLITICAL", "GLOBAL_RISK"}:
        return "DISCOVERY"
    return "MARKET_SOURCE"


def _time(item: dict[str, Any]) -> datetime | None:
    for key in ("event_time", "published_at", "published_at_utc"):
        raw = item.get(key)
        if isinstance(raw, datetime):
            return raw.astimezone(timezone.utc) if raw.tzinfo else None
        if raw:
            try:
                parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                continue
            return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    return None


def _similarity(left: dict[str, Any], right: dict[str, Any]) -> float:
    normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
    a, b = normalize(_text(left)), normalize(_text(right))
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _matches(calendar: dict[str, Any], official: dict[str, Any]) -> bool:
    calendar_time, official_time = _time(calendar), _time(official)
    if calendar_time is None or official_time is None:
        return False
    if abs((calendar_time - official_time).total_seconds()) > 3 * 60 * 60:
        return False
    family = _family(calendar)
    if family != _family(official):
        return False
    return _similarity(calendar, official) >= 0.35 or family in _MATCHABLE_FAMILIES


def _present(value: Any) -> bool:
    return value is not None and value != ""


def _merge(calendar: dict[str, Any], official: dict[str, Any]) -> dict[str, Any]:
    row = dict(calendar)
    calendar_values = calendar.get("calendar")
    calendar_values = calendar_values if isinstance(calendar_values, dict) else {}

    # Calendar consensus and published values are nested by some providers.
    for field in ("forecast", "actual", "previous"):
        if not _present(row.get(field)) and _present(calendar_values.get(field)):
            row[field] = calendar_values[field]

    row["fact_source"] = official.get("source")
    row["fact_status"] = "OFFICIAL_CONFIRMED"
    row["official_url"] = official.get("url")
    row["consensus_source"] = calendar.get("source")
    row["source_provenance"] = list(dict.fromkeys((
        str(calendar.get("source") or "UNKNOWN"),
        str(official.get("source") or "UNKNOWN"),
    )))

    # Official release values take precedence, including legitimate zero values.
    for field in ("actual", "previous"):
        if _present(official.get(field)):
            row[field] = official[field]
    if _present(official.get("category")):
        row["fact_category"] = official["category"]
    return row


def reconcile_news_evidence(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [dict(item) for item in (items or []) if isinstance(item, dict)]
    officials = [item for item in rows if _role(item) == "OFFICIAL"]
    used_official: set[int] = set()
    output: list[dict[str, Any]] = []

    for calendar in (item for item in rows if _role(item) == "CALENDAR"):
        candidates = [
            (index, item)
            for index, item in enumerate(officials)
            if index not in used_official and _matches(calendar, item)
        ]
        if candidates:
            # Consume one best official record only. Duplicate or secondary
            # official records remain independently visible as OFFICIAL_ONLY.
            index, best = max(
                candidates,
                key=lambda pair: (
                    _similarity(calendar, pair[1]),
                    str(pair[1].get("published_at") or ""),
                ),
            )
            used_official.add(index)
            output.append(_merge(calendar, best))
        else:
            row = dict(calendar)
            calendar_values = row.get("calendar")
            calendar_values = calendar_values if isinstance(calendar_values, dict) else {}
            for field in ("forecast", "actual", "previous"):
                if not _present(row.get(field)) and _present(calendar_values.get(field)):
                    row[field] = calendar_values[field]
            row["consensus_source"] = calendar.get("source")
            row["fact_status"] = "CALENDAR_ONLY"
            row["source_provenance"] = [str(calendar.get("source") or "UNKNOWN")]
            output.append(row)

    official_index = 0
    for item in rows:
        role = _role(item)
        if role == "CALENDAR":
            continue
        copied = dict(item)
        if role == "OFFICIAL":
            if official_index in used_official:
                official_index += 1
                continue
            copied.setdefault("fact_source", item.get("source"))
            copied.setdefault("fact_status", "OFFICIAL_ONLY")
            copied.setdefault("source_provenance", [str(item.get("source") or "UNKNOWN")])
            official_index += 1
        else:
            copied.setdefault("fact_status", "DISCOVERY_ONLY" if role == "DISCOVERY" else "MARKET_CONTEXT")
            copied.setdefault("source_provenance", [str(item.get("source") or "UNKNOWN")])
        output.append(copied)

    # Preserve the distinction between a reconciled event and an unmatched
    # official row even when their timestamps/headlines are identical.
    deduped: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in output:
        key = (
            str(row.get("event_time") or row.get("published_at") or ""),
            _family(row),
            str(row.get("headline") or "").strip().casefold(),
            str(row.get("fact_status") or ""),
        )
        existing = deduped.get(key)
        if existing is None or len(row.get("source_provenance") or []) > len(existing.get("source_provenance") or []):
            deduped[key] = row
    return list(deduped.values())


__all__ = ["reconcile_news_evidence"]
