"""Utility Layer V1: one deterministic packet for every renderer and analyst."""
from __future__ import annotations
from typing import Any
from .market_snapshot import build_snapshot,session_clock
from .iv_analytics import build_iv_analytics
from .historical_compare import choose_comparisons
from .data_health import build_data_health
from .liquidity_map import build_liquidity_map

def build_utility_layer(parsed:dict[str,Any], history:dict[str,Any]|None=None)->dict[str,Any]:
    history=history or {}
    snapshot=build_snapshot(parsed)
    layer={
        "version":"utility-layer-v1",
        "as_of":snapshot["as_of"],
        "session":session_clock(snapshot["as_of"]),
        "data_health":build_data_health(parsed,history),
        "historical_comparison":choose_comparisons(parsed,history),
        "iv":build_iv_analytics(parsed,snapshot.get("time_series")),
        "liquidity":build_liquidity_map(parsed,snapshot),
    }
    snapshot["utility"]=layer
    layer["snapshot"]=snapshot
    return layer
