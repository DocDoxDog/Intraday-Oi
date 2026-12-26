"""Read-only QuikStrike source diagnostic.

This script discovers a public/demo QuikStrike session, scrapes one Vol2Vol
snapshot and writes a sanitized metadata report. It deliberately does not
import or run src.main, access Supabase, send messages, or create trade orders.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

DATE_LABEL_PATTERN = re.compile(
    r"^\s*(Last Updated|Updated At|As Of Date|As Of|Current Trade Date|Trade Date|Data Date|Market Date|Settlement Date)\s*:?\s*(.*?)\s*$",
    re.IGNORECASE,
)

HEARTBEAT_FIELDS = (
    "version",
    "captured_at",
    "timestamp_status",
    "source_timestamp",
    "source_trade_date",
    "source_trade_date_field",
    "source_trade_date_source",
    "data_cadence",
    "data_basis",
    "selected_timestamp_field",
    "selected_timestamp_source",
    "timestamp_evidence",
    "content_fingerprint",
    "content_scope_status",
    "data_object_id",
    "chart_image_path",
    "transport_response_count",
    "transport_content_type_counts",
    "transport_diagnostics",
)


def _safe_date_lines(page_text: Any) -> list[dict[str, str]]:
    output: list[dict[str, str]] = []
    for line in str(page_text or "").splitlines():
        match = DATE_LABEL_PATTERN.match(line.strip())
        if not match:
            continue
        label, value = match.group(1).strip(), match.group(2).strip()
        if value:
            output.append({"label": label, "value": value})
    return output[:30]


def build_diagnostic_payload(raw: dict[str, Any], *, captured_at: str | None = None) -> dict[str, Any]:
    """Return a deliberately small, sanitized report; never include session URLs."""
    heartbeat = raw.get("quikstrike_heartbeat")
    heartbeat = heartbeat if isinstance(heartbeat, dict) else {}
    safe_heartbeat = {
        key: heartbeat.get(key)
        for key in HEARTBEAT_FIELDS
        if key in heartbeat
    }

    if heartbeat.get("source_trade_date"):
        status = "SOURCE_TRADE_DATE_CAPTURED"
    elif heartbeat.get("timestamp_status") == "VERIFIED":
        status = "SOURCE_TIMESTAMP_FALLBACK"
    else:
        status = "NEEDS_SOURCE_DATE"

    selection = raw.get("expiration_selection")
    selection = selection if isinstance(selection, dict) else {}
    chart_data = raw.get("chart_data")
    chart_data = chart_data if isinstance(chart_data, dict) else {}
    legacy_charts = chart_data.get("charts") or []
    legacy_series = [
        series
        for chart in legacy_charts if isinstance(chart, dict)
        for series in (chart.get("series") or []) if isinstance(series, dict)
    ]
    chart_schema = {
        "top_level_keys": sorted(str(key) for key in chart_data.keys()),
        "strike_row_count": len(chart_data.get("strike_rows") or []),
        "legacy_chart_count": len(legacy_charts),
        "legacy_chart_titles": [
            str(chart.get("title") or "")[:160]
            for chart in legacy_charts if isinstance(chart, dict)
        ][:12],
        "legacy_series_names": [
            str(series.get("name") or "")
            for series in legacy_series
        ][:30],
        "legacy_point_count": sum(
            len(series.get("data") or [])
            for series in legacy_series
        ),
    }

    return {
        "schema_version": "quikstrike-source-diagnostic-v1",
        "status": status,
        "captured_at": captured_at or heartbeat.get("captured_at"),
        "source": raw.get("source"),
        "page_heading": str(raw.get("page_heading") or "")[:300],
        "expiration": {
            "selected": selection.get("selected"),
            "dte_hint": selection.get("dte_hint"),
            "policy": selection.get("policy"),
        },
        "chart_row_count": len(chart_data.get("strike_rows") or []),
        "chart_schema": chart_schema,
        "product_selector_inspection": (
            raw.get("product_selector_inspection")
            if isinstance(raw.get("product_selector_inspection"), dict)
            else {}
        ),
        "product_diagnostic": (
            raw.get("product_diagnostic")
            if isinstance(raw.get("product_diagnostic"), dict)
            else {"status": "NOT_RUN", "products": {}}
        ),
        "secondary_views": sorted(
            str(key) for key in (raw.get("secondary_views") or {}).keys()
        ) if isinstance(raw.get("secondary_views"), dict) else [],
        "date_label_lines": _safe_date_lines(raw.get("page_text")),
        "heartbeat": safe_heartbeat,
        "safety_scope": {
            "database_access": False,
            "customer_messaging": False,
            "order_routing": False,
            "live_pipeline": False,
            "session_url_included": False,
        },
    }


def _write_report(report: dict[str, Any], output_path: str) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def main() -> int:
    # Import browser modules only when this read-only command is executed.
    # A unit-test import of build_diagnostic_payload must not alter app env.
    os.environ.setdefault(
        "QUIKSTRIKE_SESSION_STATE",
        "/tmp/quikstrike-source-diagnostic-storage-state.json",
    )
    from src.scraper import diagnose_quikstrike_products, scrape
    from src.url_manager import UrlManager

    output_path = os.environ.get(
        "QUIKSTRIKE_SOURCE_DIAGNOSTIC_OUTPUT",
        "/tmp/quikstrike-source-diagnostic.json",
    )
    session_path = Path(os.environ["QUIKSTRIKE_SESSION_STATE"])
    stage = "SESSION_DISCOVERY"
    report: dict[str, Any]

    try:
        # UrlManager.__init__ is intentionally bypassed: discover() is the
        # public bootstrap path and does not require its Supabase URL cache.
        manager = object.__new__(UrlManager)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            session_url = manager.discover(wait_ms=8_000)
        if not session_url:
            raise RuntimeError("SESSION_DISCOVERY_FAILED")

        stage = "QUIKSTRIKE_SCRAPE"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            raw = scrape(session_url)
        stage = "QUIKSTRIKE_PRODUCT_DIAGNOSTIC"
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                raw["product_diagnostic"] = diagnose_quikstrike_products(
                    session_url,
                    targets=("SI", "CL"),
                )
        except Exception as probe_error:
            detail = re.sub(r"https?://\S+", "[url]", str(probe_error))
            detail = re.sub(r"(?i)(qsid|insid)=\S+", r"\1=[redacted]", detail)
            raw["product_diagnostic"] = {
                "status": "FAILED",
                "error_type": type(probe_error).__name__,
                "error": detail[:300],
                "products": {},
                "safety": {
                    "database_access": False,
                    "customer_messaging": False,
                    "order_routing": False,
                    "live_pipeline": False,
                    "session_persistence": False,
                },
            }
        report = build_diagnostic_payload(raw)
    except Exception as exc:
        report = {
            "schema_version": "quikstrike-source-diagnostic-v1",
            "status": "FAILED",
            "failed_stage": stage,
            "failure_type": type(exc).__name__,
            "safety_scope": {
                "database_access": False,
                "customer_messaging": False,
                "order_routing": False,
                "live_pipeline": False,
                "session_url_included": False,
            },
        }
    finally:
        try:
            session_path.unlink(missing_ok=True)
        except OSError:
            pass

    _write_report(report, output_path)
    print(f"QuikStrike source diagnostic: {report['status']}")
    print(f"Sanitized report written to: {output_path}")
    return 1 if report["status"] == "FAILED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
