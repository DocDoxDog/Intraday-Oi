"""Health probe for supplemental CME Gold reference sources.

CME is diagnostic/positioning context only. A source failure remains visible
in this workflow but never changes the canonical Twelve Data price gate.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable


from src.cme_market import fetch_cme_gold_snapshot
from src.cme_volume_oi import fetch_cme_gold_volume_oi


def _fetch_source(name: str, fetcher: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    try:
        data = fetcher()
        if not isinstance(data, dict):
            raise TypeError(f"{name} returned {type(data).__name__}, expected dict")
        return data, {"status": "OK", "error": ""}
    except Exception as exc:
        message = " ".join(str(exc).split())[:300]
        return {}, {
            "status": "UNAVAILABLE",
            "error_class": type(exc).__name__,
            "error": message,
        }


def build_health_report(
    snapshot: dict[str, Any],
    volume_oi: dict[str, Any],
    *,
    snapshot_status: dict[str, str],
    volume_oi_status: dict[str, str],
) -> dict[str, Any]:
    dominant = snapshot.get("dominant_contract") or {}
    voi_dominant = volume_oi.get("dominant_contract") or {}
    required = {
        "dominant_symbol": dominant.get("symbol"),
        "dominant_volume": dominant.get("volume"),
        "cvol": snapshot.get("cvol"),
        "curve_regime": snapshot.get("curve_regime"),
        "voi_trade_date": volume_oi.get("trade_date"),
        "voi_total_open_interest": volume_oi.get("total_open_interest"),
        "voi_dominant_month": voi_dominant.get("month"),
        "voi_dominant_oi": voi_dominant.get("open_interest"),
    }
    missing = [
        key for key, value in required.items()
        if value in (None, "", "UNKNOWN")
    ]
    invalid: list[str] = []
    try:
        if float(dominant.get("volume") or 0) <= 0:
            invalid.append("dominant_volume_must_be_positive")
    except (TypeError, ValueError):
        invalid.append("dominant_volume_must_be_numeric")

    source_status = {
        "quotes": snapshot_status,
        "volume_oi": volume_oi_status,
    }
    unavailable_sources = [
        name for name, result in source_status.items()
        if result.get("status") != "OK"
    ]
    health_status = (
        "HEALTHY" if not missing and not invalid and not unavailable_sources
        else "DEGRADED"
    )
    return {
        "status": health_status,
        "source_status": source_status,
        "required_fields": required,
        "missing_fields": missing,
        "invalid_fields": invalid,
        "unavailable_sources": unavailable_sources,
    }


def _write_step_summary(report: dict[str, Any]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [
        "## CME Gold supplemental reference health",
        "",
        f"**Overall status:** {report['status']}",
        "",
        "| Source | Status | Diagnostic |",
        "|---|---|---|",
    ]
    for name, status in report["source_status"].items():
        diagnostic = status.get("error") or "available"
        if status.get("error_class"):
            diagnostic = f"{status['error_class']}: {diagnostic}"
        lines.append(f"| {name} | {status['status']} | {diagnostic} |")
    if report["missing_fields"]:
        lines.extend(["", "**Missing fields:** " + ", ".join(report["missing_fields"])])
    if report["invalid_fields"]:
        lines.extend(["", "**Invalid fields:** " + ", ".join(report["invalid_fields"])])
    lines.extend([
        "",
        "CME is supplemental reference context; Twelve Data remains the canonical XAU/USD spot and OHLC source.",
        "",
    ])
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main() -> int:
    # Attempt both pages independently. A 403 on the quotes page must not hide
    # whether the Volume/OI page is still available, and vice versa.
    snapshot, snapshot_status = _fetch_source(
        "quotes", fetch_cme_gold_snapshot
    )
    volume_oi, volume_oi_status = _fetch_source(
        "volume_oi", fetch_cme_gold_volume_oi
    )
    report = build_health_report(
        snapshot,
        volume_oi,
        snapshot_status=snapshot_status,
        volume_oi_status=volume_oi_status,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, default=str))
    for name in report["unavailable_sources"]:
        diagnostic = report["source_status"][name]
        print(
            f"::warning::CME {name} source unavailable: "
            f"{diagnostic.get('error_class', 'UNKNOWN')}: "
            f"{diagnostic.get('error', 'no details')}",
            file=sys.stderr,
        )
    if report["missing_fields"]:
        print(
            "CME health missing fields: " + ",".join(report["missing_fields"]),
            file=sys.stderr,
        )
    if report["invalid_fields"]:
        print(
            "CME health invalid fields: " + ",".join(report["invalid_fields"]),
            file=sys.stderr,
        )
    _write_step_summary(report)
    return 0 if report["status"] == "HEALTHY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
