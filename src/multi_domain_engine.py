"""Deterministic multi-domain market intelligence and trade-plan ranking."""
from __future__ import annotations

from src.evidence_fusion import build_evidence_fusion
from src.gold_economics import build_gold_market_economics_context
from src.order_flow import build_order_flow_context
from datetime import datetime, timezone
from math import sqrt
import re
from statistics import mean, pstdev
from typing import Any

def _n(v: Any):
    try:
        return None if v is None or v == "" or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None

def _ohlcv(parsed, tf):
    return list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(tf)) or [])

def _z(xs, x):
    if x is None or len(xs) < 20: return None
    s=pstdev(xs)
    return round((x-mean(xs))/s,4) if s else None

def build_quant_evidence(parsed):
    out={"status":"UNKNOWN","timeframes":{}}
    canonical_quant = (((parsed.get("raw_series") or {}).get("market_state") or {}).get("quant_metrics") or {})
    out["options_surface"] = canonical_quant.get("options_surface") or {}
    for tf in ("m5","m15","m30","h1","h4","d1"):
        bars=_ohlcv(parsed,tf); closes=[_n(x.get("close")) for x in bars]; closes=[x for x in closes if x is not None]
        if len(closes)<20: continue
        rs=[closes[i]/closes[i-1]-1 for i in range(1,len(closes)) if closes[i-1]]
        trs=[]
        for i in range(max(1,len(bars)-100),len(bars)):
            c,p=bars[i],bars[i-1]
            trs.append(max(c["high"]-c["low"],abs(c["high"]-p["close"]),abs(c["low"]-p["close"])))
        atr=mean(trs[-14:]) if len(trs)>=14 else None
        out["timeframes"][tf]={
            "return_20": round(closes[-1]/closes[-21]-1,6) if len(closes)>=21 else None,
            "return_zscore": _z(rs[-100:],rs[-1] if rs else None),
            "realized_vol_proxy": round(sqrt(mean([x*x for x in rs[-20:]]))*sqrt(252),6) if len(rs)>=20 else None,
            "atr14": round(atr,5) if atr is not None else None,
            "atr_percentile": round(sum(x<=atr for x in trs[-100:])/min(100,len(trs))*100,2) if atr is not None else None,
        }
    out["status"]="AVAILABLE" if out["timeframes"] else "UNKNOWN"
    return out

def _macro(parsed,state):
    raw=parsed.get("raw_series") or {}
    source=raw.get("macro_state") or state.get("macro") or {}
    items=parsed.get("news_context") or []
    high=[x for x in items if isinstance(x,dict) and str(x.get("relevance") or "").upper()=="HIGH"]
    channels=[]
    for x in high:
        for c in x.get("market_channels") or []:
            if c not in channels: channels.append(str(c))

    # Status is data health, not an economic regime. Read the explicit regime
    # label and require the upstream freshness/alignment gate before exposing it.
    label=str(source.get("macro_bias") or source.get("bias") or source.get("gold_bias") or "").upper()
    eligible=source.get("bias_eligible") is True
    if not eligible:
        regime="UNKNOWN"
    elif "SUPPORT" in label:
        regime="GOLD_SUPPORTIVE"
    elif "HEADWIND" in label or "BEAR" in label:
        regime="GOLD_HEADWIND"
    elif label in {"MIXED","NEUTRAL"}:
        regime=label
    else:
        regime="UNKNOWN"

    causal_events=[]
    event_payload=raw.get("news_event") or {}
    for action in event_payload.get("actions") or []:
        if not isinstance(action,dict):
            continue
        causal=action.get("macro_causality") or {}
        if not causal:
            continue
        surprise=causal.get("surprise") or {}
        policy=causal.get("policy") or {}
        gold=causal.get("gold") or {}
        reaction=causal.get("market_reaction") or {}
        causal_events.append({
            "headline":action.get("headline"),
            "event_time":action.get("event_time"),
            "event_kind":causal.get("event_kind"),
            "surprise_direction":surprise.get("direction"),
            "surprise_strength":surprise.get("strength"),
            "policy_bias":policy.get("bias"),
            "gold_fundamental_bias":gold.get("fundamental_bias"),
            "post_5m_direction":reaction.get("post_5m_direction"),
            "post_30m_return":reaction.get("post_30m_return"),
            "reversal_risk":reaction.get("reversal_risk"),
        })

    return {
        "status":source.get("status","UNKNOWN"),
        "regime":regime,
        "bias_eligible":eligible,
        "as_of":source.get("as_of"),
        "data_quality":source.get("data_quality") or {},
        "core_series":{
            "real_10y":(source.get("series") or {}).get("real_10y") or {},
            "broad_usd":(source.get("series") or {}).get("broad_usd") or {},
        },
        "supporting_series":{
            name:(source.get("series") or {}).get(name) or {}
            for name in ("nominal_2y","nominal_10y","breakeven_10y","policy_rate")
        },
        "high_relevance_events":len(high),
        "channels":channels,
        "event_causality":causal_events[-5:],
        "transmission":"real yields/USD and event surprises are context; require observed gold-price response before assigning a short-term effect",
    }


def _market_structure(state):
    t=state.get("technical") or {}; events=[]
    for tf in ("d1","h4","h1","m30","m15","m5"):
        x=t.get(tf) or {}
        for k in ("bos","choch","sweep"):
            v=str(x.get(k) or "none")
            if v!="none": events.append(f"{tf}:{k}={v}")
    return {"events":events,"liquidity_events":[x for x in events if ":sweep=" in x],
            "structure_events":[x for x in events if ":bos=" in x or ":choch=" in x],
            "interpretation":"OHLC-derived market structure only; no tick-level aggressor or order-book claim"}
def _market_microstructure(state, parsed, *, now=None):
    """Summarize timestamped real trade/book observations only.

    A tick/book packet without provider provenance and a recent observation
    timestamp is retained as unavailable context, never as an active vote.
    """
    raw = parsed.get("raw_series") or {}
    source = raw.get("order_flow_source")
    if source is None:
        source = state.get("order_flow_source")

    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    clock = clock.astimezone(timezone.utc)

    source_name = None
    source_instrument = None
    target_instrument = str(
        parsed.get("product_symbol") or parsed.get("symbol") or parsed.get("cfd_symbol")
        or state.get("symbol") or ""
    ).strip() or None
    instrument_relation = "UNKNOWN"
    source_observed_at = None
    source_age_seconds = None
    freshness = "MISSING"
    availability = "NOT_PROVIDED"

    if isinstance(source, dict):
        source_name = str(source.get("source") or source.get("provider") or "").strip() or None
        source_instrument = str(source.get("instrument") or source.get("symbol") or "").strip() or None
        source_observed_at = source.get("observed_at")
        source_key = re.sub(r"[^A-Z0-9]", "", source_instrument.upper()) if source_instrument else ""
        target_key = re.sub(r"[^A-Z0-9]", "", target_instrument.upper()) if target_instrument else ""
        if not target_key:
            instrument_relation = "TARGET_INSTRUMENT_MISSING"
        elif source_key and source_key == target_key:
            instrument_relation = "DIRECT_TARGET"
        elif (
            source_key in {"GC", "MGC"}
            or re.fullmatch(r"(?:GC|MGC)(?:[FGHJKMNQUVXZ]\d{1,4}|[A-Z]{3}\d{1,4})", source_key)
        ) and target_key.startswith("XAUUSD"):
            instrument_relation = "CROSS_MARKET_GOLD_FUTURES"
        elif source_key in {"XAUUSD", "GOLD"} and target_key.startswith("XAUUSD"):
            instrument_relation = "CROSS_MARKET_SPOT_PROXY"
        else:
            instrument_relation = "INSTRUMENT_RELATION_UNMAPPED"
        if source_observed_at:
            try:
                observed_dt = datetime.fromisoformat(
                    str(source_observed_at).replace("Z", "+00:00")
                )
                if observed_dt.tzinfo is None:
                    observed_dt = observed_dt.replace(tzinfo=timezone.utc)
                observed_dt = observed_dt.astimezone(timezone.utc)
                source_age_seconds = (clock - observed_dt).total_seconds()
                if source_age_seconds < -30:
                    freshness = "FUTURE_TIMESTAMP"
                elif source_age_seconds <= 300:
                    freshness = "FRESH"
                else:
                    freshness = "STALE"
            except (TypeError, ValueError):
                freshness = "INVALID_TIMESTAMP"

        if not source_name:
            availability = "SOURCE_PROVENANCE_MISSING"
        elif not source_instrument:
            availability = "SOURCE_INSTRUMENT_MISSING"
        elif freshness != "FRESH":
            availability = f"SOURCE_{freshness}"
        elif instrument_relation == "DIRECT_TARGET":
            availability = "OBSERVED"
        elif instrument_relation in {"CROSS_MARKET_GOLD_FUTURES", "CROSS_MARKET_SPOT_PROXY"}:
            availability = "OBSERVED_CROSS_MARKET_PROXY"
        else:
            availability = instrument_relation

    usable_availability = {"OBSERVED", "OBSERVED_CROSS_MARKET_PROXY"}
    if availability in usable_availability and isinstance(source, dict):
        order_flow = build_order_flow_context(
            trades=source.get("trades") or [],
            book=source.get("book") or [],
        )
    else:
        # Do not accept an unversioned/stale aggregate object as live order flow.
        order_flow = build_order_flow_context()

    aggression = order_flow.get("aggression") or {}
    book = order_flow.get("book") or {}

    buy = _n(aggression.get("buy"))
    sell = _n(aggression.get("sell"))
    delta = _n(aggression.get("delta"))
    total = _n(aggression.get("total"))
    displacement = _n(aggression.get("price_displacement"))
    book_imbalance = _n(book.get("imbalance"))
    spread = _n(book.get("spread"))

    aggression_balance = (
        delta / total if delta is not None and total is not None and total > 0 else None
    )
    if aggression_balance is None:
        aggressor_bias = "UNKNOWN"
    elif aggression_balance > 0.05:
        aggressor_bias = "NET_AGGRESSIVE_BUYING"
    elif aggression_balance < -0.05:
        aggressor_bias = "NET_AGGRESSIVE_SELLING"
    else:
        aggressor_bias = "BALANCED"

    if book_imbalance is None:
        depth_bias = "UNKNOWN"
    elif book_imbalance > 0.05:
        depth_bias = "BID_DEPTH_HEAVY"
    elif book_imbalance < -0.05:
        depth_bias = "ASK_DEPTH_HEAVY"
    else:
        depth_bias = "BALANCED_DEPTH"

    volume_per_price_unit = (
        total / abs(displacement)
        if total is not None and total > 0 and displacement is not None and abs(displacement) > 1e-9
        else None
    )
    observed = any(x is not None for x in (
        buy, sell, delta, total, displacement, book_imbalance, spread
    ))
    return {
        "status": "AVAILABLE" if observed and availability in usable_availability else "UNKNOWN",
        "source_status": order_flow.get("status", "UNKNOWN"),
        "availability": availability,
        "source": source_name,
        "instrument": source_instrument,
        "target_instrument": target_instrument,
        "instrument_relation": instrument_relation,
        "source_fields_used": order_flow.get("source_fields_used") or [],
        "observed_at": source_observed_at,
        "age_seconds": round(source_age_seconds, 3) if source_age_seconds is not None else None,
        "freshness": freshness,
        "aggressor_flow": {
            "buy_volume": buy,
            "sell_volume": sell,
            "delta": delta,
            "total_classified_volume": total,
            "balance_ratio": round(aggression_balance, 6) if aggression_balance is not None else None,
            "classification": aggressor_bias if availability in usable_availability else "UNKNOWN",
            "trade_count": aggression.get("trade_count"),
            "unclassified_trade_count": order_flow.get("unclassified_trade_count"),
        },
        "order_book": {
            "best_bid_depth": _n(book.get("best_bid_depth")),
            "best_ask_depth": _n(book.get("best_ask_depth")),
            "imbalance": book_imbalance,
            "depth_bias": depth_bias if availability in usable_availability else "UNKNOWN",
            "spread": spread,
            "quote_state": book.get("quote_state"),
        },
        "price_impact": {
            "observed_trade_price_range": displacement,
            "volume_per_price_range_proxy": round(volume_per_price_unit, 6) if volume_per_price_unit is not None else None,
            "interpretation": "descriptive volume/range proxy only; not OFI or a calibrated market-impact coefficient",
        },
        "absorption_hypotheses": [
            x for x in (order_flow.get("hypotheses") or [])
            if isinstance(x, dict) and x.get("type") == "ABSORPTION_CANDIDATE"
        ] if availability in usable_availability else [],
        "limitations": [
            "No tick trades or order-book observations are currently supplied by the production main pipeline.",
            "OHLC structure, OI and GEX are not substitutes for aggressor trades or displayed depth.",
            "A valid provider name and observation timestamp no older than five minutes are required.",
            "Generic trade side is not treated as aggressor side without explicit aggressor_side or bid/ask quote test.",
            "No hidden dealer/customer inventory is inferred from OI.",
            "Book depth is a displayed-liquidity snapshot, not guaranteed executable liquidity.",
            "Volume/range is not OFI, economic elasticity or a calibrated price-impact estimate.",
            *(order_flow.get("limitations") or []),
        ],
    }


def _gold_market_economics(parsed):
    """Physical gold demand/supply is separate from futures positioning."""
    context=build_gold_market_economics_context(parsed)
    raw=parsed.get("raw_series") or {}
    cot=raw.get("cot_state") or raw.get("cot") or {}
    context["futures_positioning_context"]={
        "status":cot.get("status","UNAVAILABLE"),
        "as_of":cot.get("as_of") or cot.get("report_date"),
        "managed_money_net":cot.get("managed_money_net"),
        "note":"CFTC COT is leveraged futures positioning, not physical gold demand or supply.",
    }
    return context


def _oi_hypotheses(state) -> list[dict[str, Any]]:
    psychology = state.get("psychology") or {}
    intent = psychology.get("positioning_intent") or {}
    rows = [x for x in (intent.get("hypotheses") or []) if isinstance(x, dict)]
    return rows if rows else ([intent.get("strongest")] if isinstance(intent.get("strongest"), dict) else [])


def _oi_effect_for_candidate(state: dict[str, Any], side: str, entry: float | None) -> tuple[float, str | None, dict[str, Any] | None]:
    """Use both Call and Put per-strike OI effects as a moderate criterion."""
    hypotheses = [
        x for x in _oi_hypotheses(state)
        if str(x.get("side") or "").upper() in {"CALL", "PUT"} and _n(x.get("strike")) is not None
    ]
    if not hypotheses:
        return 0.0, None, None

    local_limit = _n((state.get("market_map") or {}).get("local_trade_max_distance"))
    if local_limit is None:
        local_limit = 20.0
    local_limit = max(10.0, min(35.0, local_limit))

    near = []
    if entry is not None:
        near = [x for x in hypotheses if abs((_n(x.get("strike")) or 0.0) - entry) <= local_limit]
    near_match = bool(near)
    pool = near or hypotheses
    item = sorted(
        pool,
        key=lambda x: (
            -float(x.get("confidence_score") or 0),
            abs((_n(x.get("strike")) or 0.0) - entry) if entry is not None else 1e9,
        ),
    )[0]

    option_side = str(item.get("side") or "").upper()
    label = str(item.get("hypothesis") or "")
    delta = _n(item.get("delta_oi")) or 0.0
    trade_side = "LONG" if str(side).upper().startswith("LONG") else "SHORT"

    supportive = {
        "LONG": {
            "CALL_POSITIONING_VALIDATED",
            "UPSIDE_DEMAND_OR_HEDGE",
            "PUT_SUPPORT_OR_HEDGE",
        },
        "SHORT": {
            "PUT_POSITIONING_VALIDATED",
            "DOWNSIDE_DEMAND_OR_HEDGE",
            "CALL_SUPPLY_OR_OVERHEAD_HEDGE",
            "CALL_BREAKOUT_TRAP_OR_SUPPLY",
        },
    }
    conflicting = {
        "LONG": {
            "CALL_BREAKOUT_TRAP_OR_SUPPLY",
            "CALL_SUPPLY_OR_OVERHEAD_HEDGE",
            "PUT_BREAKDOWN_TRAP_OR_SUPPORT",
            "PUT_POSITIONING_VALIDATED",
            "DOWNSIDE_DEMAND_OR_HEDGE",
        },
        "SHORT": {
            "PUT_BREAKDOWN_TRAP_OR_SUPPORT",
            "PUT_SUPPORT_OR_HEDGE",
            "CALL_BREAKOUT_TRAP_OR_SUPPLY",
            "UPSIDE_DEMAND_OR_HEDGE",
            "CALL_POSITIONING_VALIDATED",
        },
    }

    if label in supportive[trade_side] and label not in conflicting[trade_side]:
        score = 5.0 if near_match else 1.5
        reason = f"OI {option_side} ที่ {(_n(item.get('strike')) or 0):,.2f} สนับสนุนฝั่งนี้" + (
            " (อยู่ใกล้ trigger)" if near_match else " (อยู่ไกล trigger ใช้เป็นบริบท)"
        )
    elif label in conflicting[trade_side]:
        score = -5.0 if near_match else -1.5
        reason = f"OI {option_side} ที่ {(_n(item.get('strike')) or 0):,.2f} กำลังกด/ขวางฝั่งนี้" + (
            " (อยู่ใกล้ trigger)" if near_match else " (อยู่ไกล trigger ใช้เป็นบริบท)"
        )
    elif label.endswith("RISK_REDUCTION"):
        score = 1.0
        reason = f"OI {option_side} ที่ {(_n(item.get('strike')) or 0):,.2f} ลดลง เป็นการลดสถานะ ไม่ใช่กลับตัวอัตโนมัติ"
    elif delta != 0:
        score = 1.0
        reason = f"OI {option_side} ที่ {(_n(item.get('strike')) or 0):,.2f} เปลี่ยน แต่ผลยังไม่ชัด"
    else:
        score = 0.0
        reason = None

    return score, reason, item

def _psych(state):
    f=state.get("flow") or {}; g=state.get("gamma") or {}; t=state.get("technical") or {}; m=[]
    source=state.get("psychology") or {}
    if any(str((t.get(x) or {}).get("sweep") or "none")!="none" for x in ("m5","m15","h1")): m.append("liquidity_sweep")
    if _n(g.get("net_gex")) is not None and _n(g.get("net_gex"))<0: m.append("hedging_can_amplify_breaks")
    if f.get("oi_change_put") is not None or f.get("oi_change_call") is not None: m.append("positioning_activity_without_aggressor_side")
    hypotheses = _oi_hypotheses(state)
    effects = []
    for item in sorted(hypotheses, key=lambda x: float(x.get("confidence_score") or 0), reverse=True)[:6]:
        if _n(item.get("strike")) is None or _n(item.get("delta_oi")) in (None, 0):
            continue
        effects.append({
            "side": str(item.get("side") or "").upper(),
            "strike": _n(item.get("strike")),
            "delta_oi": _n(item.get("delta_oi")),
            "hypothesis": item.get("hypothesis"),
            "read": item.get("read"),
            "our_action": item.get("our_action"),
            "confidence_score": item.get("confidence_score"),
        })

    intent=source.get("positioning_intent") or {}
    squeeze=source.get("squeeze") or {}
    dealer=source.get("dealer") or {}
    wall_events=[
        row for row in (source.get("wall_events") or [])
        if isinstance(row,dict)
    ]
    fresh_wall_events=[
        row for row in (source.get("fresh_wall_events") or [])
        if isinstance(row,dict)
    ]
    # The producer's "players" field is a CALL/PUT positioning-hypothesis
    # object, not a list of participant identities. Preserve it verbatim for
    # customer-briefing compatibility and expose its two sides explicitly.
    players_payload=source.get("players") or {}
    option_side_hypotheses=[]
    if isinstance(players_payload,dict):
        for side in ("call","put"):
            hypothesis=players_payload.get(side)
            if isinstance(hypothesis,dict):
                option_side_hypotheses.append({
                    "side":side.upper(),
                    **hypothesis,
                })
    intent_hypotheses=[
        row for row in (intent.get("hypotheses") or [])
        if isinstance(row,dict)
    ]
    return {
        "status":source.get("status","UNKNOWN"),
        "state":source.get("state","UNKNOWN"),
        "observed_state":source.get("state","UNKNOWN"),
        "walls":source.get("walls") or {},
        "price_journey":source.get("price_journey") or {},
        "structure_events":source.get("structure_events") or [],
        "positioning_events":source.get("positioning_events") or [],
        "wall_events":wall_events[-12:],
        "fresh_wall_events":fresh_wall_events[-5:],
        "recent_wall_events":fresh_wall_events[-5:],
        "wall_event_freshness_m15_bars":source.get("wall_event_freshness_m15_bars", 3),
        "players":players_payload,
        "evidence_contract":source.get("evidence_contract") or {},
        "mechanisms": m,
        "squeeze":squeeze,
        "dealer":dealer,
        "squeeze_hypothesis": {
            "status":squeeze.get("status","UNKNOWN"),
            "direction":squeeze.get("direction"),
            "failure":squeeze.get("failure"),
            "confidence":squeeze.get("confidence"),
            "limitations":squeeze.get("limitations") or [],
        },
        "dealer_hedging_hypothesis": {
            "regime":dealer.get("regime","UNKNOWN"),
            "nearest_structure":dealer.get("nearest_structure"),
            "mechanism":dealer.get("mechanism"),
            "limitations":dealer.get("limitations") or [
                "Dealer inventory is not directly observed; Net GEX is an assumption-dependent proxy."
            ],
        },
        "positioning_context":source.get("positioning_context") or {},
        "positioning_intent": {
            "market_game":intent.get("market_game"),
            "strongest":intent.get("strongest"),
            "hypotheses":intent_hypotheses[:5],
            "interpretation_contract":intent.get("interpretation_contract") or {},
        },
        "option_side_hypotheses":option_side_hypotheses,
        "wall_migration":source.get("wall_migration") or {},
        "oi_effects": effects,
        "directional_vote": "NONE",
        "interpretation": "Behavioral hypotheses use observable price, wall, OI and squeeze proxies; they do not identify participant emotion, identity or intent and are not independent directional votes.",
    }

def _pattern_families(state, side):
    t=state.get("technical") or {}; m5=t.get("m5") or {}; m15=t.get("m15") or {}
    fam=[]
    sweep=str(m5.get("sweep") or "none")
    choch=str(m5.get("choch") or "none")
    bos=str(m5.get("bos") or "none")
    if (side.startswith("LONG") and "sell_side" in sweep) or (side.startswith("SHORT") and "buy_side" in sweep):
        fam += ["ICT","SMC","WYCKOFF","CRT"]
    if (side.startswith("LONG") and "bullish" in choch) or (side.startswith("SHORT") and "bearish" in choch):
        fam += ["SMC","CISD"]
    if (side.startswith("LONG") and "bullish" in bos) or (side.startswith("SHORT") and "bearish" in bos):
        fam += ["ICT","SMC","CISD","TTRADES"]
    if m5.get("fvg") or m15.get("fvg"): fam.append("ICT")
    div=m5.get("divergence") or {}
    if div.get("status")=="DETECTED": fam.append("TTRADES")
    # Conservative Elliott candidate: enough alternating swing information is
    # required; the label is never treated as a completed wave count.
    if m5.get("prior_high") is not None and m5.get("prior_low") is not None:
        fam.append("ELLIOTT_CANDIDATE")
    # MSNR is a level-reaction framework; route levels themselves are source-derived.
    fam.append("MSNR")
    return list(dict.fromkeys(fam))

def _name(route,state):
    t=state.get("technical") or {}; m5=t.get("m5") or {}; m15=t.get("m15") or {}
    r=str(route.get("route") or ""); side=str(route.get("side") or "").upper()
    fam=_pattern_families(state,side); features=[]
    if m5.get("sweep") not in (None,"none"): features.append("LIQUIDITY_SWEEP")
    if m5.get("choch") not in (None,"none"): features.append("CHoCH")
    if m5.get("bos") not in (None,"none"): features.append("BOS")
    if m5.get("fvg") or m15.get("fvg"): features.append("FVG")
    if (m5.get("divergence") or {}).get("status")=="DETECTED": features.append("DIVERGENCE")
    if r == "BUY_BREAKOUT": n="ICT/SMC Breakout-Reclaim"
    elif r == "BUY_SUPPORT": n="ICT Liquidity-Sweep Reversal" if "LIQUIDITY_SWEEP" in features else "SMC Support Reversal"
    elif r == "SELL_REJECTION": n="ICT/SMC Rejection at Liquidity"
    elif r == "SELL_BREAKDOWN": n="CRT/SMC Breakdown-Retest"
    elif r == "RANGE_MEAN_REVERSION_LONG": n="MSNR/Gamma-Band Mean Reversion Long"
    elif r == "RANGE_MEAN_REVERSION_SHORT": n="MSNR/Gamma-Band Mean Reversion Short"
    else: n="Deterministic Structural Setup"
    return n,features,fam

def _risk_ratio(side, entry, stop, tp):
    if None in (entry, stop, tp):
        return None
    risk = entry - stop if side == "LONG" else stop - entry
    reward = tp - entry if side == "LONG" else entry - tp
    if risk <= 0 or reward <= 0:
        return None
    return reward / risk


def _technical_setup_candidates(state, parsed):
    """Build additional strategy candidates from observed OHLC geometry only.

    These are independent setup hypotheses, not renamed execution routes.
    Every level must come from a stored candle, FVG boundary, or Fibonacci
    swing derived from stored OHLC. Invalid geometry is discarded.
    """
    technical = state.get("technical") or {}
    current = _n((state.get("price") or {}).get("cfd"))
    if current is None:
        return []

    out = []

    def add(route, strategy, side, entry, stop, target, evidence, families):
        e, s, t = _n(entry), _n(stop), _n(target)
        if None in (e, s, t):
            return
        if side == "LONG" and not (s < e < t):
            return
        if side == "SHORT" and not (s > e > t):
            return
        rr = _risk_ratio(side, e, s, t)
        if rr is None or rr < 1.0:
            return
        out.append({
            "route": route,
            "strategy": strategy,
            "side": side,
            "entry": e,
            "stop": s,
            "targets": [t],
            "score": 0.0,
            "evidence": list(evidence),
            "features": [],
            "strategy_families": list(families),
            "geometry_source": "OHLC_DERIVED",
            "_rr": rr,
        })

    for tf in ("m5", "m15", "m30", "h1", "h4", "d1"):
        x = technical.get(tf) or {}
        bars = _ohlcv(parsed, tf)
        if not bars:
            bars = list((state.get("ohlcv") or {}).get(tf) or [])
        if not bars:
            continue
        last = bars[-1]
        last_high, last_low = _n(last.get("high")), _n(last.get("low"))
        lookback = bars[-21:-1] if len(bars) > 21 else bars[:-1]
        prior_high = max((_n(b.get("high")) for b in lookback), default=last_high)
        prior_low = min((_n(b.get("low")) for b in lookback), default=last_low)
        swing_high = max((_n(b.get("high")) for b in bars[-50:]), default=last_high)
        swing_low = min((_n(b.get("low")) for b in bars[-50:]), default=last_low)

        sweep = str(x.get("sweep") or "none")
        if "sell_side_sweep" in sweep:
            add(
                f"LIQUIDITY_SWEEP_LONG_{tf.upper()}",
                f"ICT/SMC Liquidity Sweep Reversal ({tf.upper()})",
                "LONG", current, last_low, prior_high,
                [f"{tf.upper()} sell-side sweep", "prior swing low/high"],
                ["ICT", "SMC", "WYCKOFF", "CRT"],
            )
        elif "buy_side_sweep" in sweep:
            add(
                f"LIQUIDITY_SWEEP_SHORT_{tf.upper()}",
                f"ICT/SMC Liquidity Sweep Reversal ({tf.upper()})",
                "SHORT", current, last_high, prior_low,
                [f"{tf.upper()} buy-side sweep", "prior swing high/low"],
                ["ICT", "SMC", "WYCKOFF", "CRT"],
            )

        fvg = x.get("fvg") or {}
        fvg_side = str(fvg.get("side") or "").lower()
        fvg_low, fvg_high = _n(fvg.get("low")), _n(fvg.get("high"))
        if fvg_side == "bullish":
            add(
                f"FVG_RECLAIM_LONG_{tf.upper()}",
                f"ICT FVG Rebalance ({tf.upper()})",
                # Enter at the near edge of the observed gap; this keeps the
                # entry inside the actual FVG rather than beyond its far edge.
                "LONG", fvg_low, prior_low, prior_high,
                [f"{tf.upper()} bullish FVG", "OHLC prior range"],
                ["ICT", "SMC"],
            )
        elif fvg_side == "bearish":
            add(
                f"FVG_RECLAIM_SHORT_{tf.upper()}",
                f"ICT FVG Rebalance ({tf.upper()})",
                # Mirror the bullish geometry: use the near edge of the
                # bearish gap and retain source-derived invalidation/target.
                "SHORT", fvg_high, prior_high, prior_low,
                [f"{tf.upper()} bearish FVG", "OHLC prior range"],
                ["ICT", "SMC"],
            )

        fib = x.get("fibonacci") or {}
        # Prefer the technical engine's swing map. If unavailable, derive a
        # conservative range from stored OHLC only (never future bars).
        hi = _n(fib.get("swing_high"))
        lo = _n(fib.get("swing_low"))
        if hi is None:
            hi = swing_high
        if lo is None:
            lo = swing_low
        span = hi - lo if hi is not None and lo is not None else None
        r62_bull = _n(fib.get("retracement_62_bullish", fib.get("retracement_62")))
        r79_bull = _n(fib.get("retracement_79_bullish", fib.get("retracement_79")))
        r62_bear = _n(fib.get("retracement_62_bearish"))
        r79_bear = _n(fib.get("retracement_79_bearish"))
        if span is not None and span > 0:
            r62_bull = r62_bull if r62_bull is not None else hi - span * 0.62
            r79_bull = r79_bull if r79_bull is not None else hi - span * 0.79
            r62_bear = r62_bear if r62_bear is not None else lo + span * 0.62
            r79_bear = r79_bear if r79_bear is not None else lo + span * 0.79
        trend = str(x.get("trend") or "").lower()
        if trend == "bullish":
            add(
                f"FIB_OTE_LONG_{tf.upper()}",
                f"MSNR/ICT Fibonacci Reclaim ({tf.upper()})",
                "LONG", r79_bull or r62_bull, lo, hi,
                [f"{tf.upper()} Fibonacci OTE", "swing high/low"],
                ["ICT", "MSNR", "TTRADES"],
            )
        elif trend == "bearish":
            add(
                f"FIB_OTE_SHORT_{tf.upper()}",
                f"MSNR/ICT Fibonacci Rejection ({tf.upper()})",
                "SHORT", r79_bear or r62_bear, hi, lo,
                [f"{tf.upper()} Fibonacci OTE", "swing high/low"],
                ["ICT", "MSNR", "TTRADES"],
            )

        # BOS/CHoCH candidates are derived from confirmed OHLC swing geometry,
        # not from an LLM label. They provide genuinely different plans when
        # the four option-structure routes collapse to only one or two valid
        # execution geometries.
        bos = str(x.get("bos") or "none").lower()
        choch = str(x.get("choch") or "none").lower()
        if "bullish_bos" in bos and current >= prior_high:
            add(
                f"BOS_CONTINUATION_LONG_{tf.upper()}",
                f"SMC/ICT BOS Continuation ({tf.upper()})",
                "LONG", prior_high, last_low, swing_high,
                [f"{tf.upper()} bullish BOS", "prior swing high", "swing high"],
                ["SMC", "ICT", "CISD", "TTRADES"],
            )
        elif "bearish_bos" in bos and current <= prior_low:
            add(
                f"BOS_CONTINUATION_SHORT_{tf.upper()}",
                f"SMC/ICT BOS Continuation ({tf.upper()})",
                "SHORT", prior_low, last_high, swing_low,
                [f"{tf.upper()} bearish BOS", "prior swing low", "swing low"],
                ["SMC", "ICT", "CISD", "TTRADES"],
            )

        if "bullish_choch" in choch:
            add(
                f"CHOCH_REVERSAL_LONG_{tf.upper()}",
                f"SMC CHoCH Reversal ({tf.upper()})",
                "LONG", current, last_low, prior_high,
                [f"{tf.upper()} bullish CHoCH", "liquidity shift", "prior swing"],
                ["SMC", "CISD", "ICT"],
            )
        elif "bearish_choch" in choch:
            add(
                f"CHOCH_REVERSAL_SHORT_{tf.upper()}",
                f"SMC CHoCH Reversal ({tf.upper()})",
                "SHORT", current, last_high, prior_low,
                [f"{tf.upper()} bearish CHoCH", "liquidity shift", "prior swing"],
                ["SMC", "CISD", "ICT"],
            )

        # CRT reference-candle expansion: only emit when price has actually
        # expanded through the completed candle range. The candle itself is
        # the source of entry/invalidation; no synthetic ATR target is used.
        if last_high is not None and last_low is not None:
            if current > last_high and prior_high > current:
                add(
                    f"CRT_EXPANSION_LONG_{tf.upper()}",
                    f"CRT Range Expansion ({tf.upper()})",
                    "LONG", last_high, last_low, prior_high,
                    [f"{tf.upper()} reference-candle high", "range expansion", "prior high"],
                    ["CRT", "TTRADES"],
                )
            elif current < last_low and prior_low < current:
                add(
                    f"CRT_EXPANSION_SHORT_{tf.upper()}",
                    f"CRT Range Expansion ({tf.upper()})",
                    "SHORT", last_low, last_high, prior_low,
                    [f"{tf.upper()} reference-candle low", "range expansion", "prior low"],
                    ["CRT", "TTRADES"],
                )

    # De-duplicate exact geometry; different strategy families with identical
    # levels are not useful as separate plans.
    deduped, seen = [], set()
    for item in out:
        key = (
            item["side"],
            round(item["entry"], 5),
            round(item["stop"], 5),
            round(item["targets"][0], 5),
        )
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped


def _options_setup_candidates(state):
    """Build source-derived option-structure candidates without manufacturing levels."""
    surface = (((state.get("quant") or {}).get("options_surface")) or {})
    if surface.get("status") != "AVAILABLE":
        return []
    current = _n((state.get("price") or {}).get("cfd"))
    max_pain_futures = _n(((surface.get("max_pain") or {}).get("strike")))
    basis = _n((state.get("price") or {}).get("basis"))
    max_pain = max_pain_futures - basis if max_pain_futures is not None and basis is not None else None
    if current is None or max_pain is None or current == max_pain:
        return []
    market_map = state.get("market_map") or {}
    support = _n(market_map.get("local_action_support"))
    resistance = _n(market_map.get("local_action_resistance"))
    if support is None:
        support = _n((state.get("gamma") or {}).get("put_wall"))
    if resistance is None:
        resistance = _n((state.get("gamma") or {}).get("call_wall"))

    out = []
    if max_pain > current and support is not None and support < current:
        rr = _risk_ratio("LONG", current, support, max_pain)
        if rr is not None and rr >= 1.0:
            out.append({
                "route": "OPTIONS_MAX_PAIN_REVERSION_LONG",
                "strategy": "Options Max-Pain Reversion Long",
                "side": "LONG",
                "entry": current,
                "stop": support,
                "targets": [max_pain],
                "score": 0.0,
                "evidence": ["max pain above spot", "source-derived support invalidation"],
                "features": ["MAX_PAIN", "ATM", "ITM_OTM"],
                "strategy_families": ["MSNR", "TTRADES"],
                "_rr": rr,
            })
    elif max_pain < current and resistance is not None and resistance > current:
        rr = _risk_ratio("SHORT", current, resistance, max_pain)
        if rr is not None and rr >= 1.0:
            out.append({
                "route": "OPTIONS_MAX_PAIN_REVERSION_SHORT",
                "strategy": "Options Max-Pain Reversion Short",
                "side": "SHORT",
                "entry": current,
                "stop": resistance,
                "targets": [max_pain],
                "score": 0.0,
                "evidence": ["max pain below spot", "source-derived resistance invalidation"],
                "features": ["MAX_PAIN", "ATM", "ITM_OTM"],
                "strategy_families": ["MSNR", "TTRADES"],
                "_rr": rr,
            })
    return out


def rank_trade_candidates(state, execution, parsed=None):
    """Rank distinct, source-derived setup candidates.

    The engine can emit up to five plans. Four are structural routes from the
    deterministic execution engine; two optional range-reversion routes use
    the observed current price plus the same source-derived local boundaries.
    No synthetic price ladder is created.
    """
    t = state.get("technical") or {}
    d = state.get("decision") or {}
    structural = str(d.get("structural_bias") or "MIXED").upper()
    current = _n((state.get("price") or {}).get("cfd"))
    routes = [r for r in (execution.get("routes") or []) if isinstance(r, dict)]

    def score_route(r):
        e = _n(r.get("trigger"))
        s = _n(r.get("stop"))
        targets = [_n(x) for x in r.get("targets") or [] if _n(x) is not None]
        if e is None or s is None or not targets:
            return None
        side = str(r.get("side") or "").upper()
        score = 20.0
        reasons = []
        aligned = (
            (structural == "BULLISH" and side.startswith("LONG"))
            or (structural == "BEARISH" and side.startswith("SHORT"))
        )
        if aligned:
            score += 12; reasons.append("HTF alignment")
        elif structural in ("BULLISH", "BEARISH"):
            score -= 8; reasons.append("countertrend")

        for tf, w in (("d1", 4), ("h4", 8), ("h1", 7), ("m30", 5), ("m15", 5), ("m5", 4)):
            tr = str((t.get(tf) or {}).get("trend") or "").lower()
            if (side.startswith("LONG") and tr == "bullish") or (side.startswith("SHORT") and tr == "bearish"):
                score += w
            elif (side.startswith("LONG") and tr == "bearish") or (side.startswith("SHORT") and tr == "bullish"):
                score -= 2

        m5 = t.get("m5") or {}
        m15 = t.get("m15") or {}
        ev = f"{m5.get('choch') or ''} {m5.get('bos') or ''}"
        if (side.startswith("LONG") and "bullish" in ev) or (side.startswith("SHORT") and "bearish" in ev):
            score += 8; reasons.append("structure event")
        sw = str(m5.get("sweep") or "")
        if (side.startswith("LONG") and "sell_side" in sw) or (side.startswith("SHORT") and "buy_side" in sw):
            score += 6; reasons.append("liquidity sweep")
        dv = m5.get("divergence") or {}
        if (side.startswith("LONG") and dv.get("type") == "bullish_regular") or (side.startswith("SHORT") and dv.get("type") == "bearish_regular"):
            score += 5; reasons.append("divergence")
        if m5.get("fvg") or m15.get("fvg"):
            score += 3; reasons.append("FVG")

        oi_score, oi_reason, oi_item = _oi_effect_for_candidate(state, side, e)
        if oi_score:
            score += oi_score
        if oi_reason:
            reasons.append(oi_reason)

        surface = ((state.get("quant") or {}).get("options_surface") or {})
        if surface.get("status") == "AVAILABLE":
            mp_futures = _n(((surface.get("max_pain") or {}).get("strike")))
            basis = _n((state.get("price") or {}).get("basis"))
            mp = mp_futures - basis if mp_futures is not None and basis is not None else None
            if mp is not None and e is not None:
                if (side.startswith("LONG") and mp > e) or (side.startswith("SHORT") and mp < e):
                    score += 4; reasons.append("max pain alignment")
                elif (side.startswith("LONG") and mp < e) or (side.startswith("SHORT") and mp > e):
                    score -= 3; reasons.append("max pain conflict")
            skew = surface.get("iv_skew") or {}
            rr_skew = _n(skew.get("risk_reversal_put_minus_call"))
            if rr_skew is not None:
                if side.startswith("LONG") and rr_skew > 0:
                    score -= min(3.0, abs(rr_skew) * 0.25); reasons.append("put-IV skew headwind")
                elif side.startswith("SHORT") and rr_skew > 0:
                    score += min(3.0, abs(rr_skew) * 0.25); reasons.append("put-IV skew support")

        if (r.get("risk") or {}).get("status") == "PASS":
            score += 6; reasons.append("risk geometry")
        rr = (r.get("rr") or [None])[0]
        if isinstance(rr, (int, float)):
            score += min(8.0, max(0.0, float(rr) * 2.0))
        name, features, families = _name(r, state)
        item = {
            "route": r.get("route"),
            "strategy": name,
            "side": side,
            "entry": e,
            "stop": s,
            "targets": targets[:5],
            "score": round(score, 2),
            "evidence": reasons,
            "features": features,
            "strategy_families": families,
        }
        if oi_item:
            item["oi_effect"] = {
                "strike": _n(oi_item.get("strike")),
                "delta_oi": _n(oi_item.get("delta_oi")),
                "hypothesis": oi_item.get("hypothesis"),
                "score": oi_score,
            }
        return item

    rows = []
    for r in routes:
        item = score_route(r)
        if item:
            rows.append(item)

    # Add genuinely different OHLC-derived setup hypotheses when the four
    # canonical execution routes do not provide enough distinct geometry.
    # These remain research candidates until the normal risk/plan gate accepts
    # them; no level is manufactured.
    for candidate in _technical_setup_candidates(state, parsed):
        score = 16.0
        side = candidate["side"]
        if (structural == "BULLISH" and side == "LONG") or (structural == "BEARISH" and side == "SHORT"):
            score += 10.0
        elif structural in ("MIXED", "TRANSITION", "NEUTRAL"):
            score += 4.0
        else:
            score -= 6.0
        tf_name = candidate["route"].rsplit("_", 1)[-1].lower()
        tf_weight = {"d1": 8, "h4": 8, "h1": 7, "m30": 5, "m15": 4, "m5": 3}.get(tf_name, 2)
        score += tf_weight
        score += min(12.0, candidate["_rr"] * 2.0)
        candidate["score"] = round(score, 2)
        candidate.pop("_rr", None)
        rows.append(candidate)

    for candidate in _options_setup_candidates(state):
        score = 17.0
        side = candidate["side"]
        if (structural == "BULLISH" and side == "LONG") or (structural == "BEARISH" and side == "SHORT"):
            score += 8.0
        elif structural == "MIXED":
            score += 3.0
        else:
            score -= 5.0
        score += min(10.0, candidate["_rr"] * 2.0)
        candidate["score"] = round(score, 2)
        candidate.pop("_rr", None)
        rows.append(candidate)

    # Optional mean-reversion routes are valid only when price is actually
    # inside two source-derived local boundaries. This gives the ranking engine
    # a fifth distinct setup class without inventing levels.
    if current is not None:
        upper = _n((state.get("market_map") or {}).get("local_action_resistance"))
        lower = _n((state.get("market_map") or {}).get("local_action_support"))
        if upper is not None and lower is not None and lower < current < upper:
            band = upper - lower
            if band > 0:
                for side in ("LONG", "SHORT"):
                    if side == "LONG":
                        entry, stop, tp = current, lower, upper
                    else:
                        entry, stop, tp = current, upper, lower
                    rr = _risk_ratio(side, entry, stop, tp)
                    if rr is None or rr < 1.0:
                        continue
                    score = 18.0
                    reasons = ["inside local structural band", "source-derived band target"]
                    if structural == "MIXED":
                        score += 8
                    elif (structural == "BULLISH" and side == "LONG") or (structural == "BEARISH" and side == "SHORT"):
                        score += 4
                    else:
                        score -= 8
                    # Negative gamma is a direct penalty for mean reversion:
                    # it increases the chance that a boundary break extends.
                    gex = _n(((state.get("gamma") or {}).get("net_gex")))
                    if gex is not None and gex < 0:
                        score -= 5; reasons.append("negative gamma penalty")
                    route = f"RANGE_MEAN_REVERSION_{side}"
                    rows.append({
                        "route": route,
                        "strategy": "MSNR/Gamma-Band Mean Reversion " + ("Long" if side == "LONG" else "Short"),
                        "side": side,
                        "entry": entry,
                        "stop": stop,
                        "targets": [tp],
                        "score": round(score, 2),
                        "evidence": reasons,
                        "features": ["RANGE", "MEAN_REVERSION"],
                        "strategy_families": ["MSNR", "TTRADES"],
                    })

    rows.sort(key=lambda x: (x["score"], len(x["targets"])), reverse=True)
    selected = []
    seen = set()
    for x in rows:
        # Strategy labels are not distinct setups. Collapse candidates with the
        # same side, entry, invalidation and first objective even when they came
        # from different frameworks/timeframes.
        first_target = (x.get("targets") or [None])[0]
        key = (
            x["side"],
            round(float(x["entry"]), 5),
            round(float(x["stop"]), 5),
            round(float(first_target), 5) if first_target is not None else None,
        )
        if key in seen:
            continue
        seen.add(key)
        x["rank"] = len(selected) + 1
        selected.append(x)
        if len(selected) == 5:
            break
    return selected

def build_multi_domain_context(parsed,state,execution):
    quant=build_quant_evidence(parsed)
    macro=_macro(parsed,state)
    market_structure=_market_structure(state)
    microstructure=_market_microstructure(state,parsed)
    microeconomics=_gold_market_economics(parsed)
    psychology=_psych(state)
    candidates=rank_trade_candidates(state,execution,parsed)
    fusion=build_evidence_fusion(parsed,state,{
        "macro":macro,
        "microstructure":microstructure,
        "microeconomics":microeconomics,
        "gold_market_economics":microeconomics,
        "psychology":psychology,
    })
    state["evidence_fusion"] = fusion
    # Keep domains semantically separate: chart structure != order-book flow;
    # physical gold economics != leveraged futures positioning.
    state["quant"] = quant
    state["macro"] = macro
    state["market_structure"] = market_structure
    state["microstructure"] = microstructure
    state["microeconomics"] = microeconomics
    state["psychology"] = psychology
    conflicts=[]
    structural=str((state.get("decision") or {}).get("structural_bias") or "MIXED").upper()
    for x in candidates:
        if structural=="BULLISH" and x["side"].startswith("SHORT"): conflicts.append("countertrend:"+str(x["route"]))
        if structural=="BEARISH" and x["side"].startswith("LONG"): conflicts.append("countertrend:"+str(x["route"]))
    return {
        "version":"multi-domain-v4",
        "macro":macro,
        "market_structure":market_structure,
        "microstructure":microstructure,
        "market_microstructure":microstructure,
        "microeconomics":microeconomics,
        "gold_market_economics":microeconomics,
        "evidence_fusion":fusion,
        "psychology":psychology,
        "quant":quant,
        "strategy_candidates":candidates,
        "conflicts":conflicts,
        "method":"evidence-first deterministic ranking; score is not probability",
    }
