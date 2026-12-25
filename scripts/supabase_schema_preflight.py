"""Read-only production schema contract check for the live GitHub Actions runner.

This preflight is deliberately non-blocking: Telegram/Discord market delivery must
still run when Supabase is degraded. A final workflow step reports the degraded
persistence state after delivery, archival and recipient-cache preservation.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Iterable


CORE_REQUIRED_TABLES = (
    # Market, options and historical persistence used by the live runtime.
    "market_bars",
    "market_ohlcv",
    "market_state_snapshots",
    "options_flow_snapshots",
    "oi_exposure_snapshots",
    "oi_flow_events",
    "oi_migration_events",
    "option_expirations",
    "option_strike_observations",
    # News and event lifecycle.
    "market_news",
    "news_announcements",
    # Plans and analytical memory.
    "trade_plan_journal",
    "trade_plan_events",
    "signal_plan_ledger",
    "analyst_thesis_memory",
    "analyst_thesis_events",
    # Customer access and delivery idempotency / audit.
    "customers",
    "user_entitlements",
    "bot_delivery_state",
    "delivery_events",
    "delivery_outbox",
    "trade_plan_delivery_receipts",
    "app_config",
)

OPTIONAL_TABLES = (
    # Extended market-structure graph / event outcomes.
    "market_events",
    "market_event_outcomes",
    "structural_nodes",
    "structural_transitions",
    # Long-horizon physical economics and research feedback.
    "gold_market_economics_observations",
    "trade_plan_paper_execution_runs",
    "quant_forecast_scores",
    "quant_trade_reviews",
    "market_news_revisions",
    "market_news_reactions",
)

REQUIRED_TABLES = CORE_REQUIRED_TABLES + OPTIONAL_TABLES

REQUIRED_RPC_FUNCTIONS = (
    "claim_delivery_outbox",
    "complete_delivery_outbox",
    "fail_delivery_outbox",
)


def inspect_table_contract(
    client: Any,
    required_tables: Iterable[str] = REQUIRED_TABLES,
) -> dict[str, Any]:
    """Check table visibility through PostgREST without reading customer rows."""
    required = tuple(required_tables)
    core = tuple(name for name in CORE_REQUIRED_TABLES if name in required)
    optional = tuple(name for name in required if name not in core)
    checked: list[str] = []
    missing: list[str] = []
    unavailable: list[dict[str, str]] = []

    for table_name in required:
        try:
            # LIMIT 0 validates table/schema-cache visibility but returns no
            # customer records and does not assume a particular table column.
            client.table(table_name).select("*").limit(0).execute()
            checked.append(table_name)
        except Exception as exc:
            code = str(getattr(exc, "code", "") or "")
            message = str(exc)
            if code == "PGRST205" or "PGRST205" in message:
                missing.append(table_name)
            else:
                unavailable.append({
                    "table": table_name,
                    "error_class": type(exc).__name__,
                    "error_code": code or "UNKNOWN",
                })

    missing_core = [name for name in missing if name in core]
    unavailable_core = [
        row for row in unavailable if row["table"] in core
    ]
    missing_optional = [name for name in missing if name in optional]
    unavailable_optional = [
        row for row in unavailable if row["table"] in optional
    ]
    critical_status = (
        "HEALTHY" if not missing_core and not unavailable_core else "DEGRADED"
    )
    status = (
        "DEGRADED" if critical_status != "HEALTHY"
        else "PARTIAL" if missing_optional or unavailable_optional
        else "HEALTHY"
    )
    return {
        "version": "supabase-schema-preflight-v1",
        "status": status,
        "critical_status": critical_status,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "required_count": len(required),
        "core_required_count": len(core),
        "optional_count": len(optional),
        "checked_count": len(checked),
        "missing_tables": missing,
        "unavailable_tables": unavailable,
        "missing_core_tables": missing_core,
        "unavailable_core_tables": unavailable_core,
        "missing_optional_tables": missing_optional,
        "unavailable_optional_tables": unavailable_optional,
    }


def _check_delivery_outbox_rpcs(client: Any) -> dict[str, Any]:
    """Verify outbox RPC signatures using non-mutating sentinel calls.

    claim_delivery_outbox validates the empty identity and raises before INSERT.
    complete/fail use an impossible empty identity and can only return false;
    they do not modify any row. A missing PostgREST function is recorded as
    unavailable rather than assumed healthy.
    """
    checked: list[str] = []
    unavailable: list[dict[str, str]] = []

    claim_args = {
        "p_channel": "",
        "p_recipient_id": "",
        "p_event_id": "",
        "p_phase": "",
        "p_payload_hash": "",
        "p_payload_metadata": {},
        "p_lease_owner": "preflight-no-op",
        "p_lease_seconds": 15,
    }
    try:
        client.rpc("claim_delivery_outbox", claim_args).execute()
        unavailable.append({
            "function": "claim_delivery_outbox",
            "error_class": "UnexpectedNoOpResult",
            "error_code": "INVALID_IDENTITY_GUARD_NOT_TRIGGERED",
        })
    except Exception as exc:
        if "DELIVERY_OUTBOX_INVALID_IDENTITY" in str(exc):
            checked.append("claim_delivery_outbox")
        else:
            unavailable.append({
                "function": "claim_delivery_outbox",
                "error_class": type(exc).__name__,
                "error_code": str(getattr(exc, "code", "") or "RPC_UNAVAILABLE"),
            })

    no_match = {
        "p_channel": "",
        "p_recipient_id": "",
        "p_event_id": "",
        "p_phase": "",
        "p_lease_owner": "preflight-no-op",
    }
    for function_name, args in (
        ("complete_delivery_outbox", {**no_match, "p_message_count": 0}),
        ("fail_delivery_outbox", {**no_match, "p_message_count": 0, "p_error": "preflight-no-op"}),
    ):
        try:
            client.rpc(function_name, args).execute()
            checked.append(function_name)
        except Exception as exc:
            unavailable.append({
                "function": function_name,
                "error_class": type(exc).__name__,
                "error_code": str(getattr(exc, "code", "") or "RPC_UNAVAILABLE"),
            })

    return {
        "checked_functions": checked,
        "unavailable_functions": unavailable,
    }


def _write_github_outputs(result: dict[str, Any]) -> None:
    env_file = os.environ.get("GITHUB_ENV")
    if env_file:
        missing = ",".join(result.get("missing_tables") or [])
        unavailable = ",".join(
            row["table"] for row in (result.get("unavailable_tables") or [])
        )
        with open(env_file, "a", encoding="utf-8") as handle:
            handle.write(f"OI_SUPABASE_PREFLIGHT_STATUS={result['status']}\n")
            handle.write(f"OI_SUPABASE_PREFLIGHT_CRITICAL_STATUS={result.get('critical_status', 'DEGRADED')}\n")
            handle.write(f"OI_SUPABASE_PREFLIGHT_MISSING={missing}\n")
            handle.write(f"OI_SUPABASE_PREFLIGHT_UNAVAILABLE={unavailable}\n")
            rpc_unavailable = ",".join(
                row["function"] for row in (result.get("unavailable_rpc_functions") or [])
            )
            handle.write(f"OI_SUPABASE_PREFLIGHT_RPC_UNAVAILABLE={rpc_unavailable}\n")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        lines = [
            "## Supabase persistence contract",
            "",
            f"**Status:** {result['status']}",
            f"**Tables verified:** {result['checked_count']} / {result['required_count']}",
            f"**Core persistence:** {result.get('critical_status', 'DEGRADED')}",
            f"**Optional persistence:** {result['optional_count']} tables checked",
        ]
        missing = result.get("missing_tables") or []
        unavailable = result.get("unavailable_tables") or []
        missing_core = result.get("missing_core_tables") or []
        unavailable_core = result.get("unavailable_core_tables") or []
        missing_optional = result.get("missing_optional_tables") or []
        unavailable_optional = result.get("unavailable_optional_tables") or []
        checked_rpcs = result.get("checked_rpc_functions") or []
        unavailable_rpcs = result.get("unavailable_rpc_functions") or []
        if missing:
            lines.extend(["", "**Missing from PostgREST schema cache:**"])
            lines.extend(f"- `{name}`" for name in missing)
        if missing_core:
            lines.extend(["", "**Missing core tables:**"])
            lines.extend(f"- `{name}`" for name in missing_core)
        if unavailable_core:
            lines.extend(["", "**Core tables not verified:**"])
            lines.extend(
                f"- `{row['table']}` — {row['error_class']} ({row['error_code']})"
                for row in unavailable_core
            )
        if missing_optional:
            lines.extend(["", "**Missing optional research tables:**"])
            lines.extend(f"- `{name}`" for name in missing_optional)
        if unavailable_optional:
            lines.extend(["", "**Optional tables not verified:**"])
            lines.extend(
                f"- `{row['table']}` — {row['error_class']} ({row['error_code']})"
                for row in unavailable_optional
            )
        lines.extend(["", f"**Delivery RPCs verified:** {len(checked_rpcs)} / {len(REQUIRED_RPC_FUNCTIONS)}"])
        if unavailable_rpcs:
            lines.extend(["", "**Delivery RPCs unavailable:**"])
            lines.extend(
                f"- `{row['function']}` — {row['error_class']} ({row['error_code']})"
                for row in unavailable_rpcs
            )
        lines.extend([
            "",
            "The preflight does not stop market analysis or emergency delivery. "
            "The final persistence gate runs after delivery and state preservation.",
            "",
        ])
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines))


def main() -> int:
    try:
        url = os.environ["SUPABASE_URL"]
        key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        from supabase import create_client

        client = create_client(url, key)
        result = inspect_table_contract(client)
        rpc_health = _check_delivery_outbox_rpcs(client)
        result["checked_rpc_functions"] = rpc_health["checked_functions"]
        result["unavailable_rpc_functions"] = rpc_health["unavailable_functions"]
        if rpc_health["unavailable_functions"]:
            result["critical_status"] = "DEGRADED"
            result["status"] = "DEGRADED"
    except Exception as exc:
        result = {
            "version": "supabase-schema-preflight-v1",
            "status": "DEGRADED",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "required_count": len(REQUIRED_TABLES),
            "core_required_count": len(CORE_REQUIRED_TABLES),
            "optional_count": len(OPTIONAL_TABLES),
            "checked_count": 0,
            "missing_tables": [],
            "unavailable_tables": [{
                "table": "supabase_connection",
                "error_class": type(exc).__name__,
                "error_code": "CONNECTION_OR_CONFIGURATION",
            }],
            "critical_status": "DEGRADED",
            "missing_core_tables": [],
            "unavailable_core_tables": [{
                "table": "supabase_connection",
                "error_class": type(exc).__name__,
                "error_code": "CONNECTION_OR_CONFIGURATION",
            }],
            "missing_optional_tables": [],
            "unavailable_optional_tables": [],
            "checked_rpc_functions": [],
            "unavailable_rpc_functions": [{
                "function": name,
                "error_class": type(exc).__name__,
                "error_code": "CONNECTION_OR_CONFIGURATION",
            } for name in REQUIRED_RPC_FUNCTIONS],
        }

    print(
        "SUPABASE_SCHEMA_PREFLIGHT "
        f"status={result['status']} critical={result.get('critical_status', 'DEGRADED')} "
        f"checked={result['checked_count']}/{result['required_count']} "
        f"missing={','.join(result.get('missing_tables') or []) or 'none'} "
        f"unavailable={','.join(row['table'] for row in result.get('unavailable_tables') or []) or 'none'} "
        f"rpc_unavailable={','.join(row['function'] for row in result.get('unavailable_rpc_functions') or []) or 'none'}",
        flush=True,
    )
    _write_github_outputs(result)
    # Deliberately non-blocking. The workflow's post-delivery gate owns the
    # final conclusion so this check cannot prevent the bot from sending.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
