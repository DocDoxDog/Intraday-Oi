"""Deterministic macro-event causality engine for GOLD OI BOT.

Purpose:
- Translate a verified macro release into an evidence-based transmission chain.
- Separate headline shock, policy implication, and asset-price reaction.
- Avoid the common mistake: weak jobs == automatic Fed cut / strong jobs == automatic hike.
- Never creates a trade entry by itself; market reaction and execution gates remain authoritative.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    multiplier = 1.0
    suffix = text[-1:].upper()
    if suffix in {"K", "M", "B"}:
        multiplier = {"K": 1_000.0, "M": 1_000_000.0, "B": 1_000_000_000.0}[suffix]
        text = text[:-1].strip()
    text = text.replace("%", "").strip()
    try:
        return float(text) * multiplier
    except ValueError:
        return None


def _text(*values: Any) -> str:
    return " ".join(str(v or "") for v in values).strip().lower()


def _event_kind(action: dict[str, Any]) -> str:
    blob = _text(
        action.get("event_type"),
        action.get("headline"),
        action.get("event_name"),
        action.get("indicator"),
        action.get("calendar_name"),
    )
    if any(x in blob for x in ("nonfarm", "non-farm", "non farm", "nfp", "payroll")):
        return "NFP"
    if any(x in blob for x in (
        "unemployment", "jobless rate", "jobless claims",
        "initial claims", "continuing claims",
    )):
        return "UNEMPLOYMENT"
    if any(x in blob for x in ("average hourly", "hourly earnings", "wage", "pay growth")):
        return "WAGES"
    if "core pce" in blob:
        return "CORE_PCE"
    if "pce" in blob:
        return "PCE"
    if any(x in blob for x in ("cpi", "consumer price", "ppi", "producer price")):
        return "CPI"
    if any(x in blob for x in ("fomc", "fed decision", "federal reserve", "interest rate decision")):
        return "FED"
    if any(x in blob for x in ("retail sales", "consumer spending")):
        return "CONSUMPTION"
    if any(x in blob for x in ("ism", "manufacturing pmi", "services pmi", "pmi")):
        return "PMI"
    return "GENERIC"


def _indicator_direction(kind: str, delta: float | None) -> str:
    if delta is None:
        return "UNKNOWN"
    if kind == "UNEMPLOYMENT":
        return "HAWKISH" if delta < 0 else "DOVISH" if delta > 0 else "NEUTRAL"
    if kind in {"CPI", "CORE_PCE", "PCE", "WAGES"}:
        return "HAWKISH" if delta > 0 else "DOVISH" if delta < 0 else "NEUTRAL"
    if kind in {"NFP", "CONSUMPTION", "PMI"}:
        return "HAWKISH" if delta > 0 else "DOVISH" if delta < 0 else "NEUTRAL"
    return "HAWKISH" if delta > 0 else "DOVISH" if delta < 0 else "NEUTRAL"


def _strength(kind: str, delta: float | None, forecast: float | None) -> str:
    if delta is None:
        return "UNKNOWN"
    if kind == "NFP":
        a = abs(delta)
        if a >= 75_000:
            return "EXTREME"
        if a >= 35_000:
            return "STRONG"
        if a >= 15_000:
            return "MODERATE"
        return "SMALL"
    if kind in {"UNEMPLOYMENT", "CPI", "CORE_PCE", "PCE", "WAGES"}:
        a = abs(delta)
        if a >= 0.20:
            return "STRONG"
        if a >= 0.10:
            return "MODERATE"
        if a >= 0.05:
            return "SMALL"
        return "TINY"
    if forecast not in (None, 0):
        relative = abs(delta / forecast)
        if relative >= 0.50:
            return "STRONG"
        if relative >= 0.20:
            return "MODERATE"
        return "SMALL"
    return "UNKNOWN"


def _secondary_fields(action: dict[str, Any]) -> dict[str, dict[str, float | None]]:
    candidates = {
        "unemployment": ("unemployment_actual", "unemployment_forecast"),
        "wages": ("wage_actual", "wage_forecast"),
        "participation": ("participation_actual", "participation_forecast"),
        "average_hourly_earnings": ("average_hourly_earnings_actual", "average_hourly_earnings_forecast"),
    }
    out: dict[str, dict[str, float | None]] = {}
    for name, (actual_key, forecast_key) in candidates.items():
        actual = _num(action.get(actual_key))
        forecast = _num(action.get(forecast_key))
        if actual is None and forecast is None:
            nested = action.get(name) if isinstance(action.get(name), dict) else {}
            actual = _num(nested.get("actual"))
            forecast = _num(nested.get("forecast"))
        if actual is not None or forecast is not None:
            out[name] = {
                "actual": actual,
                "forecast": forecast,
                "delta": actual - forecast if actual is not None and forecast is not None else None,
            }
    return out


def _policy_bias(headline_bias: str, secondary: dict[str, dict[str, float | None]]) -> tuple[str, str]:
    votes = []
    if headline_bias in {"HAWKISH", "DOVISH"}:
        votes.append(headline_bias)
    for name, row in secondary.items():
        delta = row.get("delta")
        if delta is None:
            continue
        if name == "unemployment":
            votes.append("HAWKISH" if delta < 0 else "DOVISH" if delta > 0 else "NEUTRAL")
        elif name in {"wages", "average_hourly_earnings"}:
            votes.append("HAWKISH" if delta > 0 else "DOVISH" if delta < 0 else "NEUTRAL")
        elif name == "participation":
            votes.append("DOVISH" if delta > 0 else "HAWKISH" if delta < 0 else "NEUTRAL")

    hawkish = votes.count("HAWKISH")
    dovish = votes.count("DOVISH")
    if hawkish and dovish:
        return "MIXED", "Headline and secondary labor/inflation details point in different directions."
    if hawkish:
        return "HAWKISH_PRESSURE", "The release increases the market's pressure to keep policy tighter."
    if dovish:
        return "DOVISH_PRESSURE", "The release reduces the pressure for additional tightening."
    return "UNKNOWN", "The available release fields are insufficient to infer a policy direction."


def _gold_bias(policy_bias: str) -> tuple[str, str]:
    if policy_bias == "DOVISH_PRESSURE":
        return "BULLISH", "Lower expected rates/yields and/or a softer USD normally reduce the opportunity cost of holding gold."
    if policy_bias == "HAWKISH_PRESSURE":
        return "BEARISH", "Higher expected rates/yields and/or a firmer USD normally raise the opportunity cost of holding gold."
    if policy_bias == "MIXED":
        return "MIXED", "The policy channel is conflicting, so gold can make a two-way move before a dominant path emerges."
    return "UNKNOWN", "The macro transmission is not strong enough to infer a directional gold bias."


def _event_time_key(value: Any):
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _reaction_from_time_series(action: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    ts = (parsed.get("raw_series") or {}).get("time_series") or {}
    windows = ts.get("news_event_windows") or []
    external_id = str(action.get("external_id") or action.get("news_id") or "")
    event_time = _event_time_key(action.get("event_time"))
    for row in reversed(windows):
        if not isinstance(row, dict):
            continue
        if external_id and str(row.get("external_id") or "") == external_id:
            return row
        if event_time and _event_time_key(row.get("event_time")) == event_time:
            return row
    # Never attach the latest unrelated release reaction to this event.
    # Missing identity/time linkage means the observed reaction is UNKNOWN.
    return {}


def _reaction_label(value: float | None) -> str:
    if value is None:
        return "UNKNOWN"
    if value > 0.001:
        return "UP"
    if value < -0.001:
        return "DOWN"
    return "FLAT"


def build_macro_event_causality(
    action: dict[str, Any],
    parsed: dict[str, Any] | None = None,
    related_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    parsed = parsed or {}
    related_events = related_events or []
    kind = _event_kind(action)
    actual = _num(action.get("actual"))
    forecast = _num(action.get("forecast"))
    previous = _num(action.get("previous"))
    delta = actual - forecast if actual is not None and forecast is not None else None
    headline_bias = _indicator_direction(kind, delta)
    strength = _strength(kind, delta, forecast)
    secondary = _secondary_fields(action)
    for related in related_events:
        related_kind = _event_kind(related)
        if related_kind not in {"UNEMPLOYMENT", "WAGES"}:
            continue
        related_fields = _secondary_fields({
            "unemployment_actual": related.get("actual") if related_kind == "UNEMPLOYMENT" else None,
            "unemployment_forecast": related.get("forecast") if related_kind == "UNEMPLOYMENT" else None,
            "wage_actual": related.get("actual") if related_kind == "WAGES" else None,
            "wage_forecast": related.get("forecast") if related_kind == "WAGES" else None,
            "average_hourly_earnings_actual": related.get("actual") if related_kind == "WAGES" else None,
            "average_hourly_earnings_forecast": related.get("forecast") if related_kind == "WAGES" else None,
        })
        for name, row in related_fields.items():
            secondary.setdefault(name, row)
    policy_bias, policy_reason = _policy_bias(headline_bias, secondary)
    gold_bias, gold_reason = _gold_bias(policy_bias)
    reaction = _reaction_from_time_series(action, parsed)
    post5 = _num(reaction.get("post_5m_return"))
    post30 = _num(reaction.get("post_30m_return"))
    current_reaction = _reaction_label(post5)

    reversal_risk = "LOW"
    reversal_reason = "No contradictory reaction has been observed."
    if gold_bias in {"BULLISH", "BEARISH"} and post5 is not None:
        expected_up = gold_bias == "BULLISH"
        sign_matches = (post5 > 0) if expected_up else (post5 < 0)
        if not sign_matches and abs(post5) > 0.002:
            reversal_risk = "HIGH"
            reversal_reason = "The first price impulse is opposite the macro policy channel; liquidity/positioning may dominate before the fundamental path appears."
    if gold_bias in {"BULLISH", "BEARISH"} and post5 is not None and post30 is not None:
        first_positive = post5 > 0
        later_positive = post30 > 0
        if first_positive != later_positive and abs(post5) > 0.002 and abs(post30) > 0.002:
            reversal_risk = "CONFIRMED"
            reversal_reason = "The post-release path changed sign between the first reaction and the 30-minute response."

    if kind == "NFP" and policy_bias == "DOVISH_PRESSURE":
        transmission = (
            "Jobs materially missed expectations: immediate rate/yield pressure is lower, "
            "which is normally supportive for gold. A later reversal is still possible if "
            "existing Fed pricing, inflation/wage details, or positioning keep the policy path hawkish."
        )
    elif kind in {"CPI", "CORE_PCE", "PCE", "WAGES"} and policy_bias == "HAWKISH_PRESSURE":
        transmission = (
            "Inflation/wage pressure is hotter than expected: the market can price a higher-for-longer "
            "path, lifting yields/USD and creating a bearish gold transmission."
        )
    else:
        transmission = (
            "The headline is only the first leg. The engine will prioritize policy-sensitive details, "
            "then yields/USD, then gold price acceptance rather than assuming a one-way reaction."
        )

    market_state = (parsed.get("raw_series") or {}).get("macro_state") or {}
    policy_rate = _num(((market_state.get("series") or {}).get("policy_rate") or {}).get("value"))

    confidence = "LOW"
    if delta is not None and strength in {"STRONG", "EXTREME"}:
        confidence = "HIGH"
    elif delta is not None:
        confidence = "MEDIUM"
    if policy_bias == "MIXED":
        confidence = "MEDIUM" if delta is not None else "LOW"

    return {
        "version": "macro-causality-v1",
        "event_kind": kind,
        "confidence": confidence,
        "surprise": {
            "actual": actual,
            "forecast": forecast,
            "previous": previous,
            "delta": delta,
            "direction": headline_bias,
            "strength": strength,
        },
        "secondary": secondary,
        "related_events": [
            {
                "headline": row.get("headline"),
                "event_kind": _event_kind(row),
                "actual": row.get("actual"),
                "forecast": row.get("forecast"),
                "previous": row.get("previous"),
            }
            for row in related_events
            if _event_kind(row) in {"UNEMPLOYMENT", "WAGES"}
        ],
        "economic_state": {
            "headline": "COOLING" if headline_bias == "DOVISH" else "HOTTER" if headline_bias == "HAWKISH" else "MIXED",
        },
        "policy": {
            "bias": policy_bias,
            "reason": policy_reason,
            "policy_rate_context": policy_rate,
            "important_limit": "Macro release does not override already-priced Fed expectations.",
        },
        "gold": {
            "fundamental_bias": gold_bias,
            "reason": gold_reason,
            "primary_channel": "Fed path -> Treasury yields -> USD -> Gold",
        },
        "horizons": {
            "T+0_5m": "liquidity/positioning impulse",
            "T+5_30m": "rates/USD repricing and first acceptance",
            "T+30m_4h": "policy-path repricing, revisions, secondary details, and trend acceptance",
        },
        "market_reaction": {
            "post_5m_return": post5,
            "post_30m_return": post30,
            "post_5m_direction": current_reaction,
            "reversal_risk": reversal_risk,
            "reversal_reason": reversal_reason,
        },
        "transmission": transmission,
        "trade_note": (
            "Macro causality is a thesis layer, not an entry signal. Entry/SL/TP still require "
            "price structure, liquidity/gamma, volatility, and execution/risk gates."
        ),
    }


__all__ = ["build_macro_event_causality"]
