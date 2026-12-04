"""Unified liquidity map utility."""
from __future__ import annotations
from typing import Any
from .market_snapshot import num,futures_to_cfd

def build_liquidity_map(parsed:dict[str,Any], snapshot:dict[str,Any]|None=None)->dict[str,Any]:
    raw=parsed.get("raw_series") or {}; technical=parsed.get("technical_context") or {}
    current=num(parsed.get("cfd_price")); out=[]
    levels=(((raw.get("market_state") or {}).get("levels")) or {})
    for name,key,kind in [
        ("Call Wall","resistance_main","CALL_WALL"),("Put Wall","support_main","PUT_WALL"),
        ("Next Call Wall","gamma_wall_up_next","GAMMA_NODE"),("Next Put Wall","gamma_wall_down_next","GAMMA_NODE")]:
        v=num(levels.get(key))
        if v is not None: out.append({"level":v,"type":kind,"label":name,"distance":round(v-current,5) if current is not None else None})
    for tf in ("h1","m15","m5"):
        c=((technical.get("timeframes") or {}).get(tf) or {})
        for key,label in (("vwap","VWAP"),("fvg","FVG"),("sweep","SWEEP")):
            value=c.get(key)
            if isinstance(value,(int,float)): out.append({"level":float(value),"type":label,"label":f"{tf.upper()} {label}"})
    out.sort(key=lambda x:abs(x.get("distance") or 0))
    above=[x for x in out if current is not None and x["level"]>current]
    below=[x for x in out if current is not None and x["level"]<current]
    return {"version":"liquidity-map-v1","current_cfd":current,"nodes":out[:20],
            "above":above[:8],"below":below[:8],
            "nearest_above":above[0] if above else None,"nearest_below":below[0] if below else None}
