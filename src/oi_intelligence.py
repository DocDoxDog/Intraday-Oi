"""Deterministic OI exposure, flow hypotheses and migration analysis."""
from __future__ import annotations
from typing import Any
from datetime import datetime
def _f(v:Any,d=None):
    try:return float(v)
    except (TypeError,ValueError):return d

def _epoch(value):
    if value in (None, ""):
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        return stamp.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None
def classify_flow(row, price_change=None, iv_change=None):
    """Describe observed OI/price co-movement without guessing who opened what.

    OI is unsigned: each contract has both a long and a short. Price direction
    plus OI change cannot identify whether the opening side was buyer- or
    seller-initiated, nor whether the dealer was long or short gamma.
    """
    dc = _f(row.get("oi_delta_call"))
    dp = _f(row.get("oi_delta_put"))
    price = _f(price_change)
    iv = _f(iv_change)
    evidence = []
    if dc is not None:
        evidence.append("call_oi_increase" if dc > 0 else "call_oi_decrease" if dc < 0 else "call_oi_unchanged")
    if dp is not None:
        evidence.append("put_oi_increase" if dp > 0 else "put_oi_decrease" if dp < 0 else "put_oi_unchanged")
    if price is not None:
        evidence.append("underlying_price_up" if price > 0 else "underlying_price_down" if price < 0 else "underlying_price_flat")
    if iv is not None:
        evidence.append("iv_up" if iv > 0 else "iv_down" if iv < 0 else "iv_unchanged")

    if dc is None and dp is None:
        return {
            "label": "UNKNOWN",
            "pattern": "UNKNOWN",
            "confidence": 0.0,
            "evidence": evidence,
            "classification_type": "OBSERVED_PATTERN_NOT_SIGNED_FLOW",
            "limitations": ["OI baseline unavailable; ΔOI is unknown", "OI change does not identify aggressor side or position owner"],
        }

    total_change = dc + dp if dc is not None and dp is not None else None
    if total_change is None:
        positioning = "PARTIAL_OI_CHANGE"
    elif total_change > 0:
        positioning = "OI_EXPANSION"
    elif total_change < 0:
        positioning = "OI_CONTRACTION"
    else:
        positioning = "OI_UNCHANGED"

    price_state = "UNKNOWN" if price is None else "UP" if price > 0 else "DOWN" if price < 0 else "FLAT"
    label = positioning if price_state == "UNKNOWN" else f"{positioning}_PRICE_{price_state}"
    return {
        "label": label,
        "pattern": label,
        "confidence": 0.0,
        "positioning_state": positioning,
        "price_state": price_state,
        "iv_change": iv,
        "evidence": evidence,
        "classification_type": "OBSERVED_PATTERN_NOT_SIGNED_FLOW",
        "interpretation": "Co-movement only. It does not identify new longs, new shorts, opening side, dealer inventory, or hedge direction.",
        "limitations": [
            "Open interest is unsigned: every open contract has both a long and a short.",
            "Price change plus ΔOI cannot identify buyer-initiated versus seller-initiated opening trades.",
            "Option trade/quote initiation and participant-side data are required for stronger flow attribution.",
        ],
    }

def delta_adjusted_exposure(rows,multiplier=100.0):
    out=[]; net=0.0; gross=0.0
    for r in rows:
        if not isinstance(r, dict):
            out.append({"call_delta_exposure":None,"put_delta_exposure":None,"net_delta_exposure":None,"gross_delta_exposure":None,"delta_exposure_status":"UNKNOWN"})
            continue
        co=_f(r.get("oiCall")); po=_f(r.get("oiPut")); cd=_f(r.get("callDelta")); pd=_f(r.get("putDelta"))
        if co is None or po is None or cd is None or pd is None:
            x=dict(r)
            x.update({"call_delta_exposure":None,"put_delta_exposure":None,"net_delta_exposure":None,"gross_delta_exposure":None,"delta_exposure_status":"UNKNOWN"})
            out.append(x)
            continue
        ce=co*cd*multiplier; pe=po*pd*multiplier; ne=ce+pe
        net+=ne; gross+=abs(ce)+abs(pe); x=dict(r)
        x.update({"call_delta_exposure":ce,"put_delta_exposure":pe,"net_delta_exposure":ne,"gross_delta_exposure":abs(ce)+abs(pe),"delta_exposure_status":"VALID"}); out.append(x)
    valid_rows=[x for x in out if x.get("delta_exposure_status")=="VALID"]
    status="VALID" if len(valid_rows)==len(out) and out else "PARTIAL" if valid_rows else "UNKNOWN"
    return {"contract_multiplier":multiplier,"net_delta_exposure":net if valid_rows else None,"gross_delta_exposure":gross if valid_rows else None,"status":status,"rows":out}
def build_flow_hypotheses(rows,future_change=None):
    events=[]
    for r in rows:
        if not isinstance(r, dict):
            continue
        f=classify_flow(r,future_change)
        if f["label"]!="UNKNOWN" or r.get("oi_delta_call") or r.get("oi_delta_put"):
            events.append({"strike":r.get("strike"),"call_oi":r.get("oiCall"),"put_oi":r.get("oiPut"),"delta_oi_call":r.get("oi_delta_call"),"delta_oi_put":r.get("oi_delta_put"),**f})
    return {"events":events,"unknown_rate":sum(e["label"]=="UNKNOWN" for e in events)/len(events) if events else 1.0}
def oi_migration(previous_rows, current_rows):
    """Match reductions to remaining increases without reusing the same OI pool.

    This is a nearest-strike redistribution hypothesis, not proof that a
    participant rolled a position. Only strikes observed in both snapshots
    participate; unknown/missing OI is never treated as zero.
    """
    previous = {
        float(row["strike"]): row
        for row in (previous_rows or [])
        if isinstance(row, dict) and row.get("strike") is not None
    }
    current = {
        float(row["strike"]): row
        for row in (current_rows or [])
        if isinstance(row, dict) and row.get("strike") is not None
    }
    shifts = []
    totals = {}

    for side, field in (("call", "oiCall"), ("put", "oiPut")):
        known_previous = {
            strike: _f(row.get(field))
            for strike, row in previous.items()
            if _f(row.get(field)) is not None
        }
        known_current = {
            strike: _f(row.get(field))
            for strike, row in current.items()
            if _f(row.get(field)) is not None
        }
        common = set(known_previous) & set(known_current)
        decreases = [
            [strike, known_previous[strike] - known_current[strike]]
            for strike in common
            if known_previous[strike] > known_current[strike]
        ]
        increases = [
            [strike, known_current[strike] - known_previous[strike]]
            for strike in common
            if known_current[strike] > known_previous[strike]
        ]
        decreases.sort(key=lambda value: (-value[1], value[0]))
        increases.sort(key=lambda value: (value[0]))

        decrease_total = sum(value for _, value in decreases)
        increase_total = sum(value for _, value in increases)
        matched_total = 0.0

        # Each increase is a finite pool. Consume it as it is allocated so
        # several source strikes cannot all claim the same target contracts.
        remaining_increases = [[strike, amount] for strike, amount in increases]
        for source_strike, source_amount in decreases:
            remaining_source = source_amount
            while remaining_source > 0:
                available = [
                    (index, target[0], target[1])
                    for index, target in enumerate(remaining_increases)
                    if target[1] > 0
                ]
                if not available:
                    break
                index, target_strike, target_remaining = min(
                    available,
                    key=lambda item: (abs(item[1] - source_strike), item[1]),
                )
                quantity = min(remaining_source, target_remaining)
                if quantity <= 0:
                    break
                shifts.append({
                    "side": side,
                    "from_strike": source_strike,
                    "to_strike": target_strike,
                    "estimated_oi": quantity,
                })
                remaining_source -= quantity
                remaining_increases[index][1] -= quantity
                matched_total += quantity

        unmatched_decrease = max(0.0, decrease_total - matched_total)
        unmatched_increase = max(0.0, increase_total - matched_total)
        totals[side] = {
            "decreased_oi": decrease_total,
            "increased_oi": increase_total,
            "matched_oi": matched_total,
            "unmatched_decrease_oi": unmatched_decrease,
            "unmatched_increase_oi": unmatched_increase,
            "matched_coverage_pct": (
                100.0 * matched_total / max(decrease_total, increase_total)
                if max(decrease_total, increase_total) > 0
                else None
            ),
        }

    return {
        "shifts": shifts,
        "totals": totals,
        "method": "nearest-strike OI redistribution hypothesis with bounded pools",
        "confidence": "low_without_trade_volume",
        "limitations": [
            "OI redistribution is not direct evidence of participant roll activity.",
            "Only common strikes with known OI in both snapshots are compared.",
            "Open interest is unsigned and does not identify buyer/seller initiation.",
        ],
    }

def enrich(current,previous=None):
    # History/parse payloads can legitimately contain null JSON objects.
    # Never let a missing raw_series turn deterministic intelligence into a
    # NoneType exception; preserve UNKNOWN instead.
    if not isinstance(current, dict):
        raise TypeError("OI_INTELLIGENCE_CURRENT_MUST_BE_DICT")
    raw = current.get("raw_series")
    if not isinstance(raw, dict):
        raw = {}
        current["raw_series"] = raw
    rows = raw.get("oi_positioning_rows")
    if not isinstance(rows, list):
        rows = raw.get("strike_rows")
    if not isinstance(rows, list):
        rows = []
    raw["delta_exposure"] = delta_adjusted_exposure(rows)
    previous_raw = previous.get("raw_series") if isinstance(previous, dict) else {}
    if not isinstance(previous_raw, dict):
        previous_raw = {}
    pr = previous_raw.get("oi_positioning_rows")
    if not isinstance(pr, list):
        pr = previous_raw.get("strike_rows")
    if not isinstance(pr, list):
        pr = []
    raw["oi_migration"] = oi_migration(pr, rows)
    previous_obj = previous if isinstance(previous, dict) else {}

    # OI deltas are measured against the previous OI snapshot; therefore the
    # price leg must use that exact same pair of snapshots. A generic
    # future_chg may represent a daily/session change and is not horizon-aligned.
    current_stamp = _epoch(
        current.get("captured_at") or current.get("observed_at") or current.get("timestamp")
    )
    previous_stamp = _epoch(
        previous_obj.get("captured_at") or previous_obj.get("observed_at") or previous_obj.get("timestamp")
    )
    elapsed_seconds = (
        current_stamp - previous_stamp
        if current_stamp is not None and previous_stamp is not None and current_stamp > previous_stamp
        else None
    )
    current_future = _f(current.get("future_price"))
    previous_future = _f(previous_obj.get("future_price"))
    flow_price_change = (
        current_future - previous_future
        if elapsed_seconds is not None
        and elapsed_seconds <= 7200
        and current_future is not None
        and previous_future is not None
        else None
    )
    raw["flow_hypotheses"] = build_flow_hypotheses(rows, flow_price_change)
    raw["flow_hypotheses"]["price_change_reference"] = {
        "method": "current_future_minus_previous_oi_snapshot_future",
        "price_change": flow_price_change,
        "interval_seconds": elapsed_seconds,
        "status": "VALID" if flow_price_change is not None else "UNKNOWN",
        "max_interval_seconds": 7200,
        "warning": "Price/OI co-movement only; does not infer aggressor or position owner.",
    }

    def side_total(items, field):
        vals=[_f(r.get(field)) for r in items if _f(r.get(field)) is not None]
        return sum(vals) if vals else None
    
    current_put=side_total(rows,"oiPut")
    current_call=side_total(rows,"oiCall")
    previous_put=side_total(pr,"oiPut")
    previous_call=side_total(pr,"oiCall")
    history_delta = {
        "status": "VALID" if previous_put is not None and previous_call is not None else "UNKNOWN",
        "interval_seconds": elapsed_seconds,
        "interval_label": "UNKNOWN" if elapsed_seconds is None else "UNDER_30M" if elapsed_seconds < 1800 else "30M_TO_2H" if elapsed_seconds <= 7200 else "OVER_2H",
        "oi_put": current_put - previous_put if current_put is not None and previous_put is not None else None,
        "oi_call": current_call - previous_call if current_call is not None and previous_call is not None else None,
        "oi_total": (
            (current_put + current_call) - (previous_put + previous_call)
            if current_put is not None and current_call is not None and previous_put is not None and previous_call is not None
            else None
        ),
        "churn": (
            abs(current_put - previous_put) + abs(current_call - previous_call)
            if current_put is not None and current_call is not None and previous_put is not None and previous_call is not None
            else None
        ),
        "future_price_change": (
            _f(current.get("future_price")) - _f(previous_obj.get("future_price"))
            if _f(current.get("future_price")) is not None and _f(previous_obj.get("future_price")) is not None
            else None
        ),
        "vol_change": (
            _f(current.get("vol")) - _f(previous_obj.get("vol"))
            if _f(current.get("vol")) is not None and _f(previous_obj.get("vol")) is not None
            else None
        ),
        "gex_change": (
            _f((raw.get("gex") or {}).get("net_gex")) - _f(((previous_obj.get("raw_series") or {}).get("gex") or {}).get("net_gex"))
            if _f((raw.get("gex") or {}).get("net_gex")) is not None and _f(((previous or {}).get("raw_series") or {}).get("gex", {}).get("net_gex")) is not None
            else None
        ),
    }
    raw["history_delta_since_previous_snapshot"] = history_delta
    raw["history_delta_1h"] = history_delta  # Backward-compatible alias; interval may not be one hour.
    raw["intelligence_version"]="oi-intelligence-v3"; return current
