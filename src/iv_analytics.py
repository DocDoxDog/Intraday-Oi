"""Deterministic IV/realized-volatility utility."""
from __future__ import annotations
from math import log,sqrt
from typing import Any
from .market_snapshot import num
from .volatility_conventions import annualized_realized_vol_pct

def _returns(closes):
    out=[]
    for a,b in zip(closes,closes[1:]):
        try:
            if a>0 and b>0: out.append(log(b/a))
        except TypeError: pass
    return out

def build_iv_analytics(parsed:dict[str,Any], time_series:dict[str,Any]|None=None)->dict[str,Any]:
    raw=parsed.get("raw_series") or {}
    state=raw.get("market_state") or {}
    vol=state.get("volatility") or {}
    iv=num(parsed.get("vol"))
    previous=(raw.get("history_comparison") or {}).get("H-1") or {}
    iv_delta=num(vol.get("iv_change_1h"))
    term=vol.get("iv_term_structure") or []
    skew=num(vol.get("skew"))
    closes=[]
    technical=parsed.get("technical_context") or {}
    for row in (((technical.get("ohlcv") or {}).get("m15")) or [])[-97:]:
        c=num(row.get("close"))
        if c is not None: closes.append(c)
    ret=_returns(closes)
    rv=annualized_realized_vol_pct(ret)
    ratio=iv/rv if iv is not None and rv and rv>0 else None
    return {
        "version":"iv-analytics-v1","iv":iv,"iv_change_1h":iv_delta,
        "skew_put_minus_call":skew,"term_structure":term,
        "realized_vol_proxy_pct":rv,
        "iv_to_rv_ratio":ratio,
        "state":("IV_PREMIUM" if ratio and ratio>1.15 else "IV_DISCOUNT" if ratio and ratio<0.85 else "BALANCED") if ratio else "UNKNOWN",
        "interpretation":"IV premium can indicate event/hedging demand; it is not directional by itself.",
    }
