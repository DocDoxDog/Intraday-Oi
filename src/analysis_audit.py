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

    # A boundary can be behind price after a real breakout/breakdown. That is
    # a state transition, not an internal contradiction. Only flag a boundary
    # when it is semantically impossible for the current market state.
    if current is not None and resistance is not None and support is not None:
        if support < current < resistance:
            checks["location"] = "INSIDE_BOUNDARIES"
        elif current > resistance:
            checks["location"] = "ABOVE_RESISTANCE_BREAKOUT_STATE"
            warnings.append("PRICE_ABOVE_REACTION_RESISTANCE")
        elif current < support:
            checks["location"] = "BELOW_SUPPORT_BREAKDOWN_STATE"
            warnings.append("PRICE_BELOW_REACTION_SUPPORT")
        else:
            checks["location"] = "BOUNDARY_EDGE"
    elif current is not None:
        checks["location"] = "PARTIAL_BOUNDARIES"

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

    # 3. Main wall ordering and semantic role.
    if main_resistance is not None and main_support is not None:
        if main_support > main_resistance:
            issues.append("OPTION_WALLS_REVERSED")
        elif abs(main_support - main_resistance) < 1e-9:
            if (
                support is None
                or resistance is None
                or abs(support - resistance) < 1e-9
            ):
                warnings.append("OPTION_WALLS_COLLIDE_USE_REACTION_BOUNDARIES")
    levels_sources = (
        str(levels.get("support_current_source") or ""),
        str(levels.get("resistance_current_source") or ""),
    )
    if levels_sources[0] == "PUT_WALL" and main_support is not None and support is not None:
        if abs(main_support - support) > 1e-6:
            warnings.append("PUT_WALL_SOURCE_DISTANCE_REVIEW")
    if levels_sources[1] == "CALL_WALL" and main_resistance is not None and resistance is not None:
        if abs(main_resistance - resistance) > 1e-6:
            warnings.append("CALL_WALL_SOURCE_DISTANCE_REVIEW")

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
    if squeeze_status in {"CONFIRMED_PROXY", "DEVELOPING"} and squeeze_direction == "MIXED":
        warnings.append("SQUEEZE_DIRECTION_UNRESOLVED")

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
    positioning_interpretation = str(
        positioning_context.get("interpretation") or ""
    ).lower()
    # The current context contract explicitly says that buy/sell identity is
    # not observable from OI alone. Do not flag that correct limitation wording.
    if (
        "buy/sell" in positioning_interpretation
        and "not a buy/sell classifier" not in positioning_interpretation
        and "needed to identify" not in positioning_interpretation
    ):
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

    # 7. Execution must not present a directional primary while mixed HTF
    # structure and genuinely mid-range price still say WAIT_RANGE.
    structural_bias = str(
        (state.get("decision") or {}).get("structural_bias")
        or (((state.get("decision_framework") or {}).get("steps") or {})
            .get("1_market_state") or {}).get("htf_structure")
        or "mixed"
    ).lower()
    squeeze_status = str((psychology.get("squeeze") or {}).get("status") or "").upper()
    technical_exec = state.get("technical") or {}
    atr = _n(((technical_exec.get("m5") or {}).get("atr14")))
    distance_limit = max(1.0, (atr or 0.0) * 0.35)
    midrange = bool(
        current is not None
        and support is not None
        and resistance is not None
        and support < current < resistance
        and (current - support) > distance_limit
        and (resistance - current) > distance_limit
    )
    preferred_setup = str(execution.get("preferred_setup") or "").upper()
    primary_exec = execution.get("primary_setup")
    primary_route = str((primary_exec or {}).get("route") or "").upper() if isinstance(primary_exec, dict) else ""
    primary_side = str((primary_exec or {}).get("side") or "").upper() if isinstance(primary_exec, dict) else ""
    if structural_bias == "mixed" and midrange and squeeze_status != "TRIGGERED":
        checks["midrange_execution"] = "WAIT_RANGE_REQUIRED"
        if preferred_setup != "WAIT_RANGE" or primary_route != "WAIT_RANGE" or primary_side != "WAIT":
            issues.append("MIXED_MIDRANGE_PRIMARY_DIRECTION")
        if not (execution.get("pending_orders") or []):
            warnings.append("WAIT_RANGE_PENDING_ROUTES_MISSING")
    else:
        checks["midrange_execution"] = "NOT_APPLICABLE"

    # Structural target chain must move away from the trigger boundary.
    up_chain = [
        _n(x) for x in (levels.get("structure_up_chain") or levels.get("gamma_wall_up_chain") or [])
        if _n(x) is not None
    ]
    down_chain = [
        _n(x) for x in (levels.get("structure_down_chain") or levels.get("gamma_wall_down_chain") or [])
        if _n(x) is not None
    ]
    if resistance is not None:
        if any(x <= resistance for x in up_chain):
            issues.append("UP_STRUCTURE_CHAIN_NOT_ABOVE_RESISTANCE")
        if up_chain and any(up_chain[i] <= up_chain[i - 1] for i in range(1, len(up_chain))):
            issues.append("UP_STRUCTURE_CHAIN_NOT_MONOTONIC")
    if support is not None:
        if any(x >= support for x in down_chain):
            issues.append("DOWN_STRUCTURE_CHAIN_NOT_BELOW_SUPPORT")
        if down_chain and any(down_chain[i] >= down_chain[i - 1] for i in range(1, len(down_chain))):
            issues.append("DOWN_STRUCTURE_CHAIN_NOT_MONOTONIC")

    # 8. Narrative scenario coherence.
    base_case = str(ai_result.get("base_case") or "")
    alternative = str(ai_result.get("alternative_case") or "")
    if base_case and alternative and base_case.strip() == alternative.strip():
        warnings.append("BASE_AND_ALTERNATIVE_SCENARIO_IDENTICAL")

    direction = str(
        (ai_result.get("trade_plan") or {}).get("direction")
        or ai_result.get("bias")
        or ""
    ).upper()
    if direction not in {
        "", "BULLISH", "BEARISH", "MIXED", "WAIT",
        "BUY", "SELL", "LONG", "SHORT", "NEUTRAL",
    }:
        warnings.append("UNKNOWN_ANALYST_DIRECTION_LABEL")

    # 9. Customer-story coverage audit. The engine may know Gamma/IV/squeeze/
    # price journey/etc. while the prose still collapses to an OI-only note.
    # When evidence exists, require the article to mention it. Omissions are
    # warnings unless the core market story collapses across several dimensions.
    try:
        from src.customer_narrative_writer import build_human_article
        article = build_human_article(parsed, {}, ai_result)
    except Exception as exc:
        article = ""
        issues.append("CUSTOMER_ARTICLE_RENDER_EXCEPTION")
        warnings.append(f"CUSTOMER_ARTICLE_RENDER_ERROR_{type(exc).__name__}")

    flow = state.get("flow") or {}
    volatility = state.get("volatility") or {}
    technical = state.get("technical") or {}
    coverage: dict[str, dict[str, bool]] = {}

    available_items = {
        "gamma": net_gex is not None or any(_n(gamma.get(k)) is not None for k in ("call_wall", "put_wall", "gamma_flip")),
        "iv": _n(volatility.get("iv")) is not None or _n(parsed.get("vol")) is not None,
        "squeeze": bool(psychology.get("squeeze")),
        "price_journey": bool((psychology.get("price_journey") or {}).get("timeframes")),
        "oi": bool(psychology.get("positioning_events")) or any(
            _n(flow.get(k)) is not None for k in ("delta_oi_put", "delta_oi_call", "oi_change_put", "oi_change_call")
        ),
        "wall_response": bool(psychology.get("wall_events")),
        "liquidity": bool(state.get("liquidity")),
        "structure": any(
            str(((technical.get(tf) or {}).get(k) or "")).lower() not in {"", "none"}
            for tf in ("m5", "m15") for k in ("bos", "choch", "sweep")
        ),
        "skew": _n(volatility.get("skew")) is not None,
        "dex": _n((state.get("dex") or {}).get("net_dex")) is not None,
        "basis": _n(parsed.get("basis_diff")) is not None,
    }
    token_map = {
        "gamma": "gamma",
        "iv": "iv",
        "squeeze": "squeeze",
        "price_journey": "m15",
        "oi": "oi",
        "wall_response": "ระดับ",
        "liquidity": "สภาพคล่อง",
        "structure": "m5",
        "skew": "skew",
        "dex": "dex",
        "basis": "basis",
    }
    article_lower = article.lower() if article else ""
    for name, available in available_items.items():
        token = token_map[name]
        covered = bool(available and token in article_lower)
        coverage[name] = {"available": bool(available), "covered": covered}
        if available and not covered:
            # Optional telemetry such as Skew/DEX/Basis may be useful internally
            # but is intentionally omitted from the compact customer article.
            if name in {"gamma", "iv", "squeeze", "price_journey", "oi", "wall_response", "liquidity", "structure"}:
                warnings.append(f"NARRATIVE_MISSING_{name.upper()}")

    core_missing = [
        name for name in ("gamma", "iv", "squeeze", "price_journey", "oi")
        if coverage.get(name, {}).get("available") and not coverage.get(name, {}).get("covered")
    ]
    if len(core_missing) >= 3:
        issues.append("NARRATIVE_CORE_COVERAGE_TOO_LOW")

    # 9. Data-quality awareness.
    runtime = raw.get("runtime_quality") or {}
    if runtime.get("status") == "BLOCKED":
        issues.append("RUNTIME_QUALITY_BLOCKED")
    if not (raw.get("news_context") or parsed.get("news_context")):
        warnings.append("NO_NEWS_EVIDENCE_FOR_CATALYST_LAYER")

    status = "BLOCKED" if issues else "WARN" if warnings else "PASS"
    severity = "CRITICAL" if issues else "WARNING" if warnings else "NONE"

    return {
        "version": "analysis-audit-v2",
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
