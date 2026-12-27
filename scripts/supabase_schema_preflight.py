"""Read-only Supabase persistence table preflight for the live Actions runner.

This check does not fetch customer rows or invoke RPC functions. It checks table
visibility with SELECT ... LIMIT 0 and leaves the final workflow gate until
after live delivery and durable runner-state preservation.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Iterable

from src.supabase_project_identity import (
    extract_supabase_project_ref,
    validate_supabase_project_identity,
)

CORE_REQUIRED_TABLES = (
    "market_bars", "market_ohlcv", "market_state_snapshots",
    "options_flow_snapshots", "oi_exposure_snapshots", "oi_flow_events",
    "oi_migration_events", "option_expirations", "option_strike_observations",
    "market_news", "news_announcements", "trade_plan_journal",
    "trade_plan_events", "signal_plan_ledger", "analyst_thesis_memory",
    "analyst_thesis_events", "customers", "user_entitlements",
    "bot_delivery_state", "delivery_events",
    "trade_plan_delivery_receipts",
)

# delivery_outbox revokes direct table privileges (including service_role) and
# is accessed only through its SECURITY DEFINER claim/complete/fail RPC contract.
# Do not probe it with SELECT; this would report a false persistence failure.
RPC_ONLY_OBJECTS = (
    "delivery_outbox",
    "claim_delivery_outbox",
    "complete_delivery_outbox",
    "fail_delivery_outbox",
)

# app_config stores only the QuikStrike URL convenience setting. Runtime now has
# a validated, encrypted Actions-cache fallback, so its absence must not block
# core market persistence or mark the core persistence gate as degraded.
OPTIONAL_TABLES = (
    "market_events", "market_event_outcomes", "structural_nodes",
    "structural_transitions", "gold_market_economics_observations",
    "trade_plan_paper_execution_runs", "quant_forecast_scores",
    "quant_trade_reviews", "market_news_revisions", "market_news_reactions",
    "desk_bias_journal", "trade_execution_events", "trade_execution_orders",
    "trade_execution_positions", "app_config",
)

REQUIRED_TABLES = CORE_REQUIRED_TABLES + OPTIONAL_TABLES


def _error_code(exc: Exception) -> str:
    return str(getattr(exc, "code", "") or "UNKNOWN")


def _is_missing_table(exc: Exception) -> bool:
    code = _error_code(exc)
    message = str(exc).lower()
    return (
        code == "PGRST205"
        or "pgrst205" in message
        or "could not find the table" in message
        or "table was not found" in message
    )


def inspect_table_contract(
    client: Any,
    required_tables: Iterable[str] = REQUIRED_TABLES,
) -> dict[str, Any]:
    """Check PostgREST table visibility without reading table rows."""
    required = tuple(dict.fromkeys(str(name) for name in required_tables))
    core = tuple(name for name in CORE_REQUIRED_TABLES if name in required)
    optional = tuple(name for name in required if name not in core)
    checked: list[str] = []
    missing: list[str] = []
    unavailable: list[dict[str, str]] = []

    for table_name in required:
        try:
            client.table(table_name).select("*").limit(0).execute()
            checked.append(table_name)
        except Exception as exc:
            if _is_missing_table(exc):
                missing.append(table_name)
            else:
                unavailable.append({
                    "table": table_name,
                    "error_class": type(exc).__name__,
                    "error_code": _error_code(exc),
                })

    missing_core = [name for name in missing if name in core]
    unavailable_core = [row for row in unavailable if row["table"] in core]
    missing_optional = [name for name in missing if name in optional]
    unavailable_optional = [row for row in unavailable if row["table"] in optional]
    critical_status = (
        "HEALTHY" if not missing_core and not unavailable_core else "DEGRADED"
    )
    status = (
        "DEGRADED" if critical_status != "HEALTHY"
        else "PARTIAL" if missing_optional or unavailable_optional
        else "HEALTHY"
    )
    return {
        "version": "supabase-table-preflight-v2",
        "status": status,
        "critical_status": critical_status,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "required_count": len(required),
        "core_required_count": len(core),
        "optional_count": len(optional),
        "rpc_only_objects": list(RPC_ONLY_OBJECTS),
        "rpc_only_count": len(RPC_ONLY_OBJECTS),
        "checked_count": len(checked),
        "checked_tables": checked,
        "missing_tables": missing,
        "unavailable_tables": unavailable,
        "missing_core_tables": missing_core,
        "unavailable_core_tables": unavailable_core,
        "missing_optional_tables": missing_optional,
        "unavailable_optional_tables": unavailable_optional,
    }


def _write_github_outputs(result: dict[str, Any]) -> None:
    env_file = os.environ.get("GITHUB_ENV")
    if env_file:
        values = {
            "OI_SUPABASE_PREFLIGHT_STATUS": result["status"],
            "OI_SUPABASE_PREFLIGHT_CRITICAL_STATUS": result["critical_status"],
            "OI_SUPABASE_PREFLIGHT_MISSING": ",".join(result.get("missing_tables") or []),
            "OI_SUPABASE_PREFLIGHT_UNAVAILABLE": ",".join(
                row["table"] for row in result.get("unavailable_tables") or []
            ),
            "OI_SUPABASE_PROJECT_IDENTITY_STATUS": (
                result.get("project_identity") or {}
            ).get("status", "UNKNOWN"),
        }
        with open(env_file, "a", encoding="utf-8") as handle:
            for key, value in values.items():
                handle.write(f"{key}={value}\n")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        lines = [
            "## Supabase persistence table preflight",
            "",
            f"Overall status: {result['status']}",
            f"Core persistence: {result['critical_status']}",
            f"Project identity: {(result.get('project_identity') or {}).get('status', 'UNKNOWN')}",
            f"Expected project ref: {(result.get('project_identity') or {}).get('expected_ref') or 'not configured'}",
            f"Observed project ref: {(result.get('project_identity') or {}).get('actual_ref') or 'unverifiable'}",
            f"Tables visible: {result['checked_count']} / {result['required_count']}",
            f"Core tables: {result['core_required_count']}",
            f"Optional research tables: {result['optional_count']}",
            f"RPC-only delivery objects (not directly queried): {', '.join(result.get('rpc_only_objects') or [])}",
        ]
        sections = (
            ("Missing core tables", result.get("missing_core_tables") or []),
            ("Core tables not verified", result.get("unavailable_core_tables") or []),
            ("Missing optional tables", result.get("missing_optional_tables") or []),
            ("Optional tables not verified", result.get("unavailable_optional_tables") or []),
        )
        for heading, values in sections:
            if not values:
                continue
            lines.extend(["", heading + ":"])
            if isinstance(values[0], dict):
                lines.extend(
                    f"- {row['table']} — {row['error_class']} ({row['error_code']})"
                    for row in values
                )
            else:
                lines.extend(f"- {name}" for name in values)
        lines.extend([
            "",
            "Read-only check: SELECT * LIMIT 0. No customer rows or state-changing RPCs are accessed.",
            "RPC-only objects are listed for visibility but are not called by this preflight.",
            "The final persistence gate runs after delivery attempts and runtime-state preservation.",
            "",
        ])
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines))


def main() -> int:
    expected_ref = os.environ.get("OI_EXPECTED_SUPABASE_PROJECT_REF")
    project_identity: dict[str, str | None] = {
        "status": "UNKNOWN",
        "expected_ref": str(expected_ref).strip().lower() if expected_ref else None,
        "actual_ref": None,
    }
    try:
        url = os.environ["SUPABASE_URL"]
        key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        project_identity = validate_supabase_project_identity(url, expected_ref)
        from supabase import create_client

        result = inspect_table_contract(create_client(url, key))
        result["project_identity"] = project_identity
    except Exception as exc:
        if hasattr(exc, "status"):
            project_identity = {
                "status": str(getattr(exc, "status", "UNKNOWN")),
                "expected_ref": getattr(exc, "expected_ref", project_identity["expected_ref"]),
                "actual_ref": getattr(exc, "actual_ref", None),
            }
        else:
            try:
                project_identity["actual_ref"] = extract_supabase_project_ref(
                    os.environ.get("SUPABASE_URL", "")
                )
            except Exception:
                pass
        error = {
            "table": "supabase_connection",
            "error_class": type(exc).__name__,
            "error_code": _error_code(exc),
        }
        result = {
            "version": "supabase-table-preflight-v2",
            "status": "DEGRADED",
            "critical_status": "DEGRADED",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "required_count": len(REQUIRED_TABLES),
            "core_required_count": len(CORE_REQUIRED_TABLES),
            "optional_count": len(OPTIONAL_TABLES),
            "rpc_only_objects": list(RPC_ONLY_OBJECTS),
            "rpc_only_count": len(RPC_ONLY_OBJECTS),
            "project_identity": project_identity,
            "checked_count": 0,
            "checked_tables": [],
            "missing_tables": [],
            "unavailable_tables": [error],
            "missing_core_tables": [],
            "unavailable_core_tables": [error],
            "missing_optional_tables": [],
            "unavailable_optional_tables": [],
        }

    missing = ",".join(result.get("missing_tables") or []) or "none"
    unavailable = ",".join(
        row["table"] for row in result.get("unavailable_tables") or []
    ) or "none"
    print(
        "SUPABASE_TABLE_PREFLIGHT "
        f"status={result['status']} critical={result['critical_status']} "
        f"checked={result['checked_count']}/{result['required_count']} "
        f"project_identity={(result.get('project_identity') or {}).get('status', 'UNKNOWN')} "
        f"missing={missing} unavailable={unavailable}",
        flush=True,
    )
    _write_github_outputs(result)
    # Non-blocking by design; the final gate runs only after delivery and save.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
