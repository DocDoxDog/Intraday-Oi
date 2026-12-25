from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from intelligence.news.providers import fetch_gdelt, fetch_forex_factory_calendar
from intelligence.news.normalization import normalize_news
from intelligence.news.dedupe import cluster_news
from intelligence.news.usd_filter import gold_relevance


@dataclass(frozen=True)
class FreeNewsCollectionResult:
    """A best-effort discovery result that preserves per-provider failures."""

    items: list[Any]
    clusters: list[Any]
    status: str
    sources_attempted: int
    sources_succeeded: int
    sources_failed: int
    source_errors: tuple[str, ...]
    source_status: dict[str, str]
    raw_items: int

    def health_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "sources_attempted": self.sources_attempted,
            "sources_succeeded": self.sources_succeeded,
            "sources_failed": self.sources_failed,
            "source_errors": list(self.source_errors),
            "items_returned": len(self.items),
            "raw_items": self.raw_items,
            "source_status": dict(self.source_status),
        }


def collect_free_news_with_health(
    *, detected_at: datetime | None = None
) -> FreeNewsCollectionResult:
    """Collect GDELT and Forex Factory independently; one outage must not erase the other."""
    now = detected_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("DETECTED_AT_MUST_BE_TIMEZONE_AWARE")

    provider_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    source_status: dict[str, str] = {}
    succeeded = 0

    providers = (
        ("GDELT", lambda: fetch_gdelt()),
        ("FOREX_FACTORY_CALENDAR", lambda: fetch_forex_factory_calendar()),
    )
    for source_name, fetch in providers:
        try:
            rows = fetch()
            if not isinstance(rows, list):
                raise ValueError("INVALID_PROVIDER_PAYLOAD")
            provider_rows.extend(
                dict(row) for row in rows if isinstance(row, dict)
            )
            source_status[source_name] = "HEALTHY"
            succeeded += 1
        except Exception as exc:
            # Preserve partial data and expose only a stable error class; do not
            # leak URLs, request headers, tokens, or provider payloads downstream.
            source_status[source_name] = "FAILED"
            errors.append(f"{source_name}:{type(exc).__name__}")

    cutoff = now.astimezone(timezone.utc).timestamp() - 72 * 3600
    future_limit = now.astimezone(timezone.utc).timestamp() + 5 * 60
    scheduled_future_limit = now.astimezone(timezone.utc).timestamp() + 7 * 24 * 3600
    items = []
    normalization_failures = 0
    for row in provider_rows:
        try:
            if not gold_relevance(row)[0]:
                continue
            item = normalize_news(row, detected_at=now)
            published_at = item.published_at
            if published_at.tzinfo is None:
                continue
            ts = published_at.astimezone(timezone.utc).timestamp()
            event_time = getattr(item, "event_time", None)
            if event_time is not None and event_time.tzinfo is not None:
                event_ts = event_time.astimezone(timezone.utc).timestamp()
            else:
                event_ts = ts
            scheduled = (
                event_time is not None
                or str(row.get("event_type") or "").upper() == "SCHEDULED_CALENDAR"
            )
            # Forex Factory uses the scheduled release timestamp in its
            # published_at field. Future calendar rows must remain eligible
            # until their event window; headline discovery may only be a few
            # minutes ahead because provider clocks can differ slightly.
            if scheduled:
                if cutoff <= event_ts <= scheduled_future_limit:
                    items.append(item)
            elif cutoff <= ts <= future_limit:
                items.append(item)
        except Exception:
            # A malformed record must not discard healthy rows from the same
            # provider response. Count it so data health is not overstated.
            normalization_failures += 1
            continue

    if normalization_failures:
        errors.append(f"NEWS_NORMALIZATION:{normalization_failures}_INVALID_ROWS")
    clusters = []
    if items:
        try:
            clusters = cluster_news(items)
        except Exception as exc:
            errors.append(f"NEWS_CLUSTER:{type(exc).__name__}")
    failed = len(errors)
    attempted = len(providers)
    if failed and succeeded:
        status = "PARTIAL"
    elif failed:
        status = "FAILED"
    elif not items:
        status = "NO_NEWS"
    else:
        status = "HEALTHY"

    return FreeNewsCollectionResult(
        items=items,
        clusters=clusters,
        status=status,
        sources_attempted=attempted,
        sources_succeeded=succeeded,
        sources_failed=failed,
        source_errors=tuple(errors),
        source_status=source_status,
        raw_items=len(provider_rows),
    )


def collect_free_news(*, detected_at: datetime | None = None) -> tuple[list, list]:
    """Backward-compatible list API; production should use the health-aware result."""
    result = collect_free_news_with_health(detected_at=detected_at)
    return result.items, result.clusters
