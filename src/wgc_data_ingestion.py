"""Official World Gold Council quarterly supply/demand ingestion.

Only the public chart endpoint embedded in the WGC data page is used. This
module deliberately does not call the WGC secure ETF endpoints or attempt to
download workbooks that require a sign-in. It preserves the reporting quarter,
page publication date and retrieval timestamp as separate fields.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timezone
from html import unescape
from html.parser import HTMLParser
import json
import math
import re
import uuid
from typing import Any
from urllib.parse import urlparse

import requests


WGC_PAGE_URL = "https://www.gold.org/goldhub/data/gold-demand-by-country"
WGC_SOURCE = "World Gold Council"
DATASET = "wgc_gold_supply_demand_quarterly"
ALLOWED_API_HOSTS = {"fsapi.gold.org"}
REQUEST_TIMEOUT = (8, 25)
MAX_PAGE_BYTES = 2_000_000
MAX_API_BYTES = 5_000_000

# The ETF series in this endpoint is quarterly change in physical holdings
# (tonnes), not cash subscriptions/redemptions (USD).
SERIES_MAP = {
    ("demand_quarterly", "central banks"): (
        "central_bank_net_purchases_tonnes",
        "Quarterly net purchases by central banks and other official institutions, including estimated unreported activity; tonnes; subject to revision.",
    ),
    ("demand_quarterly", "etfs"): (
        "gold_etf_demand_tonnes",
        "Quarterly change in physically-backed ETF holdings, tonnes; not USD fund flows.",
    ),
    ("demand_quarterly", "jewellery fabrication"): (
        "jewellery_demand_tonnes",
        "Jewellery fabrication, the WGC Gold Demand Trends demand measure, tonnes; distinct from end-use consumption.",
    ),
    ("demand_quarterly", "jewellery consumption"): (
        "jewellery_consumption_tonnes",
        "End-use jewellery consumption, tonnes; distinct from fabrication and inventory changes.",
    ),
    ("demand_quarterly", "total bc"): (
        "bar_coin_demand_tonnes",
        "Combined bar and coin demand, tonnes.",
    ),
    ("demand_quarterly", "technology"): (
        "technology_demand_tonnes",
        "Total technology demand, tonnes.",
    ),
    ("supply_quarterly", "mine production"): (
        "mine_production_tonnes",
        "Mine production, tonnes.",
    ),
    ("supply_quarterly", "net producer hedging"): (
        "producer_hedging_tonnes",
        "Net producer hedging, tonnes; signed values are retained.",
    ),
    ("supply_quarterly", "recycled gold"): (
        "recycling_tonnes",
        "Recycled gold supply, tonnes.",
    ),
}


class WGCIngestionError(RuntimeError):
    """Raised when official WGC source data cannot be validated."""


class _ChartEndpointParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.endpoint: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "div":
            return
        values = {key: value or "" for key, value in attrs}
        classes = set(values.get("class", "").split())
        title = values.get("data-chart-data-title", "").strip().casefold()
        endpoint = values.get("data-chart-data-endpoint", "").strip()
        if "wgc-chart-container" not in classes:
            return
        if "supply and demand statistics" not in title:
            return
        if endpoint:
            self.endpoint = endpoint


def _request_text(
    session: Any,
    url: str,
    *,
    max_bytes: int,
    allowed_hosts: set[str],
) -> str:
    try:
        response = session.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": "Intraday-Oi/1.0 (WGC public data ingestion)"},
        )
        response.raise_for_status()
        final_url = getattr(response, "url", None)
        if final_url and urlparse(final_url).hostname not in allowed_hosts:
            raise WGCIngestionError("source redirected outside the allowed host list")
    except WGCIngestionError:
        raise
    except Exception as exc:
        raise WGCIngestionError(f"source request failed: {type(exc).__name__}") from exc
    content = getattr(response, "content", None)
    if content is not None:
        if len(content) > max_bytes:
            raise WGCIngestionError("source response exceeded size limit")
        try:
            return content.decode(response.encoding or "utf-8", errors="replace")
        except AttributeError:
            pass
    text = str(getattr(response, "text", ""))
    if len(text.encode("utf-8")) > max_bytes:
        raise WGCIngestionError("source response exceeded size limit")
    return text


def _discover_endpoint(page_html: str) -> str:
    parser = _ChartEndpointParser()
    parser.feed(page_html)
    endpoint = parser.endpoint
    if not endpoint:
        raise WGCIngestionError("public WGC supply/demand chart endpoint not found")
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_API_HOSTS:
        raise WGCIngestionError("WGC chart endpoint host or scheme rejected")
    return endpoint


def _page_dates(page_html: str) -> tuple[str | None, str | None, str | None]:
    modified = re.search(r'"dateModified"\s*:\s*"([^"]+)"', page_html)
    published = re.search(r'"datePublished"\s*:\s*"([^"]+)"', page_html)
    # WGC renders the value inside nested span/time elements, so search the
    # visible text rather than raw markup. This keeps the Q3 date-alignment
    # guard active against the actual production page HTML.
    page_text = unescape(re.sub(r"<[^>]+>", " ", page_html))
    data_as_of = re.search(
        r"Data\s+as\s+of\s+(\d{1,2}\s+[A-Za-z]+),?\s+(\d{4})",
        page_text,
        flags=re.IGNORECASE,
    )

    def iso_date(match: re.Match[str] | None) -> str | None:
        if not match:
            return None
        try:
            return datetime.fromisoformat(match.group(1).replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            return None

    published_at = iso_date(published)
    modified_at = iso_date(modified)
    as_of_date = None
    if data_as_of:
        try:
            as_of_date = datetime.strptime(
                f"{data_as_of.group(1)} {data_as_of.group(2)}", "%d %B %Y"
            ).date().isoformat()
        except ValueError:
            as_of_date = None
    return published_at, modified_at, as_of_date


def _parse_quarter(value: Any) -> tuple[str, date]:
    match = re.fullmatch(r"\s*Q([1-4])\s*['’](\d{2}|\d{4})\s*", str(value))
    if not match:
        raise WGCIngestionError(f"unsupported WGC quarter label: {value!r}")
    quarter = int(match.group(1))
    year_raw = int(match.group(2))
    year = 2000 + year_raw if year_raw < 100 else year_raw
    month = quarter * 3
    period_end = date(year, month, monthrange(year, month)[1])
    return f"{year}-Q{quarter}", period_end


def _finite_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.replace(",", "").strip()
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def parse_wgc_chart_payload(
    payload: dict[str, Any],
    *,
    source_url: str = WGC_PAGE_URL,
    api_url: str,
    page_published_at: str | None = None,
    page_modified_at: str | None = None,
    page_data_as_of: str | None = None,
    retrieved_at: datetime | None = None,
    snapshot_id: str | None = None,
) -> list[dict[str, Any]]:
    """Normalize every available quarterly WGC series into auditable rows."""
    chart_data = payload.get("chartData")
    if not isinstance(chart_data, dict):
        raise WGCIngestionError("WGC response missing chartData")

    system_metadata = payload.get("system") or {}
    if not isinstance(system_metadata, dict):
        raise WGCIngestionError("WGC chart response has invalid system metadata")
    api_response_time = system_metadata.get("request_time")
    if api_response_time is not None and not isinstance(api_response_time, str):
        raise WGCIngestionError("WGC API response timestamp has invalid type")
    snapshot = str(snapshot_id or uuid.uuid4())
    try:
        snapshot = str(uuid.UUID(snapshot))
    except ValueError as exc:
        raise WGCIngestionError("invalid WGC snapshot id") from exc
    clock = retrieved_at or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    retrieved = clock.astimezone(timezone.utc).isoformat()

    output: list[dict[str, Any]] = []
    for section, section_key in (
        ("Demand_Quarterly", "demand_quarterly"),
        ("Supply_Quarterly", "supply_quarterly"),
    ):
        block = chart_data.get(section)
        if not isinstance(block, dict):
            raise WGCIngestionError(f"WGC response missing {section}")
        categories = block.get("categories")
        series = block.get("series")
        if not isinstance(categories, list) or not isinstance(series, list) or not categories:
            raise WGCIngestionError(f"invalid WGC chart shape: {section}")

        parsed_periods = [_parse_quarter(item) for item in categories]
        by_name: dict[str, dict[str, Any]] = {}
        for item in series:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip().casefold()
            if name in by_name:
                raise WGCIngestionError(f"duplicate WGC series name in {section}: {name}")
            by_name[name] = item

        required = [
            (key, metric, definition)
            for (series_section, key), (metric, definition) in SERIES_MAP.items()
            if series_section == section_key
        ]
        for series_name, metric_name, definition in required:
            item = by_name.get(series_name)
            if item is None:
                raise WGCIngestionError(f"required WGC series missing: {section}/{series_name}")
            values = item.get("data")
            if not isinstance(values, list) or len(values) != len(parsed_periods):
                raise WGCIngestionError(
                    f"WGC series length mismatch: {section}/{series_name}"
                )
            for (period, period_end), raw_value in zip(parsed_periods, values):
                value = _finite_number(raw_value)
                if value is None:
                    continue
                period_year = int(period[:4])
                historical_methodology = (
                    "WGC historical synthesis of Metals Focus and GFMS data using statistical techniques"
                    if period_year <= 2013 else "Metals Focus quarterly series"
                )
                data_coverage = (
                    "REPORTED_PLUS_ESTIMATED_UNREPORTED"
                    if metric_name == "central_bank_net_purchases_tonnes"
                    else "CHANGE_IN_PHYSICAL_HOLDINGS_TONNES"
                    if metric_name == "gold_etf_demand_tonnes"
                    else "JEWELLERY_FABRICATION_DEMAND"
                    if metric_name == "jewellery_demand_tonnes"
                    else "JEWELLERY_END_USE_CONSUMPTION"
                    if metric_name == "jewellery_consumption_tonnes"
                    else "WGC_SECTOR_AGGREGATE"
                )
                output.append({
                    "snapshot_id": snapshot,
                    "source": WGC_SOURCE,
                    "dataset": DATASET,
                    "metric": metric_name,
                    "period": period,
                    "as_of": period_end.isoformat(),
                    "value": value,
                    "unit": "tonnes",
                    "definition": definition,
                    "historical_methodology": historical_methodology,
                    "data_coverage": data_coverage,
                    "revision_policy": "SUBJECT_TO_REVISION",
                    "source_url": source_url,
                    "source_api_url": api_url,
                    "published_at": page_published_at,
                    "page_modified_at": page_modified_at,
                    "page_data_as_of": page_data_as_of,
                    "source_api_response_time": api_response_time,
                    "retrieved_at": retrieved,
                    "source_series": str(item.get("name")),
                    "source_section": section,
                    "methodology_version": "wgc-chart-normalizer-v1",
                })

    if not output:
        raise WGCIngestionError("WGC response contained no recognized quarterly observations")
    keys = [(row["metric"], row["period"]) for row in output]
    if len(keys) != len(set(keys)):
        raise WGCIngestionError("duplicate normalized WGC metric/period rows")
    expected_count = len(output)
    for row in output:
        row["snapshot_observation_count"] = expected_count
    return output


def fetch_wgc_quarterly_observations(
    *,
    session: Any = requests,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Discover and fetch the public WGC quarterly chart; fail closed on schema drift."""
    page_html = _request_text(
        session,
        WGC_PAGE_URL,
        max_bytes=MAX_PAGE_BYTES,
        allowed_hosts={"www.gold.org", "gold.org"},
    )
    endpoint = _discover_endpoint(page_html)
    api_text = _request_text(
        session,
        endpoint,
        max_bytes=MAX_API_BYTES,
        allowed_hosts=ALLOWED_API_HOSTS,
    )
    try:
        payload = json.loads(api_text)
    except json.JSONDecodeError as exc:
        raise WGCIngestionError("WGC chart endpoint did not return JSON") from exc
    if not isinstance(payload, dict) or payload.get("error"):
        raise WGCIngestionError("WGC chart endpoint returned an error payload")
    system_metadata = payload.get("system") or {}
    if not isinstance(system_metadata, dict):
        raise WGCIngestionError("WGC chart response has invalid system metadata")
    api_response_time = system_metadata.get("request_time")
    if api_response_time is not None and not isinstance(api_response_time, str):
        raise WGCIngestionError("WGC API response timestamp has invalid type")

    published_at, modified_at, page_data_as_of = _page_dates(page_html)
    snapshot_id = str(uuid.uuid4())
    rows = parse_wgc_chart_payload(
        payload,
        api_url=endpoint,
        page_published_at=published_at,
        page_modified_at=modified_at,
        page_data_as_of=page_data_as_of,
        retrieved_at=now,
        snapshot_id=snapshot_id,
    )
    latest = max(row["period"] for row in rows)
    latest_rows = [row for row in rows if row["period"] == latest]
    latest_as_of = max(row["as_of"] for row in latest_rows)
    if page_data_as_of and page_data_as_of != latest_as_of:
        raise WGCIngestionError("WGC page data-as-of date does not match latest chart quarter")
    latest_metric_names = {row["metric"] for row in latest_rows}
    missing_latest_metrics = sorted({value[0] for value in SERIES_MAP.values()} - latest_metric_names)
    ingestion_status = "AVAILABLE" if not missing_latest_metrics else "PARTIAL"
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    return {
        "status": ingestion_status,
        "source": WGC_SOURCE,
        "dataset": DATASET,
        "snapshot_id": snapshot_id,
        "source_url": WGC_PAGE_URL,
        "source_api_url": endpoint,
        "published_at": published_at,
        "page_modified_at": modified_at,
        "page_data_as_of": page_data_as_of,
        "source_api_response_time": api_response_time,
        "retrieved_at": clock.astimezone(timezone.utc).isoformat(),
        "latest_period": latest,
        "observation_count": len(rows),
        "snapshot_observation_count": len(rows),
        "metric_count": len({row["metric"] for row in rows}),
        "latest_metric_count": len(latest_rows),
        "missing_latest_metrics": missing_latest_metrics,
        "observations": rows,
        "limitations": [
            "ETF demand is the quarterly change in physical ETF holdings (tonnes), not USD fund flows.",
            "The WGC secure ETF holdings/flows endpoints are not part of this public ingestion.",
            "Quarterly central-bank demand includes estimated unreported activity; it is not comparable to WGC monthly reported-only statistics and may be revised.",
            "WGC historical data from 2010-Q1 through 2013-Q4 is a synthesized series; from 2014-Q1 onward the series is provided by Metals Focus.",
            "OTC investment demand is not separately exposed by this chart and is not inferred as a residual.",
            "Quarterly observations are structural context and must not be treated as intraday order flow.",
        ],
    }


def build_latest_wgc_metrics_packet(ingestion: dict[str, Any]) -> dict[str, Any]:
    """Return the latest-quarter packet consumed by gold_economics.py."""
    rows = ingestion.get("observations") or []
    latest_period = ingestion.get("latest_period")
    latest_rows = [row for row in rows if row.get("period") == latest_period]
    metrics = {}
    for row in latest_rows:
        metrics[row["metric"]] = {
            "value": row["value"],
            "unit": row["unit"],
            "as_of": row["as_of"],
            "period": row["period"],
            "source": row["source"],
            "source_url": row["source_url"],
            "source_api_url": row["source_api_url"],
            "published_at": row.get("published_at"),
            "page_modified_at": row.get("page_modified_at"),
            "source_api_response_time": row.get("source_api_response_time"),
            "retrieved_at": row["retrieved_at"],
            "definition": row["definition"],
            "historical_methodology": row["historical_methodology"],
            "data_coverage": row["data_coverage"],
            "revision_policy": row["revision_policy"],
        }
    return {
        "status": ingestion.get("status", "UNKNOWN"),
        "source": ingestion.get("source"),
        "dataset": ingestion.get("dataset"),
        "snapshot_id": ingestion.get("snapshot_id"),
        "snapshot_observation_count": ingestion.get("snapshot_observation_count"),
        "period": latest_period,
        "published_at": ingestion.get("published_at"),
        "page_modified_at": ingestion.get("page_modified_at"),
        "page_data_as_of": ingestion.get("page_data_as_of"),
        "source_api_response_time": ingestion.get("source_api_response_time"),
        "retrieved_at": ingestion.get("retrieved_at"),
        "metrics": metrics,
        "missing_metrics": ingestion.get("missing_latest_metrics") or [],
        "limitations": ingestion.get("limitations") or [],
    }


__all__ = [
    "WGCIngestionError",
    "fetch_wgc_quarterly_observations",
    "parse_wgc_chart_payload",
    "build_latest_wgc_metrics_packet",
]
