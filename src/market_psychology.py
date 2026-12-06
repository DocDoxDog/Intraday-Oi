"""Deterministic market-psychology hypotheses from price, OI and gamma evidence.

The module maps observable evidence into competing participant hypotheses and
counter-actions. It never claims to observe hidden dealer/customer intent.
"""
from __future__ import annotations

from statistics import pstdev
from typing import Any


def _n(v: Any) -> float | None:
    try:
        return None if v in (None, "") or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _bars(parsed: dict[str, Any], tf: str) -> list[dict[str, Any]]:
    return list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(tf)) or [])


def _price(parsed: dict[str, Any]) -> float | None:
    for value in (
        parsed.get("cfd_price"),
        parsed.get("future_price"),
        ((parsed.get("raw_series") or {}).get("market_state") or {}).get("spot"),
    ):
        n = _n(value)
        if n is not None:
            return n
    return None


def _range_state(bars: list[dict[str, Any]], lookback: int = 20) -> dict[str, Any]:
    if len(bars) < 3:
        return {"status": "UNKNOWN"}
    ranges = [
        _n(x.get("high")) - _n(x.get("low"))
        for x in bars[-lookback:]
        if _n(x.get("high")) is not None and _n(x.get("low")) is not None
    ]
    ranges = [x for x in ranges if x is not None]
    last = ranges[-1] if ranges else None
    baseline = sorted(ranges[:-1])[len(ranges[:-1]) // 2] if len(ranges) > 2 else None
    return {
        "status": "VALID",
        "last_range": last,
        "median_range": baseline,
        "range_expansion": bool(last is not None and baseline and last >= baseline * 1.5),
    }


def _technical_state(parsed: dict[str, Any]) -> dict[str, Any]:
    technical = parsed.get("technical_context") or {}
    out: dict[str, Any] = {}
    for tf in ("m5", "m15", "h1"):
        x = technical.get(tf) or {}
        bars = _bars(parsed, tf)
        closes = [_n(b.get("close")) for b in bars]
        closes = [x for x in closes if x is not None]
        change = closes[-1] - closes[-4] if len(closes) >= 4 else None
        out[tf] = {
            "trend": str(x.get("trend") or "UNKNOWN").upper(),
            "sweep": str(x.get("sweep") or "none"),
            "bos": str(x.get("bos") or "none"),
            "choch": str(x.get("choch") or "none"),
            "change": change,
            "range": _range_state(bars),
        }
    return out


def _oi_value(row: dict[str, Any], side: str, kind: str) -> float | None:
    aliases = {
        ("call", "oi"): ("oiCall", "call_oi", "callOI", "call_open_interest"),
        ("put", "oi"): ("oiPut", "put_oi", "putOI", "put_open_interest"),
        ("call", "change"): ("oiCallChange", "oi_delta_call", "call_oi_change", "callOIChange"),
        ("put", "change"): ("oiPutChange", "oi_delta_put", "put_oi_change", "putOIChange"),
    }
    for key in aliases.get((side, kind), ()):
        n = _n(row.get(key))
        if n is not None:
            return n
    return None


def _oi_events(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    totals = raw.get("totals") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    current = _price(parsed)
    call_change = _n(totals.get("oi_delta_call", totals.get("oi_change_call")))
    put_change = _n(totals.get("oi_delta_put", totals.get("oi_change_put")))

    call_above: list[dict[str, Any]] = []
    put_below: list[dict[str, Any]] = []
    call_below: list[dict[str, Any]] = []
    put_above: list[dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = _n(row.get("strike"))
        if strike is None or current is None:
            continue
        dc = _oi_value(row, "call", "change")
        dp = _oi_value(row, "put", "change")
        if strike > current and dc:
            call_above.append({"strike": strike, "delta_oi": dc})
        if strike < current and dp:
            put_below.append({"strike": strike, "delta_oi": dp})
        if strike < current and dc:
            call_below.append({"strike": strike, "delta_oi": dc})
        if strike > current and dp:
            put_above.append({"strike": strike, "delta_oi": dp})

    for group in (call_above, put_below, call_below, put_above):
        group.sort(key=lambda x: abs(x["delta_oi"]), reverse=True)

    return {
        "call_change": call_change,
        "put_change": put_change,
        "call_above": call_above[:8],
        "put_below": put_below[:8],
        "call_below": call_below[:8],
        "put_above": put_above[:8],
        "baseline_status": "AVAILABLE" if call_change is not None or put_change is not None else "UNKNOWN",
        "limitation": "OI change does not identify buyer/seller or dealer/customer side by itself",
    }


def _gex(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    g = raw.get("gex") or {}
    return {
        "net_gex": _n(g.get("net_gex")),
        "call_wall": _n(g.get("call_wall")),
        "put_wall": _n(g.get("put_wall")),
        "gamma_flip": _n(g.get("gamma_flip")),
    }


def _dealer_hypothesis(gex: dict[str, Any], current: float | None) -> dict[str, Any]:
    net = gex.get("net_gex")
    call_wall, put_wall = gex.get("call_wall"), gex.get("put_wall")
    location = "UNKNOWN"
    if current is not None and call_wall is not None and put_wall is not None:
        if put_wall < current < call_wall:
            location = "INSIDE_GAMMA_BAND"
        elif current >= call_wall:
            location = "ABOVE_CALL_WALL"
        elif current <= put_wall:
            location = "BELOW_PUT_WALL"

    if net is None:
        regime = "UNKNOWN"
        response = "ยังสรุปแรง hedge ของ dealer ไม่ได้"
    elif net >= 0:
        regime = "POSITIVE_GAMMA"
        response = "ภายใต้สมมติฐาน positive gamma การ hedge มีแนวโน้มต้านการเคลื่อนที่และช่วยดึงราคาเข้าหาโซน"
    else:
        regime = "NEGATIVE_GAMMA"
        response = "ภายใต้สมมติฐาน negative gamma การ hedge มีแนวโน้มเสริมการเคลื่อนที่เมื่อราคาเร่งผ่านระดับสำคัญ"

    return {
        "role": "DEALER_HEDGE",
        "regime": regime,
        "location": location,
        "hypothesis": response,
        "counter_game": "positive gamma: อย่าไล่กลางกรอบ; negative gamma: อย่าสวน break ที่มี range expansion โดยดู price response เป็นตัวตัดสิน",
    }


def _player_hypotheses(oi: dict[str, Any], technical: dict[str, Any], current: float | None, gex: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    m5, m15 = technical.get("m5") or {}, technical.get("m15") or {}
    call, put = oi.get("call_change"), oi.get("put_change")
    call_break = current is not None and gex.get("call_wall") is not None and current >= gex["call_wall"]
    put_break = current is not None and gex.get("put_wall") is not None and current <= gex["put_wall"]

    if call is not None and call > 0:
        events.append({
            "role": "CALL_SIDE_PLAYERS",
            "observed": f"Call OI +{call:,.0f}",
            "hypothesis": "มีการเพิ่ม exposure ฝั่ง Call แต่ยังแยกไม่ได้ว่าเปิดซื้อหรือเขียน Call",
            "read": "ยืน/เร่งเหนือ call wall + range expansion ทำให้ bullish/convexity hypothesis แข็งขึ้น; ผ่านไม่ได้แล้ว reject ทำให้ supply/absorption hypothesis เด่นขึ้น",
            "counter_game": "ใช้ wall interaction + M5/M15 BOS/failed breakout แยกเกม แทนการอ่าน Call OI เป็น bullish โดยอัตโนมัติ",
            "strength": 0.7 if call_break else 0.5,
        })

    if put is not None and put > 0:
        events.append({
            "role": "PUT_SIDE_PLAYERS",
            "observed": f"Put OI +{put:,.0f}",
            "hypothesis": "มีการเพิ่ม exposure ฝั่ง Put แต่ยังแยกไม่ได้ว่าเปิดซื้อหรือเขียน Put",
            "read": "หลุด put wall + downside structure ทำให้ bearish/hedging-pressure hypothesis แข็งขึ้น; reject แล้ว reclaim ทำให้ support/absorption hypothesis เด่นขึ้น",
            "counter_game": "ใช้ reaction ที่ put wall เป็นตัวแยกเกม ไม่ตีความ Put OI ว่า bearish โดยอัตโนมัติ",
            "strength": 0.7 if put_break else 0.5,
        })

    if call is not None and put is not None and call > 0 and put > 0:
        events.append({
            "role": "TWO_SIDED_POSITIONING",
            "observed": f"Call OI +{call:,.0f} / Put OI +{put:,.0f}",
            "hypothesis": "ทั้งสองฝั่งเพิ่ม exposure; อาจเป็น range, hedge หรือ volatility positioning",
            "read": f"M5 BOS={m5.get('bos')} / M15 BOS={m15.get('bos')}",
            "counter_game": "อย่าเลือก direction จาก OI รวม ให้ price resolve ผ่าน wall + structure เป็นตัวตัดสิน",
            "strength": 0.65,
        })
    return events


def _price_journey(parsed: dict[str, Any], current: float | None, gex: dict[str, Any]) -> dict[str, Any]:
    bars = _bars(parsed, "m5") or _bars(parsed, "m15")
    if len(bars) < 2:
        return {"status": "UNKNOWN", "reason": "NO_M5_M15_OHLC"}

    closes = [_n(x.get("close")) for x in bars]
    highs = [_n(x.get("high")) for x in bars]
    lows = [_n(x.get("low")) for x in bars]
    closes = [x for x in closes if x is not None]
    highs = [x for x in highs if x is not None]
    lows = [x for x in lows if x is not None]
    if len(closes) < 2 or not highs or not lows:
        return {"status": "UNKNOWN", "reason": "INSUFFICIENT_OHLC"}

    origin = closes[0]
    end = current if current is not None else closes[-1]
    path_high, path_low = max(highs), min(lows)
    path_range = path_high - path_low
    net = end - origin
    efficiency = abs(net) / path_range if path_range > 0 else None

    returns = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes)) if closes[i - 1] not in (None, 0)]
    baseline = pstdev(returns[:-6]) if len(returns) >= 12 else None
    recent = pstdev(returns[-6:]) if len(returns) >= 6 else None
    expansion = recent / baseline if baseline and recent is not None else None

    interactions: list[str] = []
    if gex.get("call_wall") is not None:
        if path_high >= gex["call_wall"] and end < gex["call_wall"]:
            interactions.append("CALL_WALL_REJECTED")
        elif origin < gex["call_wall"] <= end:
            interactions.append("CALL_WALL_ACCEPTED_OR_BROKEN")
    if gex.get("put_wall") is not None:
        if path_low <= gex["put_wall"] and end > gex["put_wall"]:
            interactions.append("PUT_WALL_REJECTED")
        elif origin > gex["put_wall"] >= end:
            interactions.append("PUT_WALL_ACCEPTED_OR_BROKEN")

    return {
        "status": "AVAILABLE",
        "timeframe": "M5" if _bars(parsed, "m5") else "M15",
        "origin": round(origin, 5),
        "current": round(end, 5),
        "direction": "UP" if net > 0 else "DOWN" if net < 0 else "FLAT",
        "net_change": round(net, 5),
        "path_high": round(path_high, 5),
        "path_low": round(path_low, 5),
        "path_range": round(path_range, 5),
        "movement_efficiency": round(efficiency, 4) if efficiency is not None else None,
        "range_expansion_ratio": round(expansion, 3) if expansion is not None else None,
        "wall_interactions": interactions,
    }


def _squeeze(parsed: dict[str, Any], journey: dict[str, Any], technical: dict[str, Any], gex: dict[str, Any]) -> dict[str, Any]:
    score = 0
    evidence: list[str] = []
    if gex.get("net_gex") is not None and gex["net_gex"] < 0:
        score += 1; evidence.append("negative_gamma")
    if journey.get("range_expansion_ratio") is not None and journey["range_expansion_ratio"] >= 1.5:
        score += 1; evidence.append("range_expansion")
    if journey.get("movement_efficiency") is not None and journey["movement_efficiency"] >= 0.65:
        score += 1; evidence.append("directional_efficiency")
    if journey.get("wall_interactions"):
        score += 1; evidence.append("wall_interaction")
    for tf in ("m5", "m15"):
        if "bullish_bos" in str((technical.get(tf) or {}).get("bos")) or "bearish_bos" in str((technical.get(tf) or {}).get("bos")):
            score += 1; evidence.append(f"{tf}_bos")
    status = "CONFIRMED_PROXY" if score >= 4 else "DEVELOPING" if score >= 2 else "NOT_CONFIRMED"
    return {
        "status": status,
        "score": score,
        "evidence": evidence,
        "already_broke_wall": "wall_interaction" in evidence,
        "definition": "proxy from gamma + price path + wall interaction + range expansion; not a direct short/long squeeze measurement",
    }


def build_market_psychology(parsed: dict[str, Any]) -> dict[str, Any]:
    """Return observable-mechanism hypotheses for the current snapshot."""
    current = _price(parsed)
    technical = _technical_state(parsed)
    oi = _oi_events(parsed)
    gex = _gex(parsed)
    dealer = _dealer_hypothesis(gex, current)
    players = _player_hypotheses(oi, technical, current, gex)
    journey = _price_journey(parsed, current, gex)
    squeeze = _squeeze(parsed, journey, technical, gex)

    return {
        "version": "market-psychology-v2",
        "status": "AVAILABLE" if current is not None else "PARTIAL",
        "current_price": current,
        "dealer": dealer,
        "players": players,
        "squeeze": squeeze,
        "technical": technical,
        "oi": oi,
        "price_journey": journey,
        "mechanisms": [
            "price_path → wall interaction → OI migration → gamma regime → competing actor hypothesis",
            "hypothesis must have a price-based invalidation/counter-game",
        ],
        "interpretation": "behavior is inferred from observable liquidity/positioning mechanisms, not hidden intent",
        "limitations": [
            "OI is a two-sided contract count and does not identify buyer versus seller.",
            "Dealer/customer inventory is not directly observable from public OI.",
            "A wall is a calculated gamma/OI level, not a resting order-book wall.",
        ],
    }


__all__ = ["build_market_psychology"]
