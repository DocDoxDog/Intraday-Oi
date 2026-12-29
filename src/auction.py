"""Deterministic OHLCV bar-proxy auction/profile context."""
from __future__ import annotations
from collections import defaultdict
from typing import Any

def _num(v: Any) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None

def _bin(price: float, size: float) -> float:
    return round(round(price / size) * size, 5)

def build_auction_profile(candles: list[dict[str, Any]] | None,
                          bin_size: float = 0.5,
                          value_area_pct: float = 0.70,
                          initial_balance_minutes: int = 60) -> dict[str, Any]:
    candles = [x for x in (candles or []) if isinstance(x, dict)]
    if not candles:
        return {"version":"auction-v1","status":"UNKNOWN","mode":"BAR_PROXY","approximation":"CALENDAR_DAY_APPROX"}
    valid = []
    for x in candles:
        o,h,l,c,v = map(_num, (x.get("open"),x.get("high"),x.get("low"),x.get("close"),x.get("volume")))
        if None in (h,l,c,v) or h < l or v < 0:
            continue
        valid.append({"datetime":x.get("datetime"),"open":o,"high":h,"low":l,"close":c,"volume":v})
    if not valid:
        return {"version":"auction-v1","status":"UNKNOWN","mode":"BAR_PROXY","approximation":"CALENDAR_DAY_APPROX"}
    profile = defaultdict(float)
    tpo = defaultdict(int)
    for x in valid:
        tp = (x["high"] + x["low"] + x["close"]) / 3.0
        profile[_bin(tp, bin_size)] += x["volume"]
        lo, hi = _bin(x["low"], bin_size), _bin(x["high"], bin_size)
        p = lo
        guard = 0
        while p <= hi + bin_size * 0.1 and guard < 2000:
            tpo[round(p,5)] += 1
            p += bin_size
            guard += 1
    ordered = sorted(profile.items())
    poc = max(ordered, key=lambda kv: kv[1])[0]
    total = sum(profile.values())
    target = total * value_area_pct
    included = {poc}
    left = ordered.index((poc, profile[poc])) - 1
    right = left + 2
    acc = profile[poc]
    while acc < target and (left >= 0 or right < len(ordered)):
        lv = ordered[left][1] if left >= 0 else -1
        rv = ordered[right][1] if right < len(ordered) else -1
        if rv >= lv and right < len(ordered):
            included.add(ordered[right][0]); acc += rv; right += 1
        elif left >= 0:
            included.add(ordered[left][0]); acc += lv; left -= 1
        else:
            break
    vah, val = max(included), min(included)
    ranked = sorted(profile.items(), key=lambda kv: kv[1], reverse=True)
    hvn = [p for p,v in ranked[:3]]
    lvn = [p for p,v in sorted(profile.items(), key=lambda kv: kv[1])[:3]]

    # TPO counts price-range presence per bar; it is not traded volume.
    tpo_ordered = sorted(tpo.items())
    tpo_poc = max(tpo_ordered, key=lambda kv: kv[1])[0]
    tpo_target = sum(tpo.values()) * value_area_pct
    tpo_idx = next(i for i, item in enumerate(tpo_ordered) if item[0] == tpo_poc)
    tpo_included = {tpo_poc}
    tpo_left, tpo_right, tpo_acc = tpo_idx - 1, tpo_idx + 1, tpo[tpo_poc]
    while tpo_acc < tpo_target and (tpo_left >= 0 or tpo_right < len(tpo_ordered)):
        lv = tpo_ordered[tpo_left][1] if tpo_left >= 0 else -1
        rv = tpo_ordered[tpo_right][1] if tpo_right < len(tpo_ordered) else -1
        if tpo_right < len(tpo_ordered) and rv >= lv:
            tpo_included.add(tpo_ordered[tpo_right][0]); tpo_acc += rv; tpo_right += 1
        elif tpo_left >= 0:
            tpo_included.add(tpo_ordered[tpo_left][0]); tpo_acc += lv; tpo_left -= 1
        else:
            break
    tpo_hvn = [p for p, _ in sorted(tpo_ordered, key=lambda kv: kv[1], reverse=True)[:3]]
    tpo_lvn = [p for p, _ in sorted(tpo_ordered, key=lambda kv: kv[1])[:3]]
    session_high = max(x["high"] for x in valid)
    session_low = min(x["low"] for x in valid)
    return {
        "version":"auction-v1","status":"OK","mode":"BAR_PROXY",
        "approximation":"CALENDAR_DAY_APPROX",
        "observed_at": valid[-1].get("datetime"),
        "bin_size": bin_size,"value_area_pct": value_area_pct,
        "poc": poc,"vah":vah,"val":val,"hvn":hvn,"lvn":lvn,
        "session_high":session_high,"session_low":session_low,
        "initial_balance": {"status":"APPROX_FIRST_60M","high":None,"low":None,"minutes":initial_balance_minutes},
        "tpo": [{"price":p,"count":tpo[p]} for p in sorted(tpo)],
        "tpo_poc": tpo_poc, "tpo_vah": max(tpo_included), "tpo_val": min(tpo_included),
        "tpo_hvn": tpo_hvn, "tpo_lvn": tpo_lvn,
        "volume_profile_status": "BAR_VOLUME_PROXY" if total > 0 else "UNAVAILABLE",
        "limitations":["Profile is derived from OHLCV bars, not true tick-by-tick executed volume.",
                       "Initial Balance is metadata-only until session timestamps are mapped explicitly."],
    }



def build_auction_context(
    candles: list[dict[str, Any]] | None,
    current_price: float | None = None,
    observed_at: str | None = None,
    *,
    bin_size: float = 0.5,
) -> dict[str, Any]:
    """Build a conservative latest-ICT-day TPO read from completed M15 bars.

    TPO measures bar presence at price, not traded volume. The current
    incomplete M15 candle is excluded using the supplied observation time.
    Acceptance requires two completed closes outside value; a single close
    is only a test. This is descriptive context and never an entry signal.
    """
    from datetime import datetime, timedelta, timezone

    def stamp(value: Any) -> datetime | None:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return None
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError):
            return None

    rows = []
    cutoff = stamp(observed_at) if observed_at else None
    for row in candles or []:
        if not isinstance(row, dict):
            continue
        when = stamp(row.get("datetime") or row.get("time"))
        if when is None:
            continue
        # Bar timestamp denotes its open. Include only bars whose 15-minute
        # interval has fully elapsed at the observation timestamp.
        if cutoff is not None and when + timedelta(minutes=15) > cutoff:
            continue
        high, low, close = (_num(row.get(k)) for k in ("high", "low", "close"))
        volume = _num(row.get("volume"))
        if high is None or low is None or close is None or high < low:
            continue
        rows.append({
            "datetime": row.get("datetime") or row.get("time"),
            "open": _num(row.get("open")),
            "high": high, "low": low, "close": close,
            "volume": volume if volume is not None else 0.0,
        })
    if len(rows) < 4:
        return {"status": "INSUFFICIENT", "reason": "FEWER_THAN_FOUR_CLOSED_M15_BARS"}

    ict = timezone(timedelta(hours=7))
    session_date = stamp(rows[-1]["datetime"]).astimezone(ict).date()
    session = [
        row for row in rows
        if stamp(row["datetime"]).astimezone(ict).date() == session_date
    ]
    if len(session) < 4:
        return {"status": "INSUFFICIENT", "reason": "FEWER_THAN_FOUR_SESSION_BARS"}

    profile = build_auction_profile(session, bin_size=bin_size, value_area_pct=0.70)
    if profile.get("status") != "OK":
        return {"status": "INSUFFICIENT", "reason": "TPO_PROFILE_UNAVAILABLE"}
    vah, val, poc = (_num(profile.get(k)) for k in ("tpo_vah", "tpo_val", "tpo_poc"))
    if None in (vah, val, poc) or vah < val:
        return {"status": "INSUFFICIENT", "reason": "INVALID_VALUE_AREA"}

    closes = [_num(row.get("close")) for row in session]
    closes = [value for value in closes if value is not None]
    if len(closes) < 2:
        return {"status": "INSUFFICIENT", "reason": "TWO_CLOSED_CLOSES_REQUIRED"}
    last_two = closes[-2:]
    last_close = last_two[-1]
    previous_close = last_two[-2]
    last_bar = session[-1]

    if last_two[0] > vah and last_two[1] > vah:
        condition = "ACCEPTANCE_ABOVE_VALUE"
        read = "ปิดเหนือ Value Area ต่อเนื่อง 2 แท่ง; ตลาดเริ่มยอมรับราคาด้านบน"
    elif last_two[0] < val and last_two[1] < val:
        condition = "ACCEPTANCE_BELOW_VALUE"
        read = "ปิดใต้ Value Area ต่อเนื่อง 2 แท่ง; ตลาดเริ่มยอมรับราคาด้านล่าง"
    elif last_close > vah:
        condition = "TESTING_ABOVE_VALUE"
        read = "แท่งล่าสุดปิดเหนือ Value Area แต่ยังไม่มีแท่งยืนยันต่อเนื่อง"
    elif last_close < val:
        condition = "TESTING_BELOW_VALUE"
        read = "แท่งล่าสุดปิดใต้ Value Area แต่ยังไม่มีแท่งยืนยันต่อเนื่อง"
    elif last_bar["high"] > vah and last_close <= vah:
        condition = "REJECTION_FROM_ABOVE"
        read = "ราคาขึ้นทดสอบเหนือ Value Area แต่ปิดกลับลงมา; เป็นการปฏิเสธเบื้องต้น"
    elif last_bar["low"] < val and last_close >= val:
        condition = "REJECTION_FROM_BELOW"
        read = "ราคาหลุดใต้ Value Area ระหว่างแท่ง แต่ปิดกลับเข้ามา; เป็นการปฏิเสธเบื้องต้น"
    else:
        condition = "BALANCE_IN_VALUE"
        read = "ราคายังซื้อขายอยู่ภายใน Value Area; ตลาดยังอยู่ในภาวะสมดุล"

    spot = _num(current_price)
    location = (
        "ABOVE_VALUE" if spot is not None and spot > vah
        else "BELOW_VALUE" if spot is not None and spot < val
        else "INSIDE_VALUE" if spot is not None else "UNKNOWN"
    )
    return {
        "status": "VALID",
        "source": "TWELVE_DATA_M15_OHLC_TPO",
        "session_date_ict": session_date.isoformat(),
        "bars_used": len(session),
        "last_closed_bar_at": session[-1]["datetime"],
        "poc": poc, "vah": vah, "val": val,
        "last_close": last_close, "previous_close": previous_close,
        "spot": spot, "spot_location": location,
        "condition": condition, "read": read,
        "volume_interpretation": "TPO_TIME_AT_PRICE_NOT_TRADED_VOLUME",
        "profile": profile,
    }
