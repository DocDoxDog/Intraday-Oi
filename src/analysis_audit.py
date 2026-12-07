"""Deterministic audit of analyst coherence.

This module does not judge whether the market will go up or down. It verifies
that the delivered story is internally consistent with the canonical evidence:
coordinates, levels, psychology, squeeze state, and execution ordering.

The goal is to catch the exact class of failures that produce a plausible-looking
Telegram message while two different parts of the system describe different
markets.
"""

from __future__ import annotations

from math import isfinite
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def _levels(parsed: dict[str, Any]) -> dict[str, Any]:
    return ((parsed.get("raw_series") or {}).get("market_state") or {}).get("levels") or {}


def _gamma(parsed: dict[str, Any]) -> dict[str, Any]:
    return ((parsed.get("raw_series") or {}).get("market_state") or {}).get("gamma") or {}


def _psychology(parsed: dict[str, Any]) -> dict[str, Any]:
    return (parsed.get("raw_series") or {}).get("market_psychology") or {}


def _execution(ai_result: dict[str, Any]) -> dict[str, Any]:
    return ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})


def audit_analysis(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    issues: list[str] = []
    warnings: list[str] = []
    checks: dict[str, str] = {}

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    levels = _levels(parsed)
    gamma = _gamma(parsed)
    psychology = _psychology(parsed)
    flow = state.get("flow") or {}

    current = _n(parsed.get("cfd_price"))
    resistance = _n(levels.get("resistance_current"))
    support = _n(levels.get("support_current"))
    main_resistance = _n(levels.get("resistance_main"))
    main_support = _n(levels.get("support_main"))

    # 1. Coordinate contract.
    if current is None:
        issues.append("CFD_PRICE_MISSING_FOR_ANALYSIS")
        checks["coordinate"] = "BLOCK"
    elif support is not None and resistance is not None and support >= resistance:
        issues.append("SUPPORT_NOT_BELOW_RESISTANCE")
        checks["coordinate"] = "BLOCK"
    else:
        checks["coordinate"] = "PASS"

    if current is not None and resistance is not None and resistance <= current:
        warnings.append("CURRENT_RESISTANCE_NOT_ABOVE_PRICE")
    if current is not None and support is not None and support >= current:
        warnings.append("CURRENT_SUPPORT_NOT_BELOW_PRICE")

    if levels.get("level_collision"):
        issues.append("LEVEL_COLLISION")
    elif (
        current is not None
        and resistance is not None
        and support is not None
        and abs(resistance - support) < 1e-9
    ):
        issues.append("LEVEL_COLLISION")

    # 2. Canonical gamma-to-CFD consistency.
    future = _n(parsed.get("future_price"))
    cfd = _n(parsed.get("cfd_price"))
    for state_key, raw_key in (("call_wall", "call_wall"), ("put_wall", "put_wall")):
        canonical = _n(gamma.get(state_key))
        raw_value = _n((raw.get("gex") or {}).get(raw_key))
        if canonical is None or raw_value is None or future is None or cfd is None:
            continue
        expected = raw_value - future + cfd
        if abs(canonical - expected) > 0.25:
            issues.append(f"GAMMA_COORDINATE_MISMATCH_{state_key.upper()}")

    # 3. Main wall ordering.
    if main_resistance is not None and main_support is not None and main_support >= main_resistance:
        warnings.append("MAIN_WALL_ORDER_UNUSUAL")

    # 4. Psychology consistency.
    p_dealer = psychology.get("dealer") or {}
    dealer_regime = str(p_dealer.get("regime") or "UNKNOWN")
    net_gex = _n(gamma.get("net_gex"))
    expected_regime = (
        "POSITIVE_GAMMA" if net_gex is not None and net_gex > 0
        else "NEGATIVE_GAMMA" if net_gex is not None and net_gex < 0
        else "UNKNOWN"
    )
    if expected_regime != "UNKNOWN" and dealer_regime != expected_regime:
        issues.append("PSYCHOLOGY_DEALER_GAMMA_MISMATCH")

    squeeze = psychology.get("squeeze") or {}
    squeeze_status = str(squeeze.get("status") or "")
    squeeze_score = _n(squeeze.get("score"))
    squeeze_direction = str(squeeze.get("direction") or "")
    if squeeze_status == "CONFIRMED_PROXY" and (
        squeeze_score is None or squeeze_score < 4 or squeeze_direction == "MIXED"
    ):
        issues.append("SQUEEZE_CONFIRMED_WITHOUT_DIRECTIONAL_EVIDENCE")

    wall_events = psychology.get("wall_events") or []
    event_times = [str(x.get("time") or "") for x in wall_events if x.get("time")]
    if event_times != sorted(event_times):
        issues.append("WALL_EVENTS_NOT_CHRONOLOGICAL")

    # 5. Positioning evidence must retain the OI limitation.
    evidence = psychology.get("evidence_contract") or {}
    limitations = " ".join(str(x) for x in evidence.get("not_observable") or [])
    players = psychology.get("players") or {}
    player_limitations = " ".join(
        str(x)
        for side in ("call", "put")
        for x in (players.get(side) or {}).get("limitations") or []
    )
    if "aggressor" not in (limitations + player_limitations).lower():
        issues.append("OI_AGGRESSOR_LIMITATION_MISSING")

    positioning_context = psychology.get("positioning_context") or {}
    if positioning_context and "buy/sell" in str(positioning_context.get("interpretation", "")).lower():
        warnings.append("POSITIONING_CONTEXT_WORDING_REVIEW")

    # 6. Execution ladder sanity.
    execution = _execution(ai_result)
    primary = execution.get("primary_setup")
    if isinstance(primary, dict):
        side = str(primary.get("side") or "").upper()
        trigger = _n(primary.get("trigger") or primary.get("entry_reference"))
        stop = _n(primary.get("stop"))
        targets = [_n(x) for x in primary.get("targets") or [] if _n(x) is not None]
        ready = bool(primary.get("execution_ready"))

        if side.startswith("LONG") and trigger is not None and stop is not None and stop >= trigger:
            issues.append("PRIMARY_LONG_STOP_NOT_BELOW_TRIGGER")
        if side.startswith("SHORT") and trigger is not None and stop is not None and stop <= trigger:
            issues.append("PRIMARY_SHORT_STOP_NOT_ABOVE_TRIGGER")
        if targets:
            for i, target in enumerate(targets):
                if side.startswith("LONG") and trigger is not None and target <= trigger:
                    issues.append(f"PRIMARY_LONG_TARGET_{i+1}_WRONG_SIDE")
                if side.startswith("SHORT") and trigger is not None and target >= trigger:
                    issues.append(f"PRIMARY_SHORT_TARGET_{i+1}_WRONG_SIDE")
                if i and (
                    (side.startswith("LONG") and target <= targets[i - 1])
                    or (side.startswith("SHORT") and target >= targets[i - 1])
                ):
                    issues.append("PRIMARY_TARGETS_NOT_MONOTONIC")
        if ready and str(execution.get("trade_permission") or "").upper() != "ENTER_CONDITION_SATISFIED":
            warnings.append("PRIMARY_EXECUTION_READY_WITHOUT_PERMISSION")

    # 7. Narrative scenario coherence.
    base_case = str(ai_result.get("base_case") or "")
    alternative = str(ai_result.get("alternative_case") or "")
    if base_case and alternative and base_case.strip() == alternative.strip():
        warnings.append("BASE_AND_ALTERNATIVE_SCENARIO_IDENTICAL")

    direction = str(
        (ai_result.get("trade_plan") or {}).get("direction")
        or ai_result.get("bias")
        or ""
    ).upper()
    if direction not in {"", "BULLISH", "BEARISH", "MIXED", "WAIT"}:
        warnings.append("UNKNOWN_ANALYST_DIRECTION_LABEL")

    # 8. Presentation coverage audit: when the evidence exists, the customer
    # article must actually explain it. This catches the old failure mode where
    # the engine computed Gamma/IV/squeeze/price journey but Telegram only
    # printed a generic OI paragraph.
    try:
        from src.customer_narrative_writer import build_human_article
        article = build_human_article(parsed, {}, ai_result)
    except Exception as exc:
        article = ""
        issues.append("CUSTOMER_ARTICLE_RENDER_EXCEPTION")
        warnings.append(f"CUSTOMER_ARTICLE_RENDER_ERROR_{type(exc).__name__}")

    coverage = {}
    gamma_available = net_gex is not None or any(_n(gamma.get(k)) is not None for k in ("call_wall", "put_wall", "gamma_flip"))
    iv_available = _n((state.get("volatility") or {}).get("iv")) is not None or _n(parsed.get("vol")) is not None
    squeeze_available = bool(psychology.get("squeeze"))
    journey_available = bool((psychology.get("price_journey") or {}).get("timeframes"))
    oi_available = bool(psychology.get("positioning_events")) or any(
        _n(flow.get(k)) is not None for k in ("delta_oi_put", "delta_oi_call", "oi_change_put", "oi_change_call")
    )
    wall_response_available = bool(psychology.get("wall_events"))
    liquidity_available = bool(state.get("liquidity"))
    structure_available = any(
        str(((state.get("technical") or {}).get(tf) or {}).get(k) or "").lower() not in {"", "none"}
        for tf in ("m5", "m15") for k in ("bos", "choch", "sweep")
    )
    skew_available = _n((state.get("volatility") or {}).get("skew")) is not None
    dex_available = _n((state.get("dex") or {}).get("net_dex")) is not None
    basis_available = _n(parsed.get("basis_diff")) is not None

    required = [
        ("gamma", gamma_available, "Gamma"),
        ("iv", iv_available, "IV"),
        ("squeeze", squeeze_available, "squeeze"),
        ("price_journey", journey_available, "M15"),
        ("oi", oi_available, "OI"),
        ("wall_response", wall_response_available, "ระดับ"),
        ("liquidity", liquidity_available, "สภาพคล่อง"),
        ("structure", structure_available, "M5"),
        ("skew", skew_available, "skew"),
        ("dex", dex_available, "DEX"),
        ("basis", basis_available, "Basis"),
    ]
    for name, available, token in required:
        covered = (token.lower() in article.lower()) if article else False
        coverage[name] = {"available": available, "covered": covered}
        if available and not covered:
            warnings.append(f"NARRATIVE_MISSING_{name.upper()}")

    # The core market story is not allowed to silently collapse to an OI-only
    # note when the richer evidence is present.
    core_missing = [name for name in ("gamma", "iv", "squeeze", "price_journey", "oi")
                    if coverage.get(name, {}).get("available") and not coverage.get(name, {}).get("covered")]
    if len(core_missing) >= 3:
        issues.append("NARRATIVE_CORE_COVERAGE_TOO_LOW")

    # 8. Data-quality awareness.
    runtime = raw.get("runtime_quality") or {}
    if runtime.get("status") == "BLOCKED":
        issues.append("RUNTIME_QUALITY_BLOCKED")
    if not (raw.get("news_context") or parsed.get("news_context")):
        warnings.append("NO_NEWS_EVIDENCE_FOR_CATALYST_LAYER")

    status = "BLOCKED" if issues else "WARN" if warnings else "PASS"
    severity = "CRITICAL" if issues else "WARNING" if warnings else "NONE"

    return {
        "version": "analysis-audit-v1",
        "status": status,
        "severity": severity,
        "issue_count": len(issues),
        "warning_count": len(warnings),
        "issues": issues,
        "warnings": warnings,
        "checks": checks,
        "coverage": coverage,
        "canonical": {
            "current_cfd": current,
            "resistance_current": resistance,
            "support_current": support,
            "resistance_main": main_resistance,
            "support_main": main_support,
        },
        "policy": {
            "blocked_means": "Do not publish executable Entry/SL/TP while a critical consistency error is unresolved.",
            "warning_means": "Narrative may publish but remains conditional.",
        },
    }


def downgrade_execution_on_audit_failure(ai_result: dict[str, Any], audit: dict[str, Any]) -> dict[str, Any]:
    """Remove executable authority when the analyst map is internally inconsistent."""
    if str(audit.get("status") or "") != "BLOCKED":
        return ai_result

    out = dict(ai_result)
    out["analysis_status"] = "DATA_CONFLICT"
    trade_plan = dict(out.get("trade_plan") or {})
    trade_plan["status"] = "CONDITIONAL"
    trade_plan["direction"] = "WAIT"
    execution = dict(trade_plan.get("execution_plan") or {})
    primary = dict(execution.get("primary_setup") or {})
    primary["execution_ready"] = False
    primary["state"] = "NO_TRADE"
    execution["primary_setup"] = primary
    execution["trade_permission"] = "HOLD_ANALYSIS_CONFLICT"
    trade_plan["execution_plan"] = execution
    out["trade_plan"] = trade_plan
    return out


__all__ = ["audit_analysis", "downgrade_execution_on_audit_failure"]
