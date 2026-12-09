"""Reconcile news evidence into one point-in-time Gold event.

Roles:
- CALENDAR: consensus/forecast timing (Forex Factory).
- OFFICIAL: first-party release evidence (Fed/BLS/BEA/ECB/CME feeds).
- DISCOVERY: broad geopolitical discovery (e.g. GDELT).

The reconciler never invents Actual/Forecast values. It only merges provenance,
prefers official fact evidence, and keeps the calendar event as the identity
when consensus is available.
"""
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

def _text(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k) or "") for k in ("headline", "summary", "title")).strip()

def _family(item: dict[str, Any]) -> str:
    text = _text(item).casefold()
    for name, words in _FAMILY_RULES:
        if any(word in text for word in words):
            return name
    category = str(item.get("category") or "").upper()
    return category or "OTHER"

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
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                return dt.astimezone(timezone.utc) if dt.tzinfo else None
            except (TypeError, ValueError):
                continue
    return None

def _sim(a: dict[str, Any], b: dict[str, Any]) -> float:
    left = re.sub(r"[^a-z0-9]+", " ", _text(a).casefold()).strip()
    right = re.sub(r"[^a-z0-9]+", " ", _text(b).casefold()).strip()
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()

def _match(calendar: dict[str, Any], candidate: dict[str, Any]) -> bool:
    left_t, right_t = _time(calendar), _time(candidate)
    if left_t is None or right_t is None:
        return False
    delta_minutes = abs((left_t - right_t).total_seconds()) / 60.0
    if delta_minutes > 180:
        return False
    left_family, right_family = _family(calendar), _family(candidate)
    if left_family != right_family:
        return False
    return _sim(calendar, candidate) >= 0.35 or left_family in {"FOMC", "GDP", "CPI", "PCE", "PPI", "NFP", "UNEMPLOYMENT", "WAGES", "RETAIL_SALES", "PMI"}

def _merge(calendar: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any]:
    row = dict(calendar)
    best = max(candidates, key=lambda x: (_sim(calendar, x), str(x.get("published_at") or ""))) if candidates else None
    sources = list(dict.fromkeys(
        [str(calendar.get("source") or "UNKNOWN")]
        + [str(x.get("source") or "UNKNOWN") for x in candidates]
    ))
    if best:
        row["fact_source"] = best.get("source")
        row["fact_status"] = "OFFICIAL_CONFIRMED"
        row["source_provenance"] = sources
        row["official_url"] = best.get("url")
        # First-party releases own the factual value. The calendar remains the
        # consensus/timing source and is not allowed to overwrite an official
        # Actual/Previous once verified.
        if best.get("actual"):
            row["actual"] = best.get("actual")
        if best.get("previous"):
            row["previous"] = best.get("previous")
        if best.get("category"):
            row["fact_category"] = best.get("category")
    row["consensus_source"] = calendar.get("source")
    row["source_provenance"] = sources or [str(row.get("source") or "UNKNOWN")]
    return row

def reconcile_news_evidence(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [dict(x) for x in (items or []) if isinstance(x, dict)]
    calendars = [x for x in rows if _role(x) == "CALENDAR"]
    officials = [x for x in rows if _role(x) == "OFFICIAL"]
    used_official: set[int] = set()
    output: list[dict[str, Any]] = []

    for calendar in calendars:
        matches = []
        for idx, official in enumerate(officials):
            if idx in used_official:
                continue
            if _match(calendar, official):
                matches.append((idx, official))
        if matches:
            for idx, _ in matches:
                used_official.add(idx)
            output.append(_merge(calendar, [item for _, item in matches]))
        else:
            row = dict(calendar)
            row["consensus_source"] = calendar.get("source")
            row["fact_status"] = "CALENDAR_ONLY"
            row["source_provenance"] = [str(calendar.get("source") or "UNKNOWN")]
            output.append(row)

    for row_index, row in enumerate(rows):
        role = _role(row)
        if role == "CALENDAR":
            continue
        if role == "OFFICIAL":
            # Track source rows by their original index; rows.index(row) is
            # unsafe when two source records have identical payloads.
            official_index = None
            for idx, official in enumerate(officials):
                if official is row:
                    official_index = idx
                    break
            if official_index is not None and official_index in used_official:
                continue
            copied = dict(row)
            copied.setdefault("fact_source", row.get("source"))
            copied.setdefault("fact_status", "OFFICIAL_ONLY")
            copied.setdefault("source_provenance", [str(row.get("source") or "UNKNOWN")])
            output.append(copied)
            continue
        copied = dict(row)
        copied.setdefault("fact_status", "DISCOVERY_ONLY" if role == "DISCOVERY" else "MARKET_CONTEXT")
        copied.setdefault("source_provenance", [str(row.get("source") or "UNKNOWN")])
        output.append(copied)

    # Stable de-duplication after reconciliation.
    deduped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in output:
        key = (
            str(row.get("event_time") or row.get("published_at") or ""),
            _family(row),
            str(row.get("headline") or "").strip().casefold(),
        )
        existing = deduped.get(key)
        if existing is None or len(row.get("source_provenance") or []) > len(existing.get("source_provenance") or []):
            deduped[key] = row
    return list(deduped.values())

__all__ = ["reconcile_news_evidence"]
