"""Deterministic ranking of pending trade scenarios."""
from __future__ import annotations
from typing import Any

_ROUTE_FAMILY = {
    "BUY_SUPPORT": "LIMIT",
    "SELL_REJECTION": "LIMIT",
    "BUY_BREAKOUT": "STOP",
    "SELL_BREAKDOWN": "STOP",
}

def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

def _bias(state: dict[str, Any]) -> str:
    decision = state.get("decision") or {}
    return str(
        decision.get("structural_bias")
        or (((state.get("decision_framework") or {}).get("steps") or {})
            .get("1_market_state") or {}).get("htf_structure")
        or "mixed"
    ).upper()

def _score_route(route: dict[str, Any], state: dict[str, Any]) -> tuple[float, list[str]]:
    name = str(route.get("route") or "").upper()
    side = str(route.get("side") or "").upper()
    reasons: list[str] = []
    if not route.get("pending_order_ready"):
        return -100.0, ["ไม่มี Entry/SL/TP geometry ครบ"]
    if not route.get("worthwhile", True):
        return -50.0, ["เป้าหมายแรกยังไม่ถึง 1R"]

    rr = [float(x) for x in (route.get("rr") or []) if _n(x) is not None]
    best_rr = max(rr) if rr else 0.0
    score = min(25.0, 10.0 + best_rr * 4.0) if best_rr >= 1.0 else -20.0
    reasons.append(f"RR สูงสุด {best_rr:.2f}R" if best_rr else "ไม่มี RR ที่ใช้ได้")

    state_name = str(route.get("state") or "").upper()
    state_score = {
        "CONFIRMED": 22.0, "TRIGGERED_WAIT_CONFIRMATION": 14.0,
        "TRIGGERED": 14.0, "IN_ZONE": 10.0, "APPROACHING": 8.0, "ARMED": 5.0,
    }.get(state_name, 0.0)
    score += state_score
    if state_score:
        reasons.append(f"สถานะ {state_name}")

    bias = _bias(state)
    if bias == "BULLISH":
        if side.startswith("LONG"):
            score += 8.0; reasons.append("สอดคล้องกับโครงสร้างขาขึ้น")
        elif side.startswith("SHORT"):
            score -= 5.0; reasons.append("สวนโครงสร้างขาขึ้น")
    elif bias == "BEARISH":
        if side.startswith("SHORT"):
            score += 8.0; reasons.append("สอดคล้องกับโครงสร้างขาลง")
        elif side.startswith("LONG"):
            score -= 5.0; reasons.append("สวนโครงสร้างขาลง")

    gamma = ((state.get("market_state") or {}).get("gamma") or {})
    net_gex = _n(gamma.get("net_gex")) if isinstance(gamma, dict) else None
    if net_gex is None:
        raw_gamma = state.get("gamma") or {}
        net_gex = _n(raw_gamma.get("net_gex")) if isinstance(raw_gamma, dict) else None
    family = _ROUTE_FAMILY.get(name)
    if net_gex is not None:
        if net_gex > 0 and family == "LIMIT":
            score += 8.0; reasons.append("Positive Gamma หนุนการเล่นขอบกรอบ")
        elif net_gex > 0 and family == "STOP":
            score -= 2.0; reasons.append("Positive Gamma ทำให้การไล่เบรกต้องระวัง")
        elif net_gex < 0 and family == "STOP":
            score += 8.0; reasons.append("Negative Gamma หนุนการตามแรง")
        elif net_gex < 0 and family == "LIMIT":
            score -= 2.0; reasons.append("Negative Gamma ทำให้รับสวนแรงต้องระวัง")

    flow = state.get("order_flow") or state.get("flow") or {}
    put_change = _n(flow.get("delta_oi_put", flow.get("oi_change_put")))
    call_change = _n(flow.get("delta_oi_call", flow.get("oi_change_call")))
    if put_change is not None and call_change is not None:
        if put_change > call_change and side.startswith("LONG"):
            score += 4.0; reasons.append("Put OI เพิ่มมากกว่า Call")
        elif call_change > put_change and side.startswith("SHORT"):
            score += 4.0; reasons.append("Call OI เพิ่มมากกว่า Put")

    current = _n((state.get("price") or {}).get("cfd"))
    trigger = _n(route.get("trigger"))
    if current is not None and trigger is not None:
        distance = abs(current - trigger)
        score += max(0.0, 6.0 - min(6.0, distance / 5.0))
        if distance <= 5.0:
            reasons.append("อยู่ใกล้ trigger")
    return round(score, 2), reasons[:4]

def rank_trade_routes(routes: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
    ranked = []
    for route in routes:
        score, reasons = _score_route(route, state)
        ranked.append({
            "route": str(route.get("route") or "").upper(),
            "order_type": route.get("order_type"),
            "side": route.get("side"),
            "score": score,
            "worthwhile": bool(route.get("worthwhile", True)),
            "pending_order_ready": bool(route.get("pending_order_ready")),
            "rr": list(route.get("rr") or [])[:5],
            "reasons": reasons,
        })
    ranked.sort(key=lambda x: x["score"], reverse=True)
    eligible = [x for x in ranked if x["pending_order_ready"] and x["worthwhile"]]
    best = eligible[0] if eligible else None
    return {
        "version": "trade-plan-ranking-v1",
        "best_route": best["route"] if best else None,
        "best_score": best["score"] if best else None,
        "ranking": ranked,
        "alternatives": eligible[1:3],
        "selection_reason": " | ".join(best["reasons"]) if best else "ไม่มี setup ที่ผ่าน geometry และ 1R ขั้นต่ำ",
        "selection_policy": [
            "เปรียบเทียบ BUY_LIMIT / SELL_LIMIT / BUY_STOP / SELL_STOP ก่อนเลือก",
            "1R เป็น minimum gate ไม่ใช่คะแนนทั้งหมด",
            "Gamma regime ใช้เป็นน้ำหนัก ไม่ใช่สัญญาณเดี่ยว",
            "OI ใช้ประกอบ ไม่ใช้ระบุ buyer/seller",
            "ถ้าไม่มี setup ที่คุ้ม ให้ WAIT แทนการฝืนเลือกฝั่ง",
        ],
    }

__all__ = ["rank_trade_routes"]
