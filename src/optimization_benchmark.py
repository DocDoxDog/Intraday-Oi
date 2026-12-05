"""Research-only benchmark runner for optimizer comparison.

The runner intentionally refuses to invent market/trade data. It consumes a
JSONL file exported from the trade-plan journal and evaluates candidates only
through an injected strategy evaluator.
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
from typing import Any

from src.optimization_lab import score_returns, robust_objective

def load_jsonl(path: str) -> list[dict[str, Any]]:
    rows=[]
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows

def extract_r(rows: list[dict[str, Any]]) -> list[float]:
    out=[]
    for row in rows:
        for key in ("r_multiple","realized_r","outcome_r","r"):
            value=row.get(key)
            if isinstance(value,(int,float)) and value == value:
                out.append(float(value)); break
    return out

def benchmark_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    metrics=score_returns(extract_r(rows))
    return {
        "dataset":{"rows":len(rows),"usable_r_trades":int(metrics["trades"])},
        "baseline":metrics,
        "baseline_objective":robust_objective(metrics),
        "status":"READY_FOR_OPTIMIZER" if metrics["trades"] >= 30 else "INSUFFICIENT_OOS_SAMPLE",
    }

def main() -> int:
    parser=argparse.ArgumentParser()
    parser.add_argument("jsonl")
    args=parser.parse_args()
    print(json.dumps(benchmark_report(load_jsonl(args.jsonl)),ensure_ascii=False,indent=2))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
