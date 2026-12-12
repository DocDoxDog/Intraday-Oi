"""Point-in-time data integrity guards.

Snapshots fail closed unless they include an explicit availability clock.
Published time alone is not proof that the system had retrieved the information.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

AVAILABILITY_CLOCK_FIELDS = ("as_of", "observed_at", "captured_at", "retrieved_at")
PUBLICATION_CLOCK_FIELDS = ("published_at",)


def parse_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def assert_not_future(
    observed_at: Any, event_time: Any, field: str = "observed_at"
) -> None:
    observed = parse_ts(observed_at)
    event = parse_ts(event_time)
    if observed is None or event is None:
        raise ValueError(f"PIT_FAIL:{field}:missing_timestamp")
    if observed > event:
        raise ValueError(f"PIT_FAIL:{field}:future_data")


def _validate_clock_fields(
    source: dict[str, Any],
    fields: tuple[str, ...],
    event: datetime,
    *,
    prefix: str = "",
    require_one: bool = False,
) -> list[str]:
    issues: list[str] = []
    found = False
    for key in fields:
        value = source.get(key)
        if value in (None, ""):
            continue
        found = True
        try:
            assert_not_future(value, event, f"{prefix}{key}")
        except ValueError as exc:
            issues.append(str(exc))
    if require_one and not found:
        joined = "|".join(fields)
        issues.append(
            f"PIT_FAIL:{prefix or 'snapshot'}:missing_availability_clock:{joined}"
        )
    return issues


def validate_snapshot(snapshot: dict[str, Any], event_time: Any) -> list[str]:
    """Check that evaluated evidence was available no later than the event time."""
    if not isinstance(snapshot, dict):
        return ["PIT_FAIL:snapshot:invalid_type"]

    event = parse_ts(event_time)
    if event is None:
        return ["PIT_FAIL:event_time:missing_timestamp"]

    issues = _validate_clock_fields(
        snapshot,
        AVAILABILITY_CLOCK_FIELDS,
        event,
        require_one=True,
    )
    issues.extend(_validate_clock_fields(snapshot, PUBLICATION_CLOCK_FIELDS, event))

    for i, item in enumerate(snapshot.get("news") or []):
        if not isinstance(item, dict):
            issues.append(f"PIT_FAIL:news[{i}]:invalid_type")
            continue
        # A publication timestamp can be checked when present, but a separate
        # retrieval/observation clock is required to prove the system knew it.
        published = item.get("published_at")
        retrieved = (
            item.get("retrieved_at") or item.get("observed_at") or item.get("as_of")
        )
        if published not in (None, ""):
            try:
                assert_not_future(published, event, f"news[{i}].published_at")
            except ValueError as exc:
                issues.append(str(exc))
        if retrieved in (None, ""):
            issues.append(f"PIT_FAIL:news[{i}]:missing_availability_clock")
        else:
            try:
                assert_not_future(retrieved, event, f"news[{i}].retrieved_at")
            except ValueError as exc:
                issues.append(str(exc))

    for bucket in (
        "structural_nodes",
        "options_nodes",
        "gamma_nodes",
        "liquidity_nodes",
    ):
        for i, node in enumerate(snapshot.get(bucket) or []):
            if not isinstance(node, dict):
                issues.append(f"PIT_FAIL:{bucket}[{i}]:invalid_type")
                continue
            observed = node.get("observed_at") or node.get("as_of")
            if observed in (None, ""):
                issues.append(f"PIT_FAIL:{bucket}[{i}]:missing_observation_time")
            else:
                try:
                    assert_not_future(observed, event, f"{bucket}[{i}]")
                except ValueError as exc:
                    issues.append(str(exc))

    return issues


def validate_dataset(
    rows: Iterable[dict[str, Any]],
    event_key: str = "event_time",
) -> dict[str, Any]:
    total = 0
    failed = 0
    failures: list[str] = []
    for row in rows:
        total += 1
        issues = validate_snapshot(row, row.get(event_key))
        if issues:
            failed += 1
            failures.extend(issues[:10])
    failure_rate = failed / total if total else None
    return {
        "rows": total,
        "failed_rows": failed,
        "failure_rate": failure_rate,
        "status": (
            "PASS"
            if failed == 0 and total > 0
            else "FAIL"
            if failed > 0
            else "DATA_INSUFFICIENT"
        ),
        "sample_failures": failures[:20],
    }


__all__ = [
    "AVAILABILITY_CLOCK_FIELDS",
    "PUBLICATION_CLOCK_FIELDS",
    "assert_not_future",
    "parse_ts",
    "validate_dataset",
    "validate_snapshot",
]
