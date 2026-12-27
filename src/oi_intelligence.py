"""Deterministic OI exposure, flow hypotheses and migration analysis."""
from __future__ import annotations
from typing import Any
from datetime import datetime
import math
def _f(v: Any, default=None):
    if isinstance(v, bool) or v in (None, ""):
        return default
    try:
        number = float(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default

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
def _unique_oi_rows(rows):
    """Return finite, non-negative OI keyed by positive strike; exclude duplicates."""
    if not isinstance(rows, list):
        return {}, {"input_rows": 0, "valid_rows": 0, "invalid_rows": 0, "duplicate_strikes": 0}
    candidates = {}
    invalid_rows = 0
    duplicate_strikes = set()
    for row in rows:
        if not isinstance(row, dict):
            invalid_rows += 1
            continue
        strike = _f(row.get("strike"))
        if strike is None or strike <= 0:
            invalid_rows += 1
            continue
        if strike in candidates:
            duplicate_strikes.add(strike)
            continue
        candidates[strike] = row
    for strike in duplicate_strikes:
        candidates.pop(strike, None)
    return candidates, {
        "input_rows": len(rows),
        "valid_rows": len(candidates),
        "invalid_rows": invalid_rows,
        "duplicate_strikes": len(duplicate_strikes),
    }


def oi_migration(previous_rows, current_rows):
    """Bounded nearest-strike OI redistribution hypothesis.

    The matcher consumes each destination increase pool as it is allocated,
    so multiple source strikes cannot reuse the same increased OI. Only common
    strikes with finite non-negative OI in both snapshots are compared.
    This estimates redistribution; it does not prove a participant rolled a
    position or identify whether contracts were opened by buyers or sellers.
    """
    previous, previous_quality = _unique_oi_rows(previous_rows)
    current, current_quality = _unique_oi_rows(current_rows)
    common = set(previous) & set(current)
    shifts = []
    totals = {}
    comparable_oi_pairs = 0
    epsilon = 1e-9

    for side, field in (("call", "oiCall"), ("put", "oiPut")):
        known_previous = {
            strike: _f(row.get(field))
            for strike, row in previous.items()
            if _f(row.get(field)) is not None and _f(row.get(field)) >= 0
        }
        known_current = {
            strike: _f(row.get(field))
            for strike, row in current.items()
            if _f(row.get(field)) is not None and _f(row.get(field)) >= 0
        }
        comparable = set(known_previous) & set(known_current)
        comparable_oi_pairs += len(comparable)
        decreases = [
            (strike, known_previous[strike] - known_current[strike])
            for strike in comparable
            if known_previous[strike] - known_current[strike] > epsilon
        ]
        increases = [
            (strike, known_current[strike] - known_previous[strike])
            for strike in comparable
            if known_current[strike] - known_previous[strike] > epsilon
        ]
        decreases.sort(key=lambda item: (-item[1], item[0]))
        increases.sort(key=lambda item: item[0])

        decrease_total = sum(amount for _, amount in decreases)
        increase_total = sum(amount for _, amount in increases)
        matched_total = 0.0
        remaining_increases = [[strike, amount] for strike, amount in increases]

        for source_strike, source_amount in decreases:
            remaining_source = source_amount
            while remaining_source > epsilon:
                available = [
                    (index, target_strike, remaining)
                    for index, (target_strike, remaining) in enumerate(remaining_increases)
                    if remaining > epsilon
                ]
                if not available:
                    break
                index, target_strike, target_remaining = min(
                    available,
                    key=lambda item: (abs(item[1] - source_strike), item[1]),
                )
                quantity = min(remaining_source, target_remaining)
                if quantity <= epsilon:
                    break
                shifts.append({
                    "side": side,
                    "from_strike": source_strike,
                    "to_strike": target_strike,
                    "estimated_oi": quantity,
                })
                remaining_source = max(0.0, remaining_source - quantity)
                remaining_increases[index][1] = max(
                    0.0, target_remaining - quantity
                )
                matched_total += quantity

        comparison_total = max(decrease_total, increase_total)
        totals[side] = {
            "decreased_oi": decrease_total,
            "increased_oi": increase_total,
            "matched_oi": matched_total,
            "unmatched_decrease_oi": max(0.0, decrease_total - matched_total),
            "unmatched_increase_oi": max(0.0, increase_total - matched_total),
            "matched_coverage_pct": (
                100.0 * matched_total / comparison_total
                if comparison_total > epsilon else None
            ),
            "comparable_strikes": len(comparable),
        }

    matched_any = any((totals[side]["matched_oi"] or 0) > epsilon for side in totals)
    common_count = len(common)
    return {
        "shifts": shifts,
        "totals": totals,
        "status": "VALID" if comparable_oi_pairs > 0 else "UNKNOWN",
        "coverage": {
            "previous": previous_quality,
            "current": current_quality,
            "common_strikes": common_count,
            "comparable_oi_pairs": comparable_oi_pairs,
        },
        "method": "nearest-strike OI redistribution hypothesis with bounded pools",
        "confidence": "low_without_trade_volume",
        "evidence_class": "OBSERVED_OI_CHANGE_WITH_HEURISTIC_MATCHING",
        "limitations": [
            "OI redistribution is not direct evidence of participant roll activity.",
            "Only common strikes with finite, non-negative OI in both snapshots are compared.",
            "Each destination increase is consumed once and cannot be reused by another source strike.",
            "Open interest is unsigned and does not identify buyer/seller initiation or position owner.",
            "The caller must ensure both snapshots belong to the same product and expiration.",
        ],
    }
def _canonical_twelvedata_spot_is_fresh(snapshot: dict) -> bool:
    """Require an explicit fresh Twelve Data spot status on each paired snapshot."""
    raw = snapshot.get("raw_series")
    if not isinstance(raw, dict):
        raw = {}
    candidates = (
        snapshot.get("price_source_status"),
        snapshot.get("delivery_price_snapshot"),
        raw.get("delivery_price_snapshot"),
        raw.get("market_price_snapshot"),
    )
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        source = str(candidate.get("source") or "").strip().lower()
        status = str(candidate.get("status") or "").strip().upper()
        quality = str(candidate.get("quality_status") or "").strip().upper()
        if source in {"twelve_data", "twelvedata"} and (
            status == "LIVE" or quality == "FRESH"
        ):
            return True
    return False


def enrich(current, previous=None):
    # History/parse payloads can legitimately contain null JSON objects.
    if not isinstance(current, dict):
        raise TypeError("OI_INTELLIGENCE_CURRENT_MUST_BE_DICT")
    raw = current.get("raw_series")
    if not isinstance(raw, dict):
        raw = {}
        current["raw_series"] = raw

    previous_obj = previous if isinstance(previous, dict) else {}
    previous_raw = previous_obj.get("raw_series")
    if not isinstance(previous_raw, dict):
        previous_raw = {}

    rows = raw.get("oi_positioning_rows")
    if not isinstance(rows, list):
        rows = raw.get("strike_rows")
    if not isinstance(rows, list):
        rows = []

    previous_rows = previous_raw.get("oi_positioning_rows")
    if not isinstance(previous_rows, list):
        previous_rows = previous_raw.get("strike_rows")
    if not isinstance(previous_rows, list):
        previous_rows = []

    # A baseline with a different product/expiry must not be compared or
    # matched as a migration, even if the strike numbers happen to overlap.
    from src.oi_positioning import snapshot_identity_mismatches

    identity_mismatches = snapshot_identity_mismatches(current, previous_obj)
    comparable_previous_rows = [] if identity_mismatches else previous_rows

    raw["delta_exposure"] = delta_adjusted_exposure(rows)
    raw["oi_migration"] = oi_migration(comparable_previous_rows, rows)

    current_stamp = _epoch(
        current.get("captured_at") or current.get("observed_at") or current.get("timestamp")
    )
    previous_stamp = _epoch(
        previous_obj.get("captured_at") or previous_obj.get("observed_at") or previous_obj.get("timestamp")
    )
    elapsed_seconds = (
        current_stamp - previous_stamp
        if current_stamp is not None
        and previous_stamp is not None
        and current_stamp > previous_stamp
        else None
    )

    # Canonical XAU/USD spot comes from Twelve Data via cfd_price.
    # QuikStrike future_price remains an options-chain model reference and must
    # never be used as the directional price leg for OI flow classification.
    current_spot = _f(current.get("cfd_price"))
    previous_spot = _f(previous_obj.get("cfd_price"))
    current_spot_fresh = _canonical_twelvedata_spot_is_fresh(current)
    previous_spot_fresh = _canonical_twelvedata_spot_is_fresh(previous_obj)
    max_price_pair_interval_seconds = 7200
    if identity_mismatches:
        price_reference_status = "BASELINE_IDENTITY_MISMATCH"
    elif elapsed_seconds is None:
        price_reference_status = "TIMESTAMP_UNKNOWN_OR_NON_INCREASING"
    elif elapsed_seconds > max_price_pair_interval_seconds:
        price_reference_status = "INTERVAL_TOO_LONG"
    elif not current_spot_fresh or not previous_spot_fresh:
        price_reference_status = "TWELVEDATA_SPOT_NOT_FRESH"
    elif current_spot is None or previous_spot is None:
        price_reference_status = "TWELVEDATA_SPOT_UNAVAILABLE"
    else:
        price_reference_status = "VALID"

    flow_price_change = (
        current_spot - previous_spot
        if price_reference_status == "VALID"
        else None
    )
    raw["flow_hypotheses"] = build_flow_hypotheses(rows, flow_price_change)
    raw["flow_hypotheses"]["price_change_reference"] = {
        "method": "current_twelvedata_cfd_spot_minus_previous_oi_snapshot_cfd_spot",
        "price_change": flow_price_change,
        "interval_seconds": elapsed_seconds,
        "status": price_reference_status,
        "max_interval_seconds": max_price_pair_interval_seconds,
        "price_basis": "TWELVE_DATA_XAUUSD_SPOT_CANONICAL",
        "identity_mismatches": identity_mismatches,
        "warning": (
            "Snapshot-paired Twelve Data spot/OI co-movement only; does not infer "
            "aggressor or position owner. QuikStrike future_price is not used "
            "as a directional price source."
        ),
    }

    def side_total(items, field):
        values = [_f(row.get(field)) for row in items if isinstance(row, dict)]
        known = [value for value in values if value is not None]
        return sum(known) if known else None

    current_put = side_total(rows, "oiPut")
    current_call = side_total(rows, "oiCall")
    previous_put = side_total(comparable_previous_rows, "oiPut")
    previous_call = side_total(comparable_previous_rows, "oiCall")

    history_delta = {
        "status": (
            "VALID"
            if elapsed_seconds is not None
            and previous_put is not None
            and previous_call is not None
            else "UNKNOWN"
        ),
        "interval_seconds": elapsed_seconds,
        "interval_label": (
            "UNKNOWN" if elapsed_seconds is None
            else "UNDER_30M" if elapsed_seconds < 1800
            else "30M_TO_2H" if elapsed_seconds <= 7200
            else "OVER_2H"
        ),
        "oi_put": (
            current_put - previous_put
            if current_put is not None and previous_put is not None else None
        ),
        "oi_call": (
            current_call - previous_call
            if current_call is not None and previous_call is not None else None
        ),
        "oi_total": (
            (current_put + current_call) - (previous_put + previous_call)
            if all(value is not None for value in (
                current_put, current_call, previous_put, previous_call
            ))
            else None
        ),
        "churn": (
            abs(current_put - previous_put) + abs(current_call - previous_call)
            if all(value is not None for value in (
                current_put, current_call, previous_put, previous_call
            ))
            else None
        ),
        # Deprecated legacy field: never publish QuikStrike futures change
        # as the XAU/USD directional price leg.
        "future_price_change": None,
        "canonical_spot_price_change": (
            flow_price_change if price_reference_status == "VALID" else None
        ),
        "canonical_spot_price_source": (
            "TWELVE_DATA" if price_reference_status == "VALID" else "UNKNOWN"
        ),
        "vol_change": (
            _f(current.get("vol")) - _f(previous_obj.get("vol"))
            if _f(current.get("vol")) is not None
            and _f(previous_obj.get("vol")) is not None
            and elapsed_seconds is not None
            else None
        ),
        "gex_change": (
            _f((raw.get("gex") or {}).get("net_gex"))
            - _f((previous_raw.get("gex") or {}).get("net_gex"))
            if _f((raw.get("gex") or {}).get("net_gex")) is not None
            and _f((previous_raw.get("gex") or {}).get("net_gex")) is not None
            and elapsed_seconds is not None
            else None
        ),
        "baseline_identity_mismatches": identity_mismatches,
    }
    raw["history_delta_since_previous_snapshot"] = history_delta
    raw["history_delta_1h"] = history_delta  # Backward-compatible alias; actual interval is reported.
    raw["intelligence_version"] = "oi-intelligence-v3"
    return current
