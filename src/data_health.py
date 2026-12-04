"""Data-health utility: freshness, completeness and provenance."""
from __future__ import annotations
from datetime import datetime,timezone
from typing import Any
from .market_snapshot import num,ts

def build_data_health(parsed:dict[str,Any], history:dict[str,Any]|None=None)->dict[str,Any]:
    now=ts(parsed.get("observed_at") or parsed.get("retrieved_at")) or datetime.now(timezone.utc)
    raw=parsed.get("raw_series") or {}
    checks=[]
    def add(name,ok,source,observed=None,detail=None):
        age=None; d=ts(observed)
        if d: age=max(0,(now-d).total_seconds())
        checks.append({"name":name,"status":"LIVE" if ok and (age is None or age<=900) else "STALE" if ok else "MISSING",
                       "source":source,"age_seconds":age,"detail":detail})
    add("CFD",num(parsed.get("cfd_price")) is not None,"TwelveData",parsed.get("observed_at"))
    add("FUTURES",num(parsed.get("future_price")) is not None,"QuikStrike",parsed.get("observed_at"))
    add("BASIS",num(parsed.get("basis_diff")) is not None,"derived",parsed.get("observed_at"))
    add("OHLC",bool((parsed.get("technical_context") or {}).get("ohlcv")),"TwelveData",parsed.get("observed_at"))
    add("OI",bool((raw.get("totals") or {})),"QuikStrike",parsed.get("observed_at"))
    add("GEX",bool((raw.get("gex") or {}).get("rows")),"QuikStrike",parsed.get("observed_at"))
    add("IV",num(parsed.get("vol")) is not None,"QuikStrike",parsed.get("observed_at"))
    add("NEWS",bool(parsed.get("news_context") or raw.get("news_event")),"news providers",parsed.get("observed_at"))
    tsx=raw.get("time_series") or {}
    add("TIME_SERIES",tsx.get("status","OK")!="ERROR","time_series",tsx.get("as_of") or parsed.get("observed_at"))
    statuses=[x["status"] for x in checks]
    overall="DEGRADED" if "STALE" in statuses or "MISSING" in statuses else "HEALTHY"
    return {"version":"data-health-v1","overall":overall,"checks":checks,
            "missing":[x["name"] for x in checks if x["status"]=="MISSING"],
            "stale":[x["name"] for x in checks if x["status"]=="STALE"],
            "fail_closed":not all(x["status"]=="LIVE" for x in checks[:3])}
