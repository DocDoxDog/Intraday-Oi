"""Role-scoped research tool registry for GOLD OI BOT V3.2.

This is a capability map, not an execution layer. It documents what each
research role may read. Trading/order tools are intentionally absent.
"""
from __future__ import annotations

ROLE_TOOLS = {
    "price_agent": (
        "read_canonical_price",
        "read_technical_state",
        "read_structural_nodes",
    ),
    "gamma_agent": (
        "read_options_chain",
        "read_gamma_state",
        "read_structural_nodes",
    ),
    "volatility_agent": (
        "read_iv_surface",
        "read_basis",
        "read_historical_volatility",
    ),
    "flow_agent": (
        "read_oi_state",
        "read_delta_exposure",
        "read_flow_hypotheses",
    ),
    "macro_event_agent": (
        "read_news_state",
        "read_macro_state",
        "read_event_calendar",
    ),
    "liquidity_agent": (
        "read_liquidity_state",
        "read_price_memory",
        "read_market_flow",
    ),
    "anomaly_agent": (
        "read_quant_metrics",
        "read_price_memory",
        "read_regime_history",
    ),
    "regime_agent": (
        "read_multi_timeframe_memory",
        "read_market_state",
        "read_session_context",
    ),
    "analyst": (
        "read_evidence_packet",
        "read_signal_cards",
        "read_scenario_tree",
        "read_edge_registry",
    ),
    "evaluator": (
        "read_evidence_packet",
        "read_signal_cards",
        "read_scenario_tree",
        "read_trade_plan",
        "read_edge_registry",
        "read_failed_theses",
    ),
    "executor": (
        "read_approved_trade_intent",
        "read_risk_gate",
    ),
}

FORBIDDEN_TOOLS = (
    "calculate_gex_from_raw_chain",
    "invent_entry_price",
    "invent_stop_price",
    "invent_target_price",
    "infer_oi_aggressor_side",
    "place_live_order",
    "override_risk_gate",
    "override_runtime_quality",
)


def tools_for(role: str) -> tuple[str, ...]:
    return tuple(ROLE_TOOLS.get(str(role).strip(), ()))


def is_allowed(role: str, tool: str) -> bool:
    return str(tool) in tools_for(role)


def is_forbidden(tool: str) -> bool:
    return str(tool) in FORBIDDEN_TOOLS


__all__ = ["ROLE_TOOLS", "FORBIDDEN_TOOLS", "tools_for", "is_allowed", "is_forbidden"]
