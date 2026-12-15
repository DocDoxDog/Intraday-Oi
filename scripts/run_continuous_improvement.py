"""Run one deterministic continuous-improvement iteration.

The loop is intentionally non-destructive:
1. run the fast smoke test;
2. run the research suite;
3. read the resulting market/research report;
4. choose the highest-priority next improvement;
5. write one machine-readable ledger entry.

It never changes production thresholds or promotes a model automatically.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.continuous_improvement import build_report
from src.plan_outcome_engine import fetch_paper_outcome_summary
from src.supabase_client import get_client


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research" / "output"
LEDGER = ROOT / "research" / "continuous_improvement_ledger.jsonl"


def _run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    return proc.returncode, proc.stdout[-12000:]


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _append_ledger(payload: dict[str, Any]) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def _paper_outcomes() -> dict[str, Any]:
    """Read research-only paper outcomes; never query the live trade journal."""
    try:
        summary = fetch_paper_outcome_summary(
            get_client(),
            horizon_seconds=4 * 3600,
        )
        summary["source_table"] = "trade_plan_paper_execution_runs"
        return summary
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "source_table": "trade_plan_paper_execution_runs",
            "closed_filled_count": 0,
            "error": f"{type(exc).__name__}:{str(exc)[:300]}",
            "basis": "OHLC_GROSS_PROXY_NOT_REALIZED_PNL",
        }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    smoke_code, smoke_log = _run([sys.executable, "scripts/options_model_smoke.py"])
    options_code, options_log = _run([sys.executable, "scripts/run_options_model_research.py"])

    options_report = _read_json(OUT / "options_model_report.json")
    ci_passed = smoke_code == 0
    paper_outcomes = _paper_outcomes()
    trade_outcome_count = int(paper_outcomes.get("closed_filled_count") or 0)

    report = build_report(
        ci_passed=ci_passed,
        options_report=options_report,
        storage_report=None,
        trade_outcome_count=trade_outcome_count,
    )
    report["paper_outcomes"] = paper_outcomes
    report["timestamp_utc"] = datetime.now(timezone.utc).isoformat()
    report["commands"] = {
        "smoke_exit": smoke_code,
        "research_exit": options_code,
    }
    report["logs_tail"] = {
        "smoke": smoke_log,
        "research": options_log,
    }

    (OUT / "continuous_improvement_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _append_ledger(report)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    # A blocked market-validation run is a valid research state, not a CI failure.
    return 0 if smoke_code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
