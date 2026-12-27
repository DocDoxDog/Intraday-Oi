"""Fail-closed final persistence gate for the live Actions workflow.

The schema preflight is deliberately non-blocking so market analysis and
emergency delivery can still be attempted during a persistence incident. This
final gate runs after delivery and durable runner-state preservation, and
requires both a healthy core schema and an explicit Supabase project identity
MATCH before the workflow can report success.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GateDecision:
    passed: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]


def evaluate_gate(
    *,
    overall_status: str,
    core_status: str,
    identity_status: str,
) -> GateDecision:
    """Evaluate the final persistence contract using explicit allow-lists."""
    overall = str(overall_status or "UNKNOWN").strip().upper()
    core = str(core_status or "UNKNOWN").strip().upper()
    identity = str(identity_status or "UNKNOWN").strip().upper()

    errors: list[str] = []
    warnings: list[str] = []

    if identity != "MATCH":
        errors.append(
            "Supabase project identity is not verified as MATCH "
            f"(received {identity or 'UNKNOWN'})."
        )
    if core != "HEALTHY":
        errors.append(
            "Supabase core persistence is not HEALTHY "
            f"(received {core or 'UNKNOWN'})."
        )
    if overall not in {"HEALTHY", "PARTIAL"}:
        errors.append(
            "Supabase preflight overall status is not HEALTHY or PARTIAL "
            f"(received {overall or 'UNKNOWN'})."
        )
    elif overall == "PARTIAL" and core == "HEALTHY":
        warnings.append(
            "Optional research persistence is partial; core persistence is healthy."
        )

    return GateDecision(
        passed=not errors,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def _summary_lines(
    *,
    overall_status: str,
    core_status: str,
    identity_status: str,
    missing: str,
    unavailable: str,
    decision: GateDecision,
) -> list[str]:
    lines = [
        "## Final Supabase persistence gate",
        "",
        f"- Table preflight: **{overall_status}**",
        f"- Core persistence: **{core_status}**",
        f"- Project identity: **{identity_status}**",
    ]
    if missing:
        lines.extend(["", f"- Missing tables: {missing}"])
    if unavailable:
        lines.extend(["", f"- Tables not verified: {unavailable}"])
    lines.extend(
        [
            "",
            f"- Gate result: **{'PASS' if decision.passed else 'FAIL'}**",
            "- This gate runs after market analysis, delivery attempts, archive, "
            "and durable runner-state save.",
            "",
        ]
    )
    if decision.errors:
        lines.extend(
            ["### Blocking reasons", *[f"- {item}" for item in decision.errors], ""]
        )
    if decision.warnings:
        lines.extend(
            ["### Warnings", *[f"- {item}" for item in decision.warnings], ""]
        )
    return lines


def main() -> int:
    overall = os.environ.get("OI_SUPABASE_PREFLIGHT_STATUS", "UNKNOWN").strip().upper()
    core = os.environ.get(
        "OI_SUPABASE_PREFLIGHT_CRITICAL_STATUS", "DEGRADED"
    ).strip().upper()
    identity = os.environ.get(
        "OI_SUPABASE_PROJECT_IDENTITY_STATUS", "UNKNOWN"
    ).strip().upper()
    missing = os.environ.get("OI_SUPABASE_PREFLIGHT_MISSING", "").strip()
    unavailable = os.environ.get("OI_SUPABASE_PREFLIGHT_UNAVAILABLE", "").strip()

    decision = evaluate_gate(
        overall_status=overall,
        core_status=core,
        identity_status=identity,
    )
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            summary.write(
                "\n".join(
                    _summary_lines(
                        overall_status=overall,
                        core_status=core,
                        identity_status=identity,
                        missing=missing,
                        unavailable=unavailable,
                        decision=decision,
                    )
                )
            )

    for error in decision.errors:
        print(f"::error::{error}", flush=True)
    for warning in decision.warnings:
        print(f"::warning::{warning}", flush=True)

    if not decision.passed:
        print("SUPABASE_PERSISTENCE_GATE=FAIL", flush=True)
        return 1

    print(
        f"SUPABASE_PERSISTENCE_GATE=PASS status={overall} "
        f"core={core} project_identity={identity}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
