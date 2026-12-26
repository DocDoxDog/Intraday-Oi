"""Canonical point-in-time market snapshot utilities.

Twelve Data owns XAU/USD Spot and OHLC. QuikStrike strike levels remain
in their native options coordinate unless a validated same-basis mapping exists.
"""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
from typing import Any

ICT=timezone(timedelta(hours=7))
VERSION="market-snapshot-v2"

def num(v: Any)->float|None:
    if isinstance(v,bool) or v in (None,""): return None
    try: return float(v)
    except (TypeError,ValueError): return None

def ts(v: Any)->datetime|None:
    if not v: return None
    try:
        d=datetime.fromisoformat(str(v).replace("Z","+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (TypeError,ValueError): return None

def session_clock(observed_at: Any)->dict[str,Any]:
    d=ts(observed_at) or datetime.now(timezone.utc)
    x=d.astimezone(ICT); h=x.hour
    if 7<=h<13: session="ASIA"
    elif 13<=h<19: session="LONDON"
    elif 19<=h<24: session="NEW_YORK"
    else: session="ROLLOVER"
    return {
        "version":"session-clock-v1","timezone":"Asia/Bangkok",
        "session":session,"date":x.strftime("%Y-%m-%d"),
        "local_time":x.isoformat(),"hour":h,
        "is_weekend":x.weekday()>=5,
    }

def build_snapshot(parsed:dict[str,Any], *, utility:dict[str,Any]|None=None)->dict[str,Any]:
    raw=parsed.get("raw_series") or {}
    state=raw.get("market_state") or {}
    delivery=parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot") or {}
    source=str(delivery.get("source") or parsed.get("price_source") or "").lower()
    price=num(delivery.get("price"))
    if price is None: price=num(parsed.get("market_price"))
    if price is None: price=num(parsed.get("spot_price"))
    timestamp=delivery.get("market_timestamp") or delivery.get("timestamp") or parsed.get("price_timestamp")
    options_reference=num(parsed.get("options_reference_price"))
    if options_reference is None: options_reference=num(parsed.get("future_price"))
    conversion=parsed.get("price_conversion") or {}
    basis_aligned=conversion.get("basis_aligned") is True
    basis=num(parsed.get("basis_diff")) if basis_aligned else None
    observed=parsed.get("observed_at") or parsed.get("retrieved_at")
    return {
        "version":VERSION,
        "as_of":timestamp or observed,
        "coordinate":{
            "source":"TWELVE_DATA" if source in {"twelve_data","twelvedata"} else "UNAVAILABLE",
            "customer":"XAU/USD_SPOT",
            "market_price":price,
            "spot":price,
            "cfd":price,  # compatibility alias for the same canonical spot value
            "options_reference":options_reference,
            "basis":basis,
            "basis_aligned":basis_aligned,
            "formula":"NO_CROSS_PROVIDER_CONVERSION",
            "scope":"SINGLE_TWELVE_DATA_SNAPSHOT",
            "timestamp":timestamp,
            "quality_status":delivery.get("quality_status") or (parsed.get("price_source_status") or {}).get("status") or "UNKNOWN",
        },
        "volatility":state.get("volatility") or {"iv":num(parsed.get("vol"))},
        "gamma":state.get("gamma") or raw.get("gex") or {},
        "flow":state.get("flow") or {},
        "levels":state.get("levels") or {},
        "regime":state.get("regime") or {},
        "liquidity":state.get("liquidity") or {},
        "news":state.get("news") or parsed.get("news_context") or [],
        "time_series":raw.get("time_series") or {},
        "macro":raw.get("macro_state") or {},
        "utility":utility or {},
    }

def futures_to_cfd(level:Any, snapshot:dict[str,Any])->float|None:
    coordinate=snapshot.get("coordinate") or {}
    x=num(level); b=num(coordinate.get("basis"))
    return round(x-b,5) if coordinate.get("basis_aligned") is True and x is not None and b is not None else None

def cfd_to_futures(level:Any, snapshot:dict[str,Any])->float|None:
    coordinate=snapshot.get("coordinate") or {}
    x=num(level); b=num(coordinate.get("basis"))
    return round(x+b,5) if coordinate.get("basis_aligned") is True and x is not None and b is not None else None
