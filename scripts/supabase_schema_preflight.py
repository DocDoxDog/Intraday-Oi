"""Read-only production schema contract check for the live GitHub Actions runner.

This preflight is deliberately non-blocking: Telegram/Discord market delivery must
still run when Supabase is degraded. A final workflow step reports the degraded
persistence state after delivery, archival and recipient-cache preservation.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Iterable


REQUIRED_TABLES = (
    "market_bars",
    "market_ohlcv",
    "market_state_snapshots",
    "options_flow_snapshots",
    "oi_exposure_snapshots",
    "oi_flow_events",
    "option_expirations",
    "market_news",
    "news_announcements",
    "trade_plan_journal",
    "signal_plan_ledger",
    "analyst_thesis_memory",
)


def inspect_table_contract(
    client: Any,
    required_tables: Iterable[str] = REQUIRED_TABLES,
) -> dict[str, Any]:
    """Check table visibility through PostgREST without reading customer rows."""
    required = tuple(required_tables)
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

    status = "HEALTHY" if not missing and not unavailable else "DEGRADED"
    return {
        "version": "supabase-schema-preflight-v1",
        "status": status,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "required_count": len(required),
        "checked_count": len(checked),
        "missing_tables": missing,
        "unavailable_tables": unavailable,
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
            handle.write(f"OI_SUPABASE_PREFLIGHT_MISSING={missing}\n")
            handle.write(f"OI_SUPABASE_PREFLIGHT_UNAVAILABLE={unavailable}\n")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        lines = [
            "## Supabase persistence contract",
            "",
            f"**Status:** {result['status']}",
            f"**Tables verified:** {result['checked_count']} / {result['required_count']}",
        ]
        missing = result.get("missing_tables") or []
        unavailable = result.get("unavailable_tables") or []
        if missing:
            lines.extend(["", "**Missing from PostgREST schema cache:**"])
            lines.extend(f"- `{name}`" for name in missing)
        if unavailable:
            lines.extend(["", "**Could not verify:**"])
            lines.extend(
                f"- `{row['table']}` — {row['error_class']} ({row['error_code']})"
                for row in unavailable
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
    except Exception as exc:
        result = {
            "version": "supabase-schema-preflight-v1",
            "status": "DEGRADED",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "required_count": len(REQUIRED_TABLES),
            "checked_count": 0,
            "missing_tables": [],
            "unavailable_tables": [{
                "table": "supabase_connection",
                "error_class": type(exc).__name__,
                "error_code": "CONNECTION_OR_CONFIGURATION",
            }],
        }

    print(
        "SUPABASE_SCHEMA_PREFLIGHT "
        f"status={result['status']} "
        f"checked={result['checked_count']}/{result['required_count']} "
        f"missing={','.join(result.get('missing_tables') or []) or 'none'} "
        f"unavailable={','.join(row['table'] for row in result.get('unavailable_tables') or []) or 'none'}",
        flush=True,
    )
    _write_github_outputs(result)
    # Deliberately non-blocking. The workflow's post-delivery gate owns the
    # final conclusion so this check cannot prevent the bot from sending.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
