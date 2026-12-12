"""Evidence fusion for gold analysis.

The module separates directional evidence from options positioning context.
OI/GEX/walls never cast a bullish or bearish vote: OI has no participant-side
information by itself, and public data cannot reveal a dealer's actual book.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _direction(value: Any) -> str:
    text = str(value or "").strip().upper()
    if text in {"BULLISH", "BULL", "UP", "BUY", "NET_AGGRESSIVE_BUYING", "GOLD_SUPPORTIVE"}:
        return "BULLISH"
    if text in {"BEARISH", "BEAR", "DOWN", "SELL", "NET_AGGRESSIVE_SELLING", "GOLD_HEADWIND"}:
        return "BEARISH"
    return "UNKNOWN"


def _event_risk(parsed: dict[str, Any], now: datetime) -> dict[str, Any]:
    upcoming = []
    for row in parsed.get("news_context") or []:
        if not isinstance(row, dict):
            continue
        impact = str(row.get("relevance") or row.get("impact") or row.get("impact_tier") or "").upper()
        if impact not in {"HIGH", "MEDIUM"}:
            continue
        stamp = row.get("event_time") or row.get("scheduled_at_utc")
        try:
            event_time = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if event_time.tzinfo is None:
                continue
            minutes = (event_time.astimezone(timezone.utc) - now).total_seconds() / 60
        except (TypeError, ValueError):
            continue
        if 0 <= minutes <= 90:
            upcoming.append({
                "headline": row.get("headline") or row.get("title") or row.get("event_name"),
                "impact": impact,
                "minutes_to_event": round(minutes, 1),
                "event_time": event_time.astimezone(timezone.utc).isoformat(),
            })
    upcoming.sort(key=lambda item: item["minutes_to_event"])
    return {
        "status": "ELEVATED" if upcoming else "NO_HIGH_IMPACT_EVENT_IN_90M",
        "window_minutes": 90,
        "events": upcoming[:5],
        "note": "No event in this window does not mean the market is free of headline or geopolitical risk.",
    }


def build_evidence_fusion(
    parsed: dict[str, Any],
    state: dict[str, Any],
    multi_domain: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fuse independent evidence domains without treating OI as directional flow."""
    raw = parsed.get("raw_series") or {}
    market_state = raw.get("market_state") or {}
    domains = multi_domain or {}
    psychology = domains.get("psychology") or raw.get("market_psychology") or state.get("psychology") or {}
    macro_state = raw.get("macro_state") or state.get("macro") or {}
    technical = state.get("technical") or {}
    decision = state.get("decision") or market_state.get("decision") or {}
    votes: list[dict[str, Any]] = []

    structural = _direction(decision.get("structural_bias") or state.get("structural_bias"))
    if structural != "UNKNOWN":
        votes.append({
            "domain": "price_structure",
            "direction": structural,
            "weight": 3,
            "horizon": "intraday",
            "evidence": "Confirmed multi-timeframe structural bias",
        })

    macro_label = macro_state.get("macro_bias") or macro_state.get("gold_bias") or macro_state.get("bias")
    macro_direction = _direction(macro_label)
    # Macro is a slow-context vote only when the source layer explicitly marks
    # its core real-yield/USD observations fresh and date-aligned. Missing gate
    # metadata is treated as ineligible rather than silently trusting a label.
    macro_bias_eligible = macro_state.get("bias_eligible") is True
    macro_exclusion_reason = None
    if not macro_bias_eligible:
        macro_exclusion_reason = "CORE_MACRO_DATA_NOT_FRESH_ALIGNED_OR_VALID"
    elif macro_direction == "UNKNOWN":
        macro_exclusion_reason = "MACRO_DIRECTION_UNCONFIRMED"
    if macro_bias_eligible and macro_direction != "UNKNOWN":
        votes.append({
            "domain": "macro",
            "direction": macro_direction,
            "weight": 1,
            "horizon": "swing_context",
            "evidence": "Fresh, aligned real-yield/USD macro regime; contextual, not an entry trigger",
        })

    # Directional intraday flow belongs to market microstructure, not to the
    # slower physical gold supply/demand economics layer.
    micro = domains.get("microstructure") or {}
    gold_economics = domains.get("microeconomics") or domains.get("gold_market_economics") or {}
    aggression = micro.get("aggressor_flow") or {}
    micro_direction = _direction(aggression.get("classification"))
    instrument_relation = micro.get("instrument_relation")
    if micro_direction != "UNKNOWN" and micro.get("status") == "AVAILABLE":
        if instrument_relation == "DIRECT_TARGET":
            votes.append({
                "domain": "classified_trade_flow",
                "direction": micro_direction,
                "weight": 2,
                "horizon": "very_short_term",
                "evidence": "Classified aggressor volume on the target instrument",
            })
        elif instrument_relation == "CROSS_MARKET_GOLD_FUTURES":
            votes.append({
                "domain": "cross_market_gold_futures_flow",
                "direction": micro_direction,
                "weight": 1,
                "horizon": "very_short_term",
                "evidence": "Classified GC/MGC futures aggressor flow; proxy for spot/CFD gold, not target-instrument flow",
            })
        elif instrument_relation == "CROSS_MARKET_SPOT_PROXY":
            votes.append({
                "domain": "cross_market_spot_flow",
                "direction": micro_direction,
                "weight": 1,
                "horizon": "very_short_term",
                "evidence": "Classified spot-gold proxy flow; basis and venue differences remain",
            })

    journey = psychology.get("price_journey") or {}
    m15_journey = (journey.get("timeframes") or {}).get("m15") or {}
    price_direction = _direction(m15_journey.get("direction"))
    # Price journey is correlated with structural price evidence. Keep it visible
    # as corroboration, but never count it as a second independent directional vote.
    if price_direction != "UNKNOWN":
        if structural == "UNKNOWN":
            votes.append({
                "domain": "price_journey",
                "direction": price_direction,
                "weight": 2,
                "horizon": "intraday",
                "evidence": "M15 realized price path; fallback when structural classification is unavailable",
            })
        else:
            votes.append({
                "domain": "price_journey_corroboration",
                "direction": price_direction,
                "weight": 0,
                "horizon": "intraday",
                "evidence": "Correlated M15 price-path corroboration; excluded from independent vote totals",
                "correlated_with": "price_structure",
            })

    weighted = {
        side: sum(vote["weight"] for vote in votes if vote["direction"] == side)
        for side in ("BULLISH", "BEARISH")
    }
    available_domains = len({
        "price_structure" if vote["domain"] == "price_journey_corroboration" else vote["domain"]
        for vote in votes if vote["weight"] > 0
    })
    if weighted["BULLISH"] > weighted["BEARISH"]:
        expectation = "BULLISH"
    elif weighted["BEARISH"] > weighted["BULLISH"]:
        expectation = "BEARISH"
    else:
        expectation = "MIXED" if votes else "UNCONFIRMED"
    directional_total = sum(weighted.values())
    alignment = (
        max(weighted.values()) / directional_total
        if directional_total else None
    )
    if available_domains >= 3 and alignment is not None and alignment >= 0.75:
        confidence = "STRONG_ALIGNMENT"
    elif available_domains >= 2 and alignment is not None and alignment >= 0.65:
        confidence = "MODERATE_ALIGNMENT"
    elif votes:
        confidence = "LOW_ALIGNMENT"
    else:
        confidence = "INSUFFICIENT_EVIDENCE"

    gamma = market_state.get("gamma") or raw.get("gex") or {}
    totals = raw.get("totals") or {}
    net_gex = _n(gamma.get("net_gex"))
    oi_change = None
    for key in ("oi_change_total", "open_interest_change_total", "oi_delta_total"):
        oi_change = _n(totals.get(key))
        if oi_change is not None:
            break
    if oi_change is None:
        for key in ("oi_change_total", "open_interest_change_total", "oi_delta_total"):
            oi_change = _n(raw.get(key))
            if oi_change is not None:
                break

    if oi_change is None:
        oi_change_state = "UNKNOWN"
    elif oi_change > 0:
        oi_change_state = "OPEN_INTEREST_EXPANSION"
    elif oi_change < 0:
        oi_change_state = "OPEN_INTEREST_CONTRACTION"
    else:
        oi_change_state = "UNCHANGED"

    if net_gex is None:
        gex_state = "UNKNOWN"
    elif net_gex > 0:
        gex_state = "POSITIVE_NET_GEX_ESTIMATE"
    elif net_gex < 0:
        gex_state = "NEGATIVE_NET_GEX_ESTIMATE"
    else:
        gex_state = "NEAR_ZERO_NET_GEX_ESTIMATE"

    current_price = _n(parsed.get("cfd_price")) or _n(parsed.get("future_price"))
    walls = {}
    for key in ("call_wall", "put_wall", "gamma_flip"):
        level = _n(gamma.get(key))
        walls[key] = {
            "level": level,
            "distance_from_price": round(level - current_price, 5)
            if level is not None and current_price is not None else None,
        }

    cot = raw.get("cot_state") or raw.get("cot") or {}
    cot_context = {
        "status": cot.get("status", "UNAVAILABLE"),
        "as_of": cot.get("as_of") or cot.get("report_date"),
        "managed_money_net": cot.get("managed_money_net"),
        "managed_money_net_change": cot.get("managed_money_net_change"),
        "note": "COT is weekly, based on Tuesday positions and normally released Friday; use as slow positioning context, not intraday flow.",
    }

    wall_events = psychology.get("fresh_wall_events")
    if wall_events is None:
        wall_events = [
            row for row in (psychology.get("wall_events") or [])
            if isinstance(row, dict) and row.get("fresh_for_intraday") is True
        ]
    last_wall_event = wall_events[-1] if wall_events else None
    psychology_context = {
        "observed_state": psychology.get("state", "UNKNOWN"),
        "last_wall_reaction": last_wall_event.get("reaction") if isinstance(last_wall_event, dict) else None,
        "squeeze_state": (psychology.get("squeeze") or {}).get("status", "UNKNOWN"),
        "interpretation_limit": "These are observable price reactions and hypotheses, not proof of retail, dealer or institutional intent.",
    }

    try:
        now = datetime.fromisoformat(str(parsed.get("observed_at") or parsed.get("retrieved_at")).replace("Z", "+00:00"))
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc)
    except (TypeError, ValueError):
        now = datetime.now(timezone.utc)

    return {
        "version": "evidence-fusion-v1",
        "expectation": expectation,
        "confidence": confidence,
        "alignment_ratio": round(alignment, 3) if alignment is not None else None,
        "available_directional_domains": available_domains,
        "correlation_note": "Structure and realized price path are related evidence, not statistically independent observations.",
        "weighted_votes": weighted,
        "directional_evidence": votes,
        "oi_context": {
            "status": "AVAILABLE" if net_gex is not None or oi_change is not None else "UNKNOWN",
            "oi_change_state": oi_change_state,
            "oi_change_total": oi_change,
            "net_gex_estimate": net_gex,
            "gex_state": gex_state,
            "walls": walls,
            "directional_vote": "NONE",
            "limitations": [
                "Open interest is outstanding contracts, not signed buyer/seller flow.",
                "A change in OI does not identify whether new positions are bullish or bearish.",
                "GEX sign is model/convention dependent and does not reveal the dealer's actual inventory.",
                "Call/put walls are concentrations, not guaranteed support, resistance or price targets.",
            ],
        },
        "large_participant_context": {
            "cftc_cot": cot_context,
            "intraday_institutional_flow": "UNOBSERVED unless exchange trade/order-book data is explicitly supplied",
        },
        "macro_context": {
            "status": macro_state.get("status", "UNKNOWN"),
            "regime": macro_label if macro_bias_eligible and macro_direction != "UNKNOWN" else "UNKNOWN",
            "source_label": macro_label or "UNKNOWN",
            "bias_eligible": macro_bias_eligible,
            "exclusion_reason": macro_exclusion_reason,
            "as_of": macro_state.get("as_of"),
            "data_quality": macro_state.get("data_quality") or {},
            "real_yield": (macro_state.get("series") or {}).get("real_10y") or {},
            "usd": (macro_state.get("series") or {}).get("broad_usd") or {},
            "role": "Slow explanatory context; require fresh aligned source observations and observed gold-price response before assigning a short-term effect.",
        },
        "microstructure": micro,
        "microeconomics": gold_economics,
        "gold_market_economics": gold_economics,
        "market_psychology": psychology_context,
        "event_risk": _event_risk(parsed, now),
        "method": "Evidence fusion; OI is contextual only; no probability claim and no hidden participant-intent inference.",
    }
