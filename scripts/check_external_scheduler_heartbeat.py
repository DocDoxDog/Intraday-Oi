"""Evaluate repository_dispatch freshness and annotate scheduled recovery runs."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from src.scheduler_health import assess_external_scheduler


def _read_latest_dispatch(path: str) -> tuple[str | None, str | None]:
    try:
        payload: Any = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None, None
        runs = payload.get("workflow_runs")
        if not isinstance(runs, list) or not runs:
            return None, None
        latest = runs[0]
        if not isinstance(latest, dict):
            return None, None
        created_at = latest.get("created_at")
        conclusion = latest.get("conclusion")
        if not isinstance(created_at, str):
            return None, None
        return created_at, conclusion if isinstance(conclusion, str) else None
    except (OSError, json.JSONDecodeError):
        return None, None


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.check_external_scheduler_heartbeat <json-path>", file=sys.stderr)
        return 2

    created_at, conclusion = _read_latest_dispatch(sys.argv[1])
    health = assess_external_scheduler(created_at)
    age_text = (
        f"{health.age_minutes:.1f} minutes"
        if health.age_minutes is not None
        else "unknown"
    )

    if health.state == "HEALTHY":
        message = (
            f"External cronjob.org heartbeat healthy: last repository_dispatch "
            f"{age_text} ago (latest conclusion={conclusion or 'unknown'})."
        )
    elif health.state == "STALE":
        message = (
            f"External cronjob.org heartbeat stale: last repository_dispatch "
            f"{age_text} ago; recovery threshold is 20 minutes."
        )
    elif health.state == "NO_HISTORY":
        message = (
            "No external repository_dispatch history was found; "
            "the recovery heartbeat will run."
        )
    else:
        message = (
            "The latest external repository_dispatch timestamp is invalid; "
            "the recovery heartbeat will run."
        )

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            output.write(f"run_live={str(health.run_live).lower()}\n")
            output.write(f"scheduler_state={health.state}\n")
            if health.age_minutes is not None:
                output.write(f"dispatch_age_minutes={health.age_minutes:.1f}\n")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        recovery = "RUN" if health.run_live else "SKIP"
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write(
                "## External scheduler heartbeat\n\n"
                f"- Status: **{health.state}**\n"
                f"- Last dispatch age: {age_text}\n"
                f"- Latest dispatch conclusion: {conclusion or 'unknown'}\n"
                f"- Recovery pipeline: **{recovery}**\n"
                "- Expected dispatch cadence: 15 minutes; recovery threshold: 20 minutes.\n\n"
            )

    if health.state != "HEALTHY":
        print(f"::warning title=External scheduler heartbeat {health.state.lower()}::{message}")
    print(message)
    print("Recovery heartbeat:", "RUN" if health.run_live else "SKIP")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
