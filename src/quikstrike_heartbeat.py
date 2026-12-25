"""QuikStrike source-time and content-heartbeat instrumentation.

Capture time is deliberately kept separate from a timestamp asserted by the
source. HTTP transport headers are diagnostics only and are never promoted to
market-data timestamps.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


_FIELD_PRIORITY = {
    "lastupdated": 0,
    "lastupdatedat": 0,
    "updatedat": 1,
    "asof": 2,
    "asofutc": 2,
    "marketdataasof": 2,
    "settlementtimestamp": 3,
    "settlementtime": 3,
    "tradetimestamp": 4,
    "tradetime": 4,
    "settlementdate": 5,
    "tradedate": 6,
}
_DATE_ONLY_FIELDS = {"settlementdate", "tradedate"}
_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%m/%d/%Y %I:%M:%S %p",
    "%m/%d/%Y %I:%M %p",
    "%b %d, %Y %I:%M:%S %p",
    "%b %d, %Y %I:%M %p",
    "%B %d, %Y %I:%M:%S %p",
    "%B %d, %Y %I:%M %p",
)
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y%m%d",
    "%m/%d/%Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d %b %Y",
)


def _field_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _parse_source_value(value: Any) -> tuple[str | None, str, str | None]:
    """Return (UTC timestamp, precision status, ISO trade date)."""
    if value is None or isinstance(value, bool):
        return None, "UNVERIFIED", None

    if isinstance(value, (int, float)):
        numeric = float(value)
        if numeric > 100_000_000_000:
            numeric /= 1000.0
        if numeric > 1_000_000_000:
            try:
                return datetime.fromtimestamp(numeric, timezone.utc).isoformat(), "VERIFIED", None
            except (OverflowError, OSError, ValueError):
                return None, "UNVERIFIED", None

    text = str(value).strip()
    if not text:
        return None, "UNVERIFIED", None

    # Date-only metadata is useful, but it is not an intraday update time.
    for fmt in _DATE_FORMATS:
        try:
            parsed_date = datetime.strptime(text, fmt).date()
            return None, "DATE_ONLY", parsed_date.isoformat()
        except ValueError:
            continue

    # Parse explicitly zoned ISO timestamps first.
    iso_text = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso_text)
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).isoformat(), "VERIFIED", None
        return None, "UNVERIFIED", None
    except ValueError:
        pass

    zone_name = None
    zone_match = re.search(r"\s+(CT|CST|CDT|ET|EST|EDT|UTC|GMT)$", text, re.I)
    if zone_match:
        abbreviation = zone_match.group(1).upper()
        zone_name = {
            "CT": "America/Chicago",
            "CST": "America/Chicago",
            "CDT": "America/Chicago",
            "ET": "America/New_York",
            "EST": "America/New_York",
            "EDT": "America/New_York",
            "UTC": "UTC",
            "GMT": "UTC",
        }[abbreviation]
        text = text[: zone_match.start()].strip()

    for fmt in _DATETIME_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
            if zone_name is None:
                # A timestamp without a timezone cannot be normalized safely.
                return None, "UNVERIFIED", None
            parsed = parsed.replace(tzinfo=ZoneInfo(zone_name))
            return parsed.astimezone(timezone.utc).isoformat(), "VERIFIED", None
        except ValueError:
            continue

    # A date-like string with an unrecognized time format is not silently
    # interpreted in the bot runner's timezone.
    return None, "UNVERIFIED", None


def extract_timestamp_evidence(payload: Any, *, source: str = "JSON", limit: int = 40) -> list[dict[str, Any]]:
    """Extract only explicitly named market/update timestamp fields from JSON."""
    found: list[dict[str, Any]] = []

    def walk(node: Any, path: str, inherited_field: str | None = None) -> None:
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                normalized = _field_key(key)
                candidate_field = normalized if normalized in _FIELD_PRIORITY else inherited_field
                child_path = f"{path}.{key}"
                if normalized in _FIELD_PRIORITY and not isinstance(value, (dict, list)):
                    found.append({
                        "source": source,
                        "field": str(key),
                        "path": child_path,
                        "value": value,
                    })
                elif normalized in _FIELD_PRIORITY and isinstance(value, dict):
                    for nested_key in ("value", "timestamp", "datetime", "date", "utc"):
                        if nested_key in value and not isinstance(value[nested_key], (dict, list)):
                            found.append({
                                "source": source,
                                "field": str(key),
                                "path": f"{child_path}.{nested_key}",
                                "value": value[nested_key],
                            })
                walk(value, child_path, candidate_field)
        elif isinstance(node, list):
            for index, value in enumerate(node[:500]):
                walk(value, f"{path}[{index}]", inherited_field)

    walk(payload, "$")
    return found[:limit]


def extract_labeled_timestamp_evidence(page_text: str, *, source: str = "DOM_TEXT", limit: int = 20) -> list[dict[str, Any]]:
    """Read values only when the page labels them as source/update/date metadata."""
    labels = {
        "last updated": "last_updated",
        "updated at": "updated_at",
        "as of": "as_of",
        "trade date": "trade_date",
        "settlement date": "settlement_date",
    }
    lines = [line.strip() for line in (page_text or "").splitlines()]
    evidence: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        if len(evidence) >= limit:
            break
        match = re.match(r"^\s*(Last Updated|Updated At|As Of|Trade Date|Settlement Date)\s*:?\s*(.*?)\s*$", line, re.I)
        if not match:
            continue
        label = re.sub(r"\s+", " ", match.group(1).lower())
        value = match.group(2).strip()
        if not value and index + 1 < len(lines):
            value = lines[index + 1].strip()
        if value:
            evidence.append({
                "source": source,
                "field": labels[label],
                "path": f"body.text[{index}]",
                "value": value,
            })
    return evidence


def _safe_path(value: Any) -> str | None:
    if not value:
        return None
    try:
        parts = urlsplit(str(value))
        return parts.path or "/"
    except Exception:
        return None


def build_quikstrike_heartbeat(
    *,
    chart_data: dict[str, Any] | None,
    page_heading: str | None,
    object_id: str | None = None,
    chart_image_url: str | None = None,
    timestamp_evidence: list[dict[str, Any]] | None = None,
    transport_headers: list[dict[str, Any]] | None = None,
    captured_at: str | None = None,
) -> dict[str, Any]:
    """Build a content heartbeat without confusing scrape time with source time."""
    captured = captured_at or datetime.now(timezone.utc).isoformat()
    evidence = list(timestamp_evidence or [])
    ranked = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        field = _field_key(item.get("field"))
        if field not in _FIELD_PRIORITY:
            continue
        raw_value = item.get("value")
        source_timestamp, precision, trade_date = _parse_source_value(raw_value)
        ranked.append((
            _FIELD_PRIORITY[field],
            0 if precision == "VERIFIED" else 1 if precision == "DATE_ONLY" else 2,
            {
                "source": str(item.get("source") or "UNKNOWN"),
                "field": str(item.get("field") or ""),
                "path": str(item.get("path") or ""),
                "value": str(raw_value) if raw_value is not None else None,
                "source_timestamp": source_timestamp,
                "precision": precision,
                "trade_date": trade_date,
            },
        ))
    ranked.sort(key=lambda row: (row[0], row[1]))
    selected = ranked[0][2] if ranked else None
    if selected and selected["precision"] == "VERIFIED" and selected["source_timestamp"]:
        timestamp_status = "VERIFIED"
        source_timestamp = selected["source_timestamp"]
    elif selected and selected["precision"] == "DATE_ONLY":
        timestamp_status = "DATE_ONLY"
        source_timestamp = None
    else:
        timestamp_status = "UNVERIFIED" if selected else "MISSING"
        source_timestamp = None

    source_trade_date = None
    for _, _, item in ranked:
        if item.get("trade_date"):
            source_trade_date = item["trade_date"]
            break

    semantic_payload = {
        "heading": page_heading or "",
        "object_id": object_id or "",
        "chart_data": chart_data or {},
    }
    encoded = json.dumps(
        semantic_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    fingerprint = sha256(encoded).hexdigest()

    diagnostics = []
    for row in (transport_headers or [])[:12]:
        if not isinstance(row, dict):
            continue
        diagnostics.append({
            "host": row.get("host"),
            "path": row.get("path"),
            "status": row.get("status"),
            "content_type": row.get("content_type"),
            "date": row.get("date"),
            "last_modified": row.get("last_modified"),
            "etag": row.get("etag"),
            "age": row.get("age"),
        })

    return {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": captured,
        "timestamp_status": timestamp_status,
        "source_timestamp": source_timestamp,
        "source_trade_date": source_trade_date,
        "timestamp_evidence": [
            {
                "source": item["source"],
                "field": item["field"],
                "path": item["path"],
                "value": item["value"],
                "precision": item["precision"],
            }
            for _, _, item in ranked[:12]
        ],
        "selected_timestamp_field": selected.get("field") if selected else None,
        "selected_timestamp_source": selected.get("source") if selected else None,
        "data_object_id": str(object_id) if object_id else None,
        "chart_image_path": _safe_path(chart_image_url),
        "content_fingerprint": fingerprint,
        "transport_diagnostics": diagnostics,
    }


__all__ = [
    "build_quikstrike_heartbeat",
    "extract_timestamp_evidence",
    "extract_labeled_timestamp_evidence",
]
