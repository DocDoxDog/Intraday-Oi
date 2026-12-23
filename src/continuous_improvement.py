"""Deterministic controller for the GOLD OI BOT continuous-improvement loop.

This module does not mutate production behavior. It evaluates the evidence produced
by CI/research runs and decides which layer should be improved next.

Promotion rule:
DATA -> VALIDATION -> ROBUSTNESS -> SHADOW -> LIVE
A model can never be promoted just because a synthetic smoke test wins.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


MIN_OOS_SAMPLE = 30


@dataclass(frozen=True)
class ImprovementDecision:
    priority: str
    action: str
    reason: str
    gate: str
    safe_to_promote: bool = False


def _options_status(report: dict[str, Any] | None) -> str:
    if not report:
        return "NO_REPORT"
    if report.get("status") == "BLOCKED_SUPABASE_RESTRICTED":
        return "BLOCKED_SUPABASE_RESTRICTED"
    if report.get("market_validation") == "NOT_RUN":
        return "NOT_RUN"
    if report.get("status") == "OK":
        return "OK"
    return str(report.get("status") or "UNKNOWN")


def next_decision(
    *,
    ci_passed: bool,
    options_report: dict[str, Any] | None = None,
    storage_report: dict[str, Any] | None = None,
    trade_outcome_count: int = 0,
) -> ImprovementDecision:
    if not ci_passed:
        return ImprovementDecision(
            priority="P0",
            action="fix_ci",
            reason="CI is red; do not interpret research output or change production.",
            gate="CI_GREEN",
        )

    status = _options_status(options_report)
    if status == "BLOCKED_SUPABASE_RESTRICTED":
        return ImprovementDecision(
            priority="P0",
            action="unblock_supabase",
            reason="Real historical options replay is blocked by the Supabase project restriction.",
            gate="MARKET_DATA_AVAILABLE",
        )

    if storage_report and storage_report.get("failed"):
        return ImprovementDecision(
            priority="P0",
            action="repair_storage",
            reason="Storage maintenance reported a failure; data retention must be healthy first.",
            gate="STORAGE_HEALTHY",
        )

    if status != "OK":
        return ImprovementDecision(
            priority="P1",
            action="repair_market_validation",
            reason="No usable point-in-time market validation report exists yet.",
            gate="MARKET_DATA_AVAILABLE",
        )

    dataset = (options_report or {}).get("dataset") or {}
    usable_rows = int(dataset.get("rows") or 0)
    if usable_rows < MIN_OOS_SAMPLE:
        return ImprovementDecision(
            priority="P1",
            action="collect_more_market_history",
            reason=f"Only {usable_rows} usable research rows; need at least {MIN_OOS_SAMPLE} before model selection is credible.",
            gate="OOS_SAMPLE>=30",
        )

    if trade_outcome_count < MIN_OOS_SAMPLE:
        return ImprovementDecision(
            priority="P1",
            action="increase_trade_outcomes",
            reason=f"Only {trade_outcome_count} closed trade outcomes are logged; keep the optimizer research-only.",
            gate="TRADE_OUTCOMES>=30",
        )

    enhanced = (options_report or {}).get("enhanced_league") or {}
    if not enhanced:
        return ImprovementDecision(
            priority="P1",
            action="run_model_ablation",
            reason="Market history exists but the enhanced options league has not produced a comparison.",
            gate="MODEL_COMPARISON_READY",
        )

    for horizon, result in enhanced.items():
        if isinstance(result, dict) and result.get("best_oos_model"):
            return ImprovementDecision(
                priority="P2",
                action="run_robustness_and_shadow",
                reason=f"{horizon} has a candidate OOS winner; test stability, ablation, and unseen shadow performance before promotion.",
                gate="ROBUSTNESS_PASSED",
            )

    return ImprovementDecision(
        priority="P2",
        action="expand_research",
        reason="Market validation exists but no robust winner is eligible for promotion.",
        gate="ROBUSTNESS_PASSED",
    )


def build_report(
    *,
    ci_passed: bool,
    options_report: dict[str, Any] | None,
    storage_report: dict[str, Any] | None,
    trade_outcome_count: int,
) -> dict[str, Any]:
    decision = next_decision(
        ci_passed=ci_passed,
        options_report=options_report,
        storage_report=storage_report,
        trade_outcome_count=trade_outcome_count,
    )
    return {
        "loop_version": "1.0",
        "pipeline": ["TEST", "DATA", "VALIDATE", "ABLATE", "TUNE", "ROBUSTNESS", "SHADOW", "PROMOTE"],
        "inputs": {
            "ci_passed": ci_passed,
            "options_status": _options_status(options_report),
            "trade_outcome_count": trade_outcome_count,
        },
        "decision": asdict(decision),
        "promotion_policy": {
            "synthetic_smoke_can_promote": False,
            "market_validation_required": True,
            "minimum_oos_rows": MIN_OOS_SAMPLE,
            "minimum_trade_outcomes": MIN_OOS_SAMPLE,
        },
    }


def tuning_advice(reviews: list[dict[str, Any]], *, minimum: int = 15) -> dict[str, Any]:
    """Suggest (never apply) a change from recent failure types."""
    reviews = [r for r in reviews if r.get("failure_type")]  # unclassified rows dilute shares
    total = len(reviews)
    if total < max(1, minimum):
        return {"reviews": total, "advice": [], "note": f"need {minimum} reviews"}
    share = {
        kind: sum(r.get("failure_type") == kind for r in reviews) / total
        for kind in ("EARLY_SL_THEN_HIT_TP", "CHOP_OVERTRADED", "DIRECTION_WRONG")
    }
    advice = []
    if share["EARLY_SL_THEN_HIT_TP"] >= 0.25:
        advice.append("stops look tight: test a wider ATR stop in shadow")
    if share["CHOP_OVERTRADED"] >= 0.30:
        advice.append("many chop losses: test a higher conviction floor in shadow")
    if share["DIRECTION_WRONG"] >= 0.50:
        advice.append("direction is the main loss: review bias inputs before stops")
    return {"reviews": total, "share": {k: round(v, 2) for k, v in share.items()}, "advice": advice}


__all__ = ["ImprovementDecision", "build_report", "next_decision", "tuning_advice"]
