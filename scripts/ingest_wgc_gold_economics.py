"""Fetch the public WGC quarterly supply/demand chart and optionally persist it.

Dry-run is the default. Pass --apply only after the matching Supabase migration
has been applied to the target project. Raw WGC workbook files are never stored
in this repository.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

from src.wgc_data_ingestion import WGCIngestionError, fetch_wgc_quarterly_observations
from src.supabase_client import (
    complete_wgc_snapshot,
    load_latest_gold_economics,
    upsert_wgc_gold_economics,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest official WGC quarterly gold economics data")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="upsert validated observations into the private Supabase research table",
    )
    args = parser.parse_args(argv)

    if load_dotenv is not None:
        load_dotenv(ROOT / ".env", override=False)

    try:
        result = fetch_wgc_quarterly_observations()
    except WGCIngestionError as exc:
        print(json.dumps({
            "status": "SOURCE_UNAVAILABLE",
            "error": str(exc),
            "directional_signal": "NONE",
        }, ensure_ascii=False))
        return 1

    summary = {
        "status": result["status"],
        "source": result["source"],
        "dataset": result["dataset"],
        "snapshot_id": result["snapshot_id"],
        "source_url": result["source_url"],
        "source_api_url": result["source_api_url"],
        "published_at": result["published_at"],
        "page_modified_at": result["page_modified_at"],
        "page_data_as_of": result["page_data_as_of"],
        "source_api_response_time": result["source_api_response_time"],
        "retrieved_at": result["retrieved_at"],
        "latest_period": result["latest_period"],
        "observation_count": result["observation_count"],
        "snapshot_observation_count": result["snapshot_observation_count"],
        "metric_count": result["metric_count"],
        "latest_metric_count": result["latest_metric_count"],
        "missing_latest_metrics": result["missing_latest_metrics"],
        "limitations": result["limitations"],
        "mode": "APPLY" if args.apply else "DRY_RUN",
    }

    if args.apply:
        try:
            written = upsert_wgc_gold_economics(result["observations"])
            snapshot_complete = complete_wgc_snapshot(
                result["snapshot_id"], result["snapshot_observation_count"]
            )
            latest = load_latest_gold_economics()
        except Exception as exc:
            print(json.dumps({
                **summary,
                "status": "PERSISTENCE_FAILED",
                "error": type(exc).__name__,
            }, ensure_ascii=False))
            return 2
        if (
            not latest
            or latest.get("period") != result["latest_period"]
            or latest.get("snapshot_id") != result["snapshot_id"]
            or latest.get("latest_period_complete") is not True
            or snapshot_complete is not True
        ):
            print(json.dumps({
                **summary,
                "status": "PERSISTENCE_VERIFY_FAILED",
                "written": written,
            }, ensure_ascii=False))
            return 3
        summary["written"] = written
        summary["verified_latest_period"] = latest["period"]
        summary["verified_snapshot_id"] = latest["snapshot_id"]
        summary["verified_snapshot_complete"] = snapshot_complete
        summary["verified_latest_period_complete"] = latest["latest_period_complete"]
        summary["verified_metric_count"] = len(latest.get("metrics") or {})

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
