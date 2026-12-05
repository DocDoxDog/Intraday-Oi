"""Research-only benchmark gate for optimizer readiness.

This module does not run parameter optimization. It reads a JSONL export,
computes baseline R-multiple metrics, and reports whether the dataset clears
the minimum sample-count gate. READY_FOR_OPTIMIZER means only "enough usable
R observations for the next research stage"; it does not certify walk-forward,
purged-CV, OOS, PBO, or Deflated-Sharpe validity.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from src.optimization_lab import score_returns, robust_objective


def load_jsonl(path: str) -> list[dict[str, Any]]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def extract_r(rows: list[dict[str, Any]]) -> list[float]:
    """Extract an explicit R-multiple without inventing one.

    Supports top-level exports and the journal's outcome_snapshot JSONB.
    """
    out: list[float] = []
    keys = ("r_multiple", "realized_r", "outcome_r", "r")

    for row in rows:
        candidates: list[Any] = [row]
        nested = row.get("outcome_snapshot")
        if isinstance(nested, dict):
            candidates.append(nested)
            metrics = nested.get("metrics")
            if isinstance(metrics, dict):
                candidates.append(metrics)

        found = False
        for source in candidates:
            for key in keys:
                value = source.get(key)
                if isinstance(value, (int, float)) and value == value:
                    out.append(float(value))
                    found = True
                    break
            if found:
                break
    return out


def benchmark_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = score_returns(extract_r(rows))
    sample_size_ok = metrics["trades"] >= 30
    return {
        "dataset": {
            "rows": len(rows),
            "usable_r_trades": int(metrics["trades"]),
        },
        "baseline": metrics,
        "baseline_objective": robust_objective(metrics),
        "gate": {
            "type": "SAMPLE_SIZE_ONLY",
            "minimum_trades": 30,
            "sample_size_ok": sample_size_ok,
        },
        "status": "READY_FOR_OPTIMIZER" if sample_size_ok else "INSUFFICIENT_OOS_SAMPLE",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("jsonl")
    args = parser.parse_args()
    print(json.dumps(benchmark_report(load_jsonl(args.jsonl)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
