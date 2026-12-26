from __future__ import annotations

from typing import Any, Mapping


def combine_news_source_health(
    sources: Mapping[str, Mapping[str, Any]],
    *,
    checked_at_utc: str | None = None,
) -> dict[str, Any]:
    """Combine independent provider health without treating a partial outage as no news."""
    normalized: dict[str, dict[str, Any]] = {}
    attempted = succeeded = failed = items = 0
    errors: list[str] = []

    for name, raw in sources.items():
        row = dict(raw or {})
        row_attempted = max(0, int(row.get("sources_attempted") or 0))
        row_succeeded = max(0, int(row.get("sources_succeeded") or 0))
        row_failed = max(0, int(row.get("sources_failed") or 0))
        row_items = max(0, int(row.get("items_returned") or 0))
        row_errors = [str(value) for value in (row.get("source_errors") or [])]

        attempted += row_attempted
        succeeded += row_succeeded
        failed += row_failed
        items += row_items
        errors.extend(f"{name}:{value}" for value in row_errors)

        normalized[str(name)] = {
            **row,
            "sources_attempted": row_attempted,
            "sources_succeeded": row_succeeded,
            "sources_failed": row_failed,
            "items_returned": row_items,
        }

    if failed and succeeded:
        status = "PARTIAL"
    elif failed:
        status = "FAILED"
    elif items == 0:
        status = "NO_NEWS"
    else:
        status = "HEALTHY"

    result: dict[str, Any] = {
        "status": status,
        "sources_attempted": attempted,
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "source_errors": errors,
        "items_returned": items,
        "sources": normalized,
        "pipeline_status": "OK",
    }
    if checked_at_utc:
        result["checked_at_utc"] = checked_at_utc
    return result


def mark_news_pipeline_failure(
    health: Mapping[str, Any] | None,
    error: BaseException | str,
) -> dict[str, Any]:
    """Mark post-ingestion processing failure without falsely reporting NO_NEWS."""
    result = dict(health or {})
    previous_status = str(result.get("status") or "NOT_RUN").upper()
    succeeded = int(result.get("sources_succeeded") or 0)
    result["status"] = "PARTIAL" if succeeded > 0 or previous_status in {"HEALTHY", "NO_NEWS", "PARTIAL"} else "FAILED"
    result["pipeline_status"] = "FAILED"
    result["pipeline_error"] = (
        type(error).__name__ if isinstance(error, BaseException) else str(error)
    )
    errors = list(result.get("source_errors") or [])
    errors.append(f"NEWS_PIPELINE:{result['pipeline_error']}")
    result["source_errors"] = errors
    return result


__all__ = ["combine_news_source_health", "mark_news_pipeline_failure"]
