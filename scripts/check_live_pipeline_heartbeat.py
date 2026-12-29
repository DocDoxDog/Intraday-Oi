"""Independent watchdog for the live scrape and persistence pipeline."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PipelineHeartbeat:
    state: str
    dispatch_required: bool
    age_minutes: float | None
    run_id: int | None
    reason: str


def _dt(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def assess_live_pipeline_runs(
    runs: list[dict[str, Any]] | None,
    *,
    now: datetime | None = None,
    success_grace_minutes: float = 20.0,
    active_grace_minutes: float = 40.0,
) -> PipelineHeartbeat:
    """Require a recent successful scrape *and* persistence gate.

    Skipped scrape jobs are ignored: the original scheduler watchdog may
    legitimately skip the scrape when an external repository_dispatch is
    healthy. A recent active scrape is not duplicated. A failed scrape or a
    failed/missing persistence gate requests recovery.
    """
    if success_grace_minutes <= 0 or active_grace_minutes <= 0:
        raise ValueError("watchdog grace windows must be positive")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    normalized: list[tuple[datetime, dict[str, Any]]] = []
    for row in runs or []:
        if not isinstance(row, dict):
            continue
        stamp = _dt(row.get("created_at"))
        if stamp is None:
            continue
        status = str(row.get("scrape_status") or "").lower()
        conclusion = str(row.get("scrape_conclusion") or "").lower()
        if status == "skipped" or conclusion == "skipped":
            continue
        normalized.append((stamp, row))
    normalized.sort(key=lambda item: item[0], reverse=True)

    if not normalized:
        return PipelineHeartbeat(
            "NO_HISTORY", True, None, None,
            "No actual scrape job with a valid timestamp was found.",
        )

    for stamp, row in normalized:
        status = str(row.get("scrape_status") or "").lower()
        age = max(0.0, (current.astimezone(timezone.utc) - stamp).total_seconds() / 60.0)
        if status in {"queued", "in_progress"} and age <= active_grace_minutes:
            return PipelineHeartbeat(
                "IN_PROGRESS", False, round(age, 2),
                _int_or_none(row.get("run_id")),
                "A live scrape is still within its allowed execution window.",
            )

    stamp, latest = normalized[0]
    age = max(0.0, (current.astimezone(timezone.utc) - stamp).total_seconds() / 60.0)
    run_id = _int_or_none(latest.get("run_id"))
    status = str(latest.get("scrape_status") or "").lower()
    conclusion = str(latest.get("scrape_conclusion") or "").lower()
    persistence = str(latest.get("persistence_conclusion") or "").lower()

    if status == "completed" and conclusion == "success" and persistence == "success" and age <= success_grace_minutes:
        if bool(latest.get("code_outdated")):
            return PipelineHeartbeat(
                "CODE_OUTDATED", True, round(age, 2), run_id,
                "Latest scrape and persistence succeeded, but a critical pipeline file changed after that run.",
            )
        return PipelineHeartbeat(
            "HEALTHY", False, round(age, 2), run_id,
            "Latest scrape, code version and Supabase persistence gate all succeeded.",
        )

    if status == "completed" and conclusion == "success" and persistence != "success":
        reason = "Scrape completed but the Supabase persistence gate is not confirmed successful."
        state = "PERSISTENCE_DEGRADED"
    elif status == "completed" and conclusion not in {"success", ""}:
        reason = f"Latest scrape job concluded with {conclusion or 'unknown'}."
        state = "SCRAPE_FAILED"
    elif age > success_grace_minutes:
        reason = "No recent scrape completed with a successful persistence gate."
        state = "STALE"
    else:
        reason = "Latest scrape state is incomplete or unrecognized."
        state = "UNKNOWN"

    return PipelineHeartbeat(state, True, round(age, 2), run_id, reason)


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.check_live_pipeline_heartbeat <runs-json>", file=sys.stderr)
        return 2
    try:
        payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        rows = payload if isinstance(payload, list) else payload.get("runs", [])
        result = assess_live_pipeline_runs(rows)
    except Exception as exc:
        result = PipelineHeartbeat(
            "WATCHDOG_ERROR", True, None, None,
            f"Unable to evaluate live pipeline history: {type(exc).__name__}",
        )

    data = asdict(result)
    print(json.dumps(data, ensure_ascii=False))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"dispatch_required={str(result.dispatch_required).lower()}\n")
            stream.write(f"pipeline_state={result.state}\n")
            stream.write(f"pipeline_run_id={result.run_id or ''}\n")
            stream.write(f"pipeline_reason={result.reason}\n")
    if result.dispatch_required:
        print(f"::warning title=Live pipeline {result.state.lower()}::{result.reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
