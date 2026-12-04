"""Point-in-time historical comparison selector."""
from __future__ import annotations
from typing import Any
from .market_snapshot import num,ts

def _price(x): return num(x.get("future_price")) if isinstance(x,dict) else None
def _candidate(label, when, price, current, priority):
    if price is None or current is None: return None
    return {"label":label,"baseline_time":when,"price_change":round(current-price,5),
            "price_change_pct":round((current-price)/price*100,4) if price else None,
            "priority":priority}

def choose_comparisons(parsed:dict[str,Any], history:dict[str,Any])->dict[str,Any]:
    current=_price(parsed)
    candidates=[]
    h=history.get("hour_ago") or {}
    if h: candidates.append(_candidate("H-1",h.get("captured_at"),_price(h),current,100))
    h2=history.get("two_hours_ago") or {}
    if h2: candidates.append(_candidate("H-2",h2.get("captured_at"),_price(h2),current,70))
    today=history.get("today") or {}
    if today.get("count"): candidates.append(_candidate("SESSION_OPEN",today.get("first_snapshot_time"),num(today.get("future_price_open")),current,95))
    y=history.get("yesterday") or {}
    if y.get("count"): candidates.append(_candidate("PREVIOUS_SESSION",y.get("latest_snapshot_time"),num(y.get("future_price_last")),current,85))
    valid=[x for x in candidates if x]
    valid.sort(key=lambda x:(x["priority"],abs(x["price_change_pct"] or 0)),reverse=True)
    return {"version":"historical-compare-v1","selected":valid[:4],"available":[x["label"] for x in valid],
            "rule":"prefer point-in-time anchors with valid price; priority changes by context, never fabricate missing history."}
