"""QuikStrike source-time and content-heartbeat instrumentation.

Capture time is deliberately kept separate from a timestamp asserted by the
source. HTTP transport headers are diagnostics only and are never promoted to
market-data timestamps.
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
import html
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
    "datadate": 5,
    "marketdate": 5,
    "asofdate": 5,
    "tradedate": 6,
    "settlementdate": 7,
}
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
            "CST": timezone(timedelta(hours=-6)),
            "CDT": timezone(timedelta(hours=-5)),
            "ET": "America/New_York",
            "EST": timezone(timedelta(hours=-5)),
            "EDT": timezone(timedelta(hours=-4)),
            "UTC": timezone.utc,
            "GMT": timezone.utc,
        }[abbreviation]
        text = text[: zone_match.start()].strip()

    for fmt in _DATETIME_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
            if zone_name is None:
                # A timestamp without a timezone cannot be normalized safely.
                return None, "UNVERIFIED", None
            zone = ZoneInfo(zone_name) if isinstance(zone_name, str) else zone_name
            parsed = parsed.replace(tzinfo=zone)
            return parsed.astimezone(timezone.utc).isoformat(), "VERIFIED", None
        except ValueError:
            continue

    # A date-like string with an unrecognized time format is not silently
    # interpreted in the bot runner's timezone.
    return None, "UNVERIFIED", None


def extract_timestamp_evidence(payload: Any, *, source: str = "JSON", limit: int = 40) -> list[dict[str, Any]]:
    """Extract only explicitly named market/update timestamp fields from JSON."""
    found: list[dict[str, Any]] = []

    def walk(node: Any, path: str) -> None:
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                normalized = _field_key(key)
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
                walk(value, child_path)
        elif isinstance(node, list):
            for index, value in enumerate(node[:500]):
                walk(value, f"{path}[{index}]")

    walk(payload, "$")
    return found[:limit]



def extract_timestamp_evidence_from_text(
    payload_text: str,
    *,
    source: str = "NETWORK_TEXT",
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Extract only explicitly named source-date fields from bounded response text.

    This handles QuikStrike HTML fragments and embedded JavaScript responses.
    It deliberately ignores generic HTTP Date/Last-Modified headers and does not
    infer dates from unlabeled values.
    """
    text = str(payload_text or "")
    if not text:
        return []
    text = text[:2_000_000]

    # Keep inline script text, while converting markup boundaries to line breaks
    # so an HTML table such as <th>Trade Date</th><td>Dec 24, 2026</td> is readable.
    text = re.sub(r"(?is)<script\b[^>]*>(.*?)</script>", r"\n\1\n", text)
    plain = html.unescape(re.sub(r"(?s)<[^>]+>", "\n", text))
    evidence = extract_labeled_timestamp_evidence(plain, source=source, limit=limit)

    field_pattern = re.compile(
        r"""["']?(lastUpdatedAt|lastUpdated|updatedAt|marketDataAsOf|asOfUtc|asOfDate|asOf|settlementTimestamp|settlementTime|tradeTimestamp|tradeTime|dataDate|marketDate|tradeDate|settlementDate|Last Updated|Updated At|Trade Date|Current Trade Date|Settlement Date|Data Date|Market Date)["']?\s*[:=]\s*(?:"([^"]+)"|'([^']+)'|(\d{4}-\d{2}-\d{2}(?:[T ][^,}\]]+)?))""",
        re.IGNORECASE,
    )
    seen = {
        (_field_key(item.get("field")), str(item.get("value") or ""))
        for item in evidence
    }
    for match in field_pattern.finditer(text):
        # A JavaScript switch label such as `case "tradeDate":` is code,
        # not a data value. Ignore it before parsing the following branch text.
        prefix = text[max(0, match.start() - 48):match.start()]
        if re.search(r"\bcase\s*$", prefix, re.IGNORECASE):
            continue
        field = match.group(1)
        value = match.group(2) or match.group(3) or match.group(4)
        if not value:
            continue
        # Keep only date/time-like values. This rejects code fragments that
        # happen to follow a switch label or a similarly named identifier.
        _stamp, precision, _date = _parse_source_value(value.strip())
        if precision not in {"VERIFIED", "DATE_ONLY"}:
            continue
        key = (_field_key(field), str(value or "").strip())
        if not key[1] or key in seen:
            continue
        seen.add(key)
        evidence.append({
            "source": source,
            "field": field,
            "path": "response.named_field",
            "value": value.strip(),
        })
        if len(evidence) >= limit:
            break
    return evidence[:limit]

def extract_labeled_timestamp_evidence(page_text: str, *, source: str = "DOM_TEXT", limit: int = 20) -> list[dict[str, Any]]:
    """Read values only when the page labels them as source/update/date metadata."""
    labels = {
        "last updated": "last_updated",
        "updated at": "updated_at",
        "as of": "as_of",
        "trade date": "trade_date",
        "current trade date": "trade_date",
        "data date": "data_date",
        "market date": "market_date",
        "as of date": "as_of_date",
        "settlement date": "settlement_date",
    }
    lines = [line.strip() for line in (page_text or "").splitlines()]
    evidence: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        if len(evidence) >= limit:
            break
        match = re.match(r"^\s*(Last Updated|Updated At|As Of Date|As Of|Current Trade Date|Trade Date|Data Date|Market Date|Settlement Date)\s*:?\s*(.*?)\s*$", line, re.I)
        if not match:
            continue
        label = re.sub(r"\s+", " ", match.group(1).lower())
        value = match.group(2).strip()
        if not value:
            # HTML table/definition-list labels often have one or more empty
            # lines between the label element and its adjacent value element.
            for candidate in lines[index + 1:index + 5]:
                if candidate.strip():
                    value = candidate.strip()
                    break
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
    transport_response_count: int | None = None,
    transport_content_type_counts: dict[str, int] | None = None,
    captured_at: str | None = None,
    data_cadence: str = "EOD_SETTLEMENT",
    data_basis: str = "QUIKSTRIKE_VOL2VOL_MOST_RECENT_FINAL_SETTLEMENT",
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
    ranked.sort(key=lambda row: (row[1], row[0]))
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

    # Only explicitly labeled data dates are eligible to act as the EOD
    # dataset date. A date-only "Last Updated" label is not a Trade Date.
    date_fields = {"tradedate", "settlementdate", "datadate", "marketdate", "asofdate"}
    date_candidates = [
        (priority, item) for priority, _, item in ranked
        if _field_key(item.get("field")) in date_fields and item.get("trade_date")
    ]
    date_candidates.sort(key=lambda pair: pair[0])
    source_trade_date = date_candidates[0][1]["trade_date"] if date_candidates else None
    source_trade_date_field = date_candidates[0][1]["field"] if date_candidates else None
    source_trade_date_source = date_candidates[0][1]["source"] if date_candidates else None

    # Compare option-data payload, not per-request image URLs, DOM ids,
    # pixel coordinates or the live Futures marker embedded in the chart.
    volatile_keys = {
        "chart_image_url", "chart_image_width", "chart_image_height", "object_id",
        "coords", "template_id", "future_markers", "screenshot", "source_screenshot",
        "captured_at", "retrieved_at",
    }
    def stable(value: Any) -> Any:
        if isinstance(value, dict):
            return {str(key): stable(item) for key, item in value.items() if str(key).lower() not in volatile_keys}
        if isinstance(value, list):
            return [stable(item) for item in value]
        return value

    heading_match = re.match(r"^\s*([A-Za-z][A-Za-z0-9._-]*\d[A-Za-z0-9._-]*)", page_heading or "")
    contract_identity = heading_match.group(1).upper() if heading_match else None
    chart = chart_data or {}
    if isinstance(chart, dict) and chart.get("strike_rows") is not None:
        stable_chart = {
            "mode": chart.get("mode"),
            "strike_rows": stable(chart.get("strike_rows") or []),
            "expected_ranges": stable(chart.get("expected_ranges") or []),
            "delta_markers": stable(chart.get("delta_markers") or []),
        }
    else:
        stable_chart = stable(chart)
    semantic_payload = {
        "contract": contract_identity,
        "chart_data": stable_chart,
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
    response_rows = [row for row in (transport_headers or []) if isinstance(row, dict)]
    def _transport_priority(row: dict[str, Any]) -> tuple[int, str, str]:
        content_type = str(row.get("content_type") or "").lower()
        priority = (
            0 if "json" in content_type
            else 1 if "html" in content_type
            else 2 if "javascript" in content_type
            else 3 if "xml" in content_type
            else 4 if "plain" in content_type or "csv" in content_type
            else 8
        )
        return priority, str(row.get("path") or ""), content_type

    # Keep application/data endpoints visible before static CSS/JS assets.
    seen_endpoints: set[tuple[str, str]] = set()
    for row in sorted(response_rows, key=_transport_priority):
        endpoint_key = (str(row.get("path") or ""), str(row.get("content_type") or ""))
        if endpoint_key in seen_endpoints:
            continue
        seen_endpoints.add(endpoint_key)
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
        if len(diagnostics) >= 24:
            break
    content_type_counts = {
        str(key): int(value)
        for key, value in (transport_content_type_counts or {}).items()
        if isinstance(value, (int, float))
    }

    return {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": captured,
        "timestamp_status": timestamp_status,
        "source_timestamp": source_timestamp,
        "source_trade_date": source_trade_date,
        "source_trade_date_field": source_trade_date_field,
        "source_trade_date_source": source_trade_date_source,
        "data_cadence": str(data_cadence or "UNKNOWN").upper(),
        "data_basis": str(data_basis or "UNKNOWN"),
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
        "transport_response_count": int(transport_response_count or len(response_rows)),
        "transport_content_type_counts": content_type_counts,
        "transport_diagnostics": diagnostics,
    }


def select_primary_heartbeat(raw_payload: dict[str, Any], parsed_payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Select the heartbeat for the actual primary expiry used by the parser.

    If the parser rolls a 0DTE front contract to the next expiry, do not carry
    the first scraped expiry's fingerprint into the primary analytical packet.
    Source date evidence remains useful when no exact expiry match exists, but
    its content fingerprint is cleared so history comparisons cannot compare
    different contracts.
    """
    parsed_payload = parsed_payload or {}
    snapshots = raw_payload.get("expiration_snapshots") or []
    top_level = raw_payload.get("quikstrike_heartbeat")
    selected_code = str(
        parsed_payload.get("primary_expiration_code")
        or parsed_payload.get("expiration_code")
        or ""
    ).strip().upper()

    if selected_code and isinstance(snapshots, list) and snapshots:
        for snapshot in snapshots:
            if not isinstance(snapshot, dict):
                continue
            selection = snapshot.get("expiration_selection") or {}
            code = str(selection.get("selected") or snapshot.get("expiration_code") or "").strip().upper()
            if code == selected_code:
                heartbeat = snapshot.get("quikstrike_heartbeat")
                if isinstance(heartbeat, dict):
                    return {**heartbeat, "content_scope_status": "MATCHED_PRIMARY_EXPIRY"}

        if isinstance(top_level, dict):
            # Retain source-level date metadata, but never compare the first
            # expiry's payload fingerprint with a different selected expiry.
            return {
                **top_level,
                "content_fingerprint": None,
                "content_scope_status": "UNMATCHED_PRIMARY_EXPIRY",
            }
        return None

    if isinstance(top_level, dict):
        return {**top_level, "content_scope_status": "SINGLE_PRIMARY_SNAPSHOT"}

    if isinstance(snapshots, list):
        for snapshot in snapshots:
            if isinstance(snapshot, dict) and isinstance(snapshot.get("quikstrike_heartbeat"), dict):
                return {
                    **snapshot["quikstrike_heartbeat"],
                    "content_scope_status": "FALLBACK_FIRST_EXPIRY",
                }
    return None



__all__ = [
    "build_quikstrike_heartbeat",
    "extract_timestamp_evidence",
    "extract_labeled_timestamp_evidence",
    "extract_timestamp_evidence_from_text",
    "select_primary_heartbeat",
]
