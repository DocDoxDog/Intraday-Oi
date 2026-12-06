"""Deterministic market-psychology hypotheses from price, OI and gamma evidence.

This module deliberately does not claim to observe hidden dealer/customer intent.
It translates observable changes into competing behavioural hypotheses and
explicit counter-actions.  OI change is treated as positioning evidence, not
aggressor flow, unless trade/quote data supports a stronger conclusion.
"""
from __future__ import annotations
from typing import Any


def _n(v: Any) -> float | None:
    try:
        return None if v in (None, "") or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _bars(parsed: dict[str, Any], tf: str) -> list[dict[str, Any]]:
    return list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(tf)) or [])


def _range_state(bars: list[dict[str, Any]], lookback: int = 20) -> dict[str, Any]:
    if len(bars) < 3:
        return {"status": "UNKNOWN"}
    recent = bars[-1]
    ranges = [_n(x.get("high")) - _n(x.get("low")) for x in bars[-lookback:] if _n(x.get("high")) is not None and _n(x.get("low")) is not None]
    last_range = _n(recent.get("high"))
    low = _n(recent.get("low"))
    last_range = last_range - low if last_range is not None and low is not None else None
    median = sorted(ranges)[len(ranges)//2] if ranges else None
    closes = [_n(x.get("close")) for x in bars[-5:]]
    closes = [x for x in closes if x is not None]
    direction = "UP" if len(closes) >= 2 and closes[-1] > closes[0] else "DOWN" if len(closes) >= 2 and closes[-1] < closes[0] else "FLAT"
    return {
        "status": "VALID",
        "last_range": last_range,
        "median_range": median,
        "range_expansion": bool(last_range is not None and median is not None and last_range >= median * 1.5),
        "direction_5": direction,
    }


def _price_change(parsed: dict[str, Any], tf: str, lookback: int = 3) -> float | None:
    bars = _bars(parsed, tf)
    if len(bars) <= lookback:
        return None
    a, b = _n(bars[-1].get("close")), _n(bars[-1-lookback].get("close"))
    return a - b if a is not None and b is not None else None


def _technical_state(parsed: dict[str, Any]) -> dict[str, Any]:
    technical = parsed.get("technical_context") or {}
    out = {}
    for tf in ("m5", "m15", "h1"):
        x = technical.get(tf) or {}
        bars = _bars(parsed, tf)
        out[tf] = {
            "trend": str(x.get("trend") or "UNKNOWN").upper(),
            "sweep": str(x.get("sweep") or "none"),
            "bos": str(x.get("bos") or "none"),
            "choch": str(x.get("choch") or "none"),
            "change": _price_change(parsed, tf),
            "range": _range_state(bars),
        }
    return out


def _oi_events(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    totals = raw.get("totals") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    current = _n(parsed.get("cfd_price") or parsed.get("future_price"))
    call_change = _n(totals.get("oi_delta_call", totals.get("oi_change_call")))
    put_change = _n(totals.get("oi_delta_put", totals.get("oi_change_put")))

    call_above = []
    put_below = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = _n(row.get("strike"))
        dc = _n(row.get("oi_delta_call"))
        dp = _n(row.get("oi_delta_put"))
        if strike is None or current is None:
            continue
        if strike > current and dc is not None and dc != 0:
            call_above.append({"strike": strike, "delta_oi": dc})
        if strike < current and dp is not None and dp != 0:
            put_below.append({"strike": strike, "delta_oi": dp})
    call_above.sort(key=lambda x: abs(x["delta_oi"]), reverse=True)
    put_below.sort(key=lambda x: abs(x["delta_oi"]), reverse=True)
    return {
        "call_change": call_change,
        "put_change": put_change,
        "call_above": call_above[:8],
        "put_below": put_below[:8],
        "baseline_status": "AVAILABLE" if call_change is not None or put_change is not None else "UNKNOWN",
        "limitation": "OI change does not identify buyer/seller or dealer/customer side by itself",
    }


def _gex(parsed: dict[str, Any]) -> dict[str, Any]:
    g = ((parsed.get("raw_series") or {}).get("gex") or {})
    return {
        "net_gex": _n(g.get("net_gex")),
        "call_wall": _n(g.get("call_wall")),
        "put_wall": _n(g.get("put_wall")),
        "gamma_flip": _n(g.get("gamma_flip")),
    }


def _dealer_hypothesis(gex: dict[str, Any], technical: dict[str, Any], current: float | None) -> dict[str, Any]:
    net = gex.get("net_gex")
    wall_up, wall_down = gex.get("call_wall"), gex.get("put_wall")
    location = "UNKNOWN"
    if current is not None and wall_up is not None and wall_down is not None:
        if wall_down < current < wall_up:
            location = "INSIDE_GAMMA_BAND"
        elif current >= wall_up:
            location = "ABOVE_CALL_WALL"
        elif current <= wall_down:
            location = "BELOW_PUT_WALL"
    if net is None:
        regime = "UNKNOWN"
        response = "ยังสรุปแรง hedge ของ dealer ไม่ได้"
    elif net >= 0:
        regime = "POSITIVE_GAMMA"
        response = "มีแนวโน้ม hedge แบบลดการเคลื่อนที่/ดึงราคากลับหาโซน ไม่ใช่หลักฐานว่า dealer ตั้งใจ pin"
    else:
        regime = "NEGATIVE_GAMMA"
        response = "มีแนวโน้ม hedge แบบเสริมการเคลื่อนที่เมื่อราคาเร่งผ่านระดับสำคัญ"
    return {
        "role": "DEALER_HEDGE",
        "regime": regime,
        "location": location,
        "hypothesis": response,
        "counter_game": "อย่าไล่กลางกรอบใน positive gamma; ใน negative gamma ให้จับตา break + range expansion และลดการสวน momentum",
    }


def _player_hypotheses(oi: dict[str, Any], technical: dict[str, Any], current: float | None, gex: dict[str, Any]) -> list[dict[str, Any]]:
    events = []
    call = oi.get("call_change")
    put = oi.get("put_change")
    m5 = technical.get("m5") or {}
    m15 = technical.get("m15") or {}
    up_break = current is not None and gex.get("call_wall") is not None and current >= gex["call_wall"]
    down_break = current is not None and gex.get("put_wall") is not None and current <= gex["put_wall"]

    if call is not None and call > 0:
        events.append({
            "role": "CALL_SIDE_PLAYERS",
            "observed": f"Call OI +{call:,.0f}",
            "hypothesis": "มีการเพิ่ม exposure ฝั่ง Call แต่ยังแยกไม่ได้ว่าเปิดซื้อหรือเขียน Call",
            "read": "ถ้า price ยืน/เร่งเหนือ call wall พร้อม range expansion → bullish positioning hypothesis แข็งแรงขึ้น; ถ้าราคาไม่ผ่าน wall → call supply/absorption hypothesis เด่นขึ้น",
            "counter_game": "อย่าตัดสินจาก Call OI อย่างเดียว; ดู wall interaction + M5/M15 BOS/failed breakout แล้วเล่นตาม price response",
            "strength": 0.5 + (0.2 if up_break else 0.0),
        })
    if put is not None and put > 0:
        events.append({
            "role": "PUT_SIDE_PLAYERS",
            "observed": f"Put OI +{put:,.0f}",
            "hypothesis": "มีการเพิ่ม exposure ฝั่ง Put แต่ยังแยกไม่ได้ว่าเปิดซื้อหรือเขียน Put",
            "read": "ถ้าราคาหลุด put wall และ M5/M15 ทำ downside structure → bearish/hedging-pressure hypothesis แข็งแรงขึ้น; ถ้าราคา reject แล้ว reclaim → put absorption/support hypothesis เด่นขึ้น",
            "counter_game": "ใช้ reaction ที่ put wall เป็นตัวแยกสองเกม แทนการตีความ Put OI ว่า bearish โดยอัตโนมัติ",
            "strength": 0.5 + (0.2 if down_break else 0.0),
        })

    if call is not None and put is not None and call > 0 and put > 0:
        events.append({
            "role": "TWO_SIDED_POSITIONING",
            "observed": f"Call OI +{call:,.0f} / Put OI +{put:,.0f}",
            "hypothesis": "ทั้งสองฝั่งเพิ่ม exposure; อาจเป็นการสร้าง range, hedge หรือเดิมพัน volatility",
            "read": f"ต้องใช้เส้นทางราคาเป็นตัวตัดสิน: M5={m5.get('bos')} / M15={m15.get('bos')}",
            "counter_game": "อย่าเลือก direction จาก OI รวม; ให้ trade เมื่อ price resolves ผ่าน wall และ structure ตามทิศนั้น",
            "strength": 0.65,
        })
    return events


def build_market_psychology(parsed: dict[str, Any]) -> dict[str, Any]:
    """Return observable-mechanism hypotheses for the current snapshot."""
    current = _n(parsed.get("cfd_price") or parsed.get("future_price"))
    technical = _technical_state(parsed)
    oi = _oi_events(parsed)
    gex = _gex(parsed)
    dealer = _dealer_hypothesis(gex, technical, current)
    players = _player_hypotheses(oi, technical, current, gex)

    m5, m15 = technical.get("m5") or {}, technical.get("m15") or {}
    squeeze = {
        "status": "WATCH",
        "score": 0,
        "evidence": [],
        "definition": "proxy: wall break + structure break + range expansion + negative gamma; not a direct short-squeeze/long-squeeze measurement",
    }
    if gex.get("net_gex") is not None and gex["net_gex"] < 0:
        squeeze["score"] += 1; squeeze["evidence"].append("negative_gamma")
    if m5.get("range", {}).get("range_expansion") or m15.get("range", {}).get("range_expansion"):
        squeeze["score"] += 1; squeeze["evidence"].append("range_expansion")
    if "bullish_bos" in str(m5.get("bos")) or "bearish_bos" in str(m5.get("bos")):
        squeeze["score"] += 1; squeeze["evidence"].append("m5_bos")
    if "bullish_bos" in str(m15.get("bos")) or "bearish_bos" in str(m15.get("bos")):
        squeeze["score"] += 1; squeeze["evidence"].append("m15_bos")
    if current is not None and ((gex.get("call_wall") is not None and current > gex["call_wall"]) or (gex.get("put_wall") is not None and current < gex["put_wall"])):
        squeeze["score"] += 1; squeeze["evidence"].append("wall_break")
    squeeze["status"] = "CONFIRMED_PROXY" if squeeze["score"] >= 4 else "DEVELOPING" if squeeze["score"] >= 2 else "NOT_CONFIRMED"
    squeeze["already_broke_wall"] = "wall_break" in squeeze["evidence"]

    return {
        "version": "market-psychology-v1",
        "status": "AVAILABLE" if current is not None else "PARTIAL",
        "current_price": current,
        "dealer": dealer,
        "players": players,
        "squeeze": squeeze,
        "technical": technical,
        "oi": oi,
        "mechanism_rule": "observable evidence → competing hypothesis → price-based invalidation → counter-game; never claim hidden intent",
    }
