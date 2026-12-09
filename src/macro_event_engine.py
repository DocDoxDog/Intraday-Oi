"""Point-in-time macro/news normalization.

Actual/Forecast/Previous are accepted only when supplied by the source. No
numeric release values are inferred. Surprise and transmission are derived
deterministically from validated source values.
"""
from __future__ import annotations
from typing import Any

def _n(v: Any) -> float | None:
    try: return None if v in (None,"") else float(v)
    except (TypeError,ValueError): return None

def normalize_release(event: dict[str,Any], *, as_of: str | None=None) -> dict[str,Any]:
    actual=_n(event.get("actual")); forecast=_n(event.get("forecast")); previous=_n(event.get("previous"))
    status="VALID" if actual is not None else "PENDING"
    out={"event_id":event.get("id") or event.get("event_id"),
         "name":event.get("name") or event.get("title"),
         "release_time":event.get("release_time") or event.get("observed_at"),
         "actual":actual,"forecast":forecast,"previous":previous,
         "status":status,"evidence_refs":event.get("evidence_refs") or []}
    if actual is not None and forecast is not None:
        out["surprise_raw"]=round(actual-forecast,8)
        out["surprise_direction"]="ABOVE_FORECAST" if actual>forecast else "BELOW_FORECAST" if actual<forecast else "AT_FORECAST"
    else:
        out["surprise_raw"]=None; out["surprise_direction"]="UNKNOWN"
    return out

def _economic_event_kind(name: str) -> str:
    """Classify the release before applying surprise direction.

    The sign of an economic surprise is indicator-specific:
    stronger payrolls can be hawkish, while higher unemployment/jobless claims
    are generally dovish. Never collapse both into one generic labor rule.
    """
    text = str(name or "").strip().lower()
    if any(k in text for k in ("nonfarm", "non-farm", "nfp", "payroll", "average hourly earnings", "hourly earnings")):
        return "LABOR_STRENGTH"
    if any(k in text for k in ("jobless claims", "initial claims", "continuing claims", "unemployment rate", "unemployment")):
        return "LABOR_WEAKNESS"
    if any(k in text for k in ("cpi", "consumer price", "ppi", "producer price", "pce", "inflation", "core price")):
        return "INFLATION"
    if any(k in text for k in ("fomc", "federal reserve", "rate decision", "interest rate decision")):
        return "FED"
    if any(k in text for k in ("retail sales", "consumer spending", "gdp", "ism", "pmi")):
        return "GROWTH"
    return "GENERIC"


def gold_transmission(release: dict[str,Any]) -> dict[str,Any]:
    """Map a verified surprise to a *hypothesized* gold channel.

    This function never asserts that gold actually moved because of the release;
    the observed market response must come from the price/IV/reaction layer.
    """
    name = str(release.get("name") or "")
    surprise = str(release.get("surprise_direction") or "UNKNOWN").upper()
    if surprise == "UNKNOWN":
        return {
            "stance": "UNKNOWN",
            "event_kind": _economic_event_kind(name),
            "chain": [],
            "market_response": "UNKNOWN",
        }

    kind = _economic_event_kind(name)
    positive = {
        "LABOR_STRENGTH": "GOLD_NEGATIVE_IF_ABOVE_FORECAST",
        "LABOR_WEAKNESS": "GOLD_POSITIVE_IF_ABOVE_FORECAST",
        "INFLATION": "GOLD_NEGATIVE_IF_ABOVE_FORECAST",
        "GROWTH": "GOLD_NEGATIVE_IF_ABOVE_FORECAST",
    }.get(kind)

    if positive is not None:
        if surprise == "AT_FORECAST":
            stance = "NEUTRAL"
        elif surprise == "ABOVE_FORECAST":
            stance = positive
        elif surprise == "BELOW_FORECAST":
            stance = (
                "GOLD_POSITIVE_IF_BELOW_FORECAST"
                if positive == "GOLD_NEGATIVE_IF_ABOVE_FORECAST"
                else "GOLD_NEGATIVE_IF_BELOW_FORECAST"
            )
        else:
            stance = "UNKNOWN"
        return {
            "stance": stance,
            "event_kind": kind,
            "chain": ["macro surprise", "Fed expectations", "US yields / USD", "Gold"],
            "market_response": "OBSERVE_PRICE_RESPONSE",
        }

    # A policy decision is not safely reducible to actual-vs-forecast alone:
    # the statement/dot plot/guidance can dominate the numeric rate.
    if kind == "FED":
        return {
            "stance": "UNKNOWN",
            "event_kind": kind,
            "chain": ["Fed decision/guidance", "US yields / USD", "Gold"],
            "market_response": "OBSERVE_POLICY_AND_PRICE_RESPONSE",
        }

    return {
        "stance": "UNKNOWN",
        "event_kind": kind,
        "chain": ["macro release", "cross-asset response", "Gold"],
        "market_response": "OBSERVE_PRICE_RESPONSE",
    }
