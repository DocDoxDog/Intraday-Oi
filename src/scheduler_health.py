"""Pure decision logic for the external GitHub repository_dispatch watchdog."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class SchedulerHealth:
    """Result of comparing the latest external dispatch with the grace window."""

    state: str
    run_live: bool
    age_minutes: float | None


def assess_external_scheduler(
    latest_created_at: str | None,
    *,
    now: datetime | None = None,
    stale_after_minutes: float = 20.0,
) -> SchedulerHealth:
    """Fail over when dispatch history is absent/invalid or exceeds the grace window."""
    if stale_after_minutes <= 0:
        raise ValueError("stale_after_minutes must be positive")

    if latest_created_at is None:
        return SchedulerHealth(state="NO_HISTORY", run_live=True, age_minutes=None)

    try:
        created_at = datetime.fromisoformat(
            latest_created_at.replace("Z", "+00:00")
        )
        if created_at.tzinfo is None:
            raise ValueError("dispatch timestamp must include a timezone")
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None:
            raise ValueError("now must include a timezone")
    except (TypeError, ValueError, OverflowError):
        return SchedulerHealth(
            state="INVALID_TIMESTAMP",
            run_live=True,
            age_minutes=None,
        )

    age_minutes = max(
        0.0,
        (current_time.astimezone(timezone.utc) - created_at.astimezone(timezone.utc))
        .total_seconds()
        / 60.0,
    )
    if age_minutes > stale_after_minutes:
        return SchedulerHealth(
            state="STALE",
            run_live=True,
            age_minutes=age_minutes,
        )
    return SchedulerHealth(
        state="HEALTHY",
        run_live=False,
        age_minutes=age_minutes,
    )
