"""Canonical point-in-time market snapshot utilities.

One coordinate system for every customer-facing artifact:
Futures is the source coordinate for option strikes; CFD is the customer
coordinate. Basis is locked only for the lifetime of one snapshot.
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
    future=num(parsed.get("future_price")); cfd=num(parsed.get("cfd_price"))
    basis=num(parsed.get("basis_diff"))
    if basis is None and future is not None and cfd is not None: basis=future-cfd
    observed=parsed.get("observed_at") or parsed.get("retrieved_at")
    return {
        "version":VERSION,
        "as_of":observed,
        "coordinate":{
            "source":"FUTURES",
            "customer":"CFD",
            "futures":future,"cfd":cfd,
            "basis":basis,
            "formula":"CFD = Futures - Basis",
            "scope":"SAME_SNAPSHOT",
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
    x=num(level); b=num(((snapshot.get("coordinate") or {}).get("basis")))
    return round(x-b,5) if x is not None and b is not None else None

def cfd_to_futures(level:Any, snapshot:dict[str,Any])->float|None:
    x=num(level); b=num(((snapshot.get("coordinate") or {}).get("basis")))
    return round(x+b,5) if x is not None and b is not None else None
