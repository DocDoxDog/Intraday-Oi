"""Shadow-mode research context. Observes and logs; never changes a decision."""
from __future__ import annotations

from datetime import datetime, UTC
from typing import Any

from .options_probability import fresh_flow, level_probability, straddle_move
from .session_windows import session_context

HEDGING_PHRASES = ("อาจขึ้นอาจลง", "รอความชัดเจน", "โปรดใช้วิจารณญาณ", "ควรติดตาม", "ขึ้นอยู่กับหลายปัจจัย")


def hedging_hits(value: Any) -> list[str]:
    if isinstance(value, str):
        return [p for p in HEDGING_PHRASES if p in value]
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        return sorted({hit for item in value for hit in hedging_hits(item)})
    return []


def red_team(parsed: dict[str, Any], ai_result: dict[str, Any] | None, *, now: datetime) -> list[str]:
    """Deterministic objections against the current plan. Logged, not enforced."""
    raw = parsed.get("raw_series") or {}
    objections: list[str] = []
    if raw.get("data_hygiene"):
        objections.append("DATA_FEED_SUSPECT")
    for item in raw.get("news_context") or []:
        if not isinstance(item, dict) or str(item.get("impact_tier")) not in {"HIGH", "CRITICAL"}:
            continue
        try:
            when = datetime.fromisoformat(str(item.get("event_time")).replace("Z", "+00:00"))
            minutes = (when - now).total_seconds() / 60.0
        except (TypeError, ValueError):
            continue
        if 0 <= minutes <= 30:
            objections.append("HIGH_IMPACT_EVENT_WITHIN_30M")
            break
    execution = ((ai_result or {}).get("trade_plan") or {}).get("execution_plan") or {}
    for name in ("long_reclaim", "long_support", "short_rejection", "short_breakdown"):
        route = execution.get(name) or {}
        try:
            entry = float(route.get("trigger") or route.get("entry_reference"))
            risk = abs(entry - float(route["stop"]))
            reward = abs(float(route["targets"][0]) - entry)
        except (TypeError, ValueError, KeyError, IndexError):
            continue
        if risk and reward / risk < 1.0:
            objections.append(f"TP1_REWARD_BELOW_RISK:{name}")
    return objections


def build_shadow_context(parsed: dict[str, Any], ai_result: dict[str, Any] | None = None,
                         *, now: datetime | None = None) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or []
    gex = raw.get("gex") or {}
    future = parsed.get("future_price") or gex.get("future_price")
    dte = raw.get("dte") or parsed.get("dte")
    walls = {}
    for name in ("call_wall", "put_wall"):
        if gex.get(name) is not None:
            walls[name] = level_probability(rows, future, dte, gex[name])
    return {
        "mode": "SHADOW",
        "price_basis": "GC_FUTURES",
        "session": session_context(now or datetime.now(UTC)),
        "wall_probability": walls,
        "straddle_move_points": straddle_move(rows, future, dte),
        "fresh_flow": fresh_flow(rows),
        "hedging_phrases": hedging_hits(ai_result or {}),
        "red_team": red_team(parsed, ai_result, now=now or datetime.now(UTC)),
    }
