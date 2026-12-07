"""Synthetic 300-user product feedback simulation.

This is not real customer research. It stress-tests the customer contract using
300 deterministic personas across the four product layers:
Gamma/OI, analysis+news, trade plan, and delivery/readability.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections import Counter
from typing import Any

from src.news_event import format_news_event_alert


@dataclass(frozen=True)
class Persona:
    kind: str
    priority: str
    mobile: bool
    experience: str


PERSONA_TYPES = (
    ("Beginner", "clarity", True, "new"),
    ("OI Specialist", "oi", False, "expert"),
    ("Technical Trader", "price", False, "experienced"),
    ("Macro Trader", "news", False, "experienced"),
    ("News Scalper", "news", True, "experienced"),
    ("M5 Scalper", "execution", True, "experienced"),
    ("Swing Trader", "context", False, "experienced"),
    ("Risk Averse", "risk", True, "experienced"),
    ("Aggressive Trader", "execution", True, "experienced"),
    ("Mobile Reader", "readability", True, "new"),
    ("Content Reader", "story", True, "new"),
    ("Systematic Trader", "evidence", False, "expert"),
)


def build_personas() -> list[Persona]:
    users: list[Persona] = []
    for kind, priority, mobile, experience in PERSONA_TYPES:
        for _ in range(25):
            users.append(Persona(kind, priority, mobile, experience))
    assert len(users) == 300
    return users


def _fixture() -> tuple[dict[str, Any], dict[str, Any]]:
    parsed = {
        "cfd_price": 4297.20,
        "future_price": 4300.10,
        "basis_diff": 2.90,
        "vol": 24.8,
        "dte": 0.42,
        "observed_at": "2026-12-08T03:45:00+00:00",
        "raw_series": {
            "market_state": {
                "gamma": {
                    "net_gex": -42_500_000,
                    "put_wall": 4275,
                    "call_wall": 4325,
                },
                "levels": {
                    "support_current": 4275,
                    "resistance_current": 4325,
                    "gamma_wall_up_next": 4340,
                    "gamma_wall_down_next": 4260,
                },
                "volatility": {"iv": 24.8, "iv_change_1h": 2.1},
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bearish"},
                },
                "decision": {
                    "structural_bias": "BEARISH",
                    "options_context": {
                        "oi": {"activity": "MIXED_ACTIVITY"},
                    },
                },
                "flow": {
                    "oi_change_call": 1840,
                    "oi_change_put": 2910,
                },
                "price": {"cfd": 4297.20},
                "path": {"current_price": 4297.20},
            },
            "strike_rows": [
                {"strike_cfd": 4275, "oiPutChange": 2910},
                {"strike_cfd": 4325, "oiCallChange": 1840},
            ],
            "market_psychology": {"status": "VALID"},
        },
    }
    action = {
        "event_key": "ff|cpi|2026-12-08T03:45:00+00:00|RELEASE",
        "external_id": "ff-cpi-20261208",
        "event_phase": "RELEASE",
        "headline": "USD — CPI",
        "source": "Forex Factory",
        "event_time": "2026-12-08T03:45:00+00:00",
        "event_priority": "CRITICAL",
        "news_score": 94,
        "novelty": "NEW",
        "gold_bias": "POTENTIALLY_NEGATIVE",
        "why_it_matters": "เงินเฟ้อมีผลต่อคาดการณ์ดอกเบี้ยและ USD",
        "actual": "3.0",
        "forecast": "2.7",
        "previous": "2.9",
        "minutes_to_event": 0,
        "macro_causality": {
            "surprise": {"direction": "HOTTER", "strength": "STRONG"},
            "policy": {"bias": "MORE_HAWKISH"},
            "gold": {"fundamental_bias": "NEGATIVE"},
            "transmission": "ตัวเลขเงินเฟ้อสูงกว่าคาดเพิ่มแรงกดดันต่อเส้นทางดอกเบี้ย",
        },
    }
    return parsed, action


def _score(persona: Persona, news_text: str, parsed: dict[str, Any]) -> tuple[int, list[str]]:
    score = 100
    complaints: list[str] = []
    raw = parsed["raw_series"]
    state = raw["market_state"]

    # Four product layers: Gamma/OI, analysis+news, trade plan, delivery/readability.
    checks = {
        "gamma_oi": all(k in state["gamma"] for k in ("net_gex", "put_wall", "call_wall"))
        and "oi_change_call" in state["flow"] and "oi_change_put" in state["flow"],
        "analysis_news": all(term in news_text for term in ("RELEASE", "Actual", "IV", "Net GEX", "Option Walls")),
        "delivery": len(news_text) <= 3900 and "<b>" in news_text,
        "uncertainty": "headline" in news_text.lower() or "อย่า trade headline" in news_text,
    }
    if not checks["gamma_oi"]:
        score -= 25
        complaints.append("หา Gamma/OI facts ไม่ครบ")
    if not checks["analysis_news"]:
        score -= 25
        complaints.append("ข่าวไม่เชื่อมกับ market context")
    if not checks["delivery"]:
        score -= 20
        complaints.append("Telegram message อ่าน/ส่งยาก")
    if not checks["uncertainty"]:
        score -= 15
        complaints.append("กลัวระบบฟันธงจากข่าวเกินไป")

    if persona.priority == "news" and "M5" not in news_text:
        score -= 10
        complaints.append("news trader ต้องการ M5 reaction ชัดกว่านี้")
    if persona.experience == "new" and "POTENTIALLY_" in news_text:
        score -= 10
        complaints.append("เห็น enum ภายในระบบแทนคำอธิบายภาษาคน")
    if persona.priority == "execution" and "Action:" not in news_text:
        score -= 10
        complaints.append("ต้องการ action ที่สั้นและชัด")
    if persona.priority == "risk" and "อย่า trade headline" not in news_text:
        score -= 10
        complaints.append("risk gate ยังไม่เด่นพอ")
    if persona.mobile and len(news_text) > 2200:
        score -= 8
        complaints.append("ข้อความยาวเกินสำหรับมือถือ")
    if persona.priority == "clarity" and any(x in news_text for x in ("macro_causality", "impact_tier")):
        score -= 5
        complaints.append("ศัพท์ระบบโผล่ใน customer copy")
    return max(0, score), complaints


def run_simulation() -> dict[str, Any]:
    parsed, action = _fixture()
    news_text = format_news_event_alert(action, parsed)
    users = build_personas()

    scores: list[int] = []
    complaints = Counter()
    requests = Counter()
    by_persona: dict[str, list[int]] = {}

    for user in users:
        score, issues = _score(user, news_text, parsed)
        scores.append(score)
        by_persona.setdefault(user.kind, []).append(score)
        complaints.update(issues)
        if user.priority == "execution":
            requests["show pending order beside news risk"] += 1
        if user.mobile:
            requests["compact mobile-first news alert"] += 1
        if user.priority == "oi":
            requests["show strike-level OI change beside each wall"] += 1
        if user.priority == "evidence":
            requests["show source/evidence trail without extra prose"] += 1

    avg = sum(scores) / len(scores)
    result = {
        "users": len(users),
        "persona_types": len(PERSONA_TYPES),
        "average_score": round(avg, 2),
        "pass_80": sum(x >= 80 for x in scores),
        "pass_70": sum(x >= 70 for x in scores),
        "lowest": min(scores),
        "highest": max(scores),
        "top_complaints": complaints.most_common(10),
        "feature_requests": requests.most_common(10),
        "persona_scores": {
            name: round(sum(values) / len(values), 2)
            for name, values in by_persona.items()
        },
    }
    return result


if __name__ == "__main__":
    result = run_simulation()
    print("300-USER SYNTHETIC FEEDBACK SIMULATION")
    print(f"users={result['users']} persona_types={result['persona_types']}")
    print(f"average={result['average_score']} pass>=80={result['pass_80']} pass>=70={result['pass_70']}")
    print(f"range={result['lowest']}..{result['highest']}")
    print("\nPERSONAS")
    for name, score in result["persona_scores"].items():
        print(f"- {name}: {score}")
    print("\nTOP COMPLAINTS")
    for complaint, count in result["top_complaints"]:
        print(f"- {count} users: {complaint}")
    print("\nFEATURE REQUESTS")
    for request, count in result["feature_requests"]:
        print(f"- {count} users: {request}")
