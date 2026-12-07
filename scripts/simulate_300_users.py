"""Synthetic 20-round user feedback simulation.

This is not real customer research. It stress-tests the USD-only news contract
with 20 deterministic market/news scenarios and 300 personas per round.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from intelligence.news.usd_filter import is_usd_news
from src.news_event import format_news_event_alert
from src.macro_causality import build_macro_event_causality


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


def _base_parsed(price: float, *, support: float = 4275.0, resistance: float = 4325.0,
                 net_gex: float = -42_500_000, iv: float = 24.8,
                 iv_change: float = 1.4, call_change: float = 1840,
                 put_change: float = 2910, m5_close: float | None = None,
                 m5_prev: float | None = None) -> dict[str, Any]:
    return {
        "cfd_price": price,
        "future_price": price + 2.9,
        "basis_diff": 2.9,
        "vol": iv,
        "dte": 0.42,
        "observed_at": "2026-12-08T03:45:00+00:00",
        "technical_context": {
            "timeframes": {
                "m5": {
                    "close": m5_close,
                    "previous_close": m5_prev,
                }
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {
                    "net_gex": net_gex,
                    "put_wall": support,
                    "call_wall": resistance,
                },
                "levels": {
                    "support_current": support,
                    "resistance_current": resistance,
                },
                "volatility": {
                    "iv": iv,
                    "iv_change_1h": iv_change,
                },
                "decision": {"structural_bias": "BEARISH"},
                "flow": {
                    "oi_change_call": call_change,
                    "oi_change_put": put_change,
                },
            }
        },
    }


def _action(name: str, event_kind: str, actual: str | None, forecast: str | None,
            previous: str | None, headline: str, phase: str = "RELEASE",
            priority: str = "CRITICAL", currency: str = "USD",
            gold_bias: str = "POTENTIALLY_NEGATIVE",
            wages: tuple[str | None, str | None] = (None, None)) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event_key": f"ff|{name}|2026-12-08T03:45:00+00:00|{phase}",
        "external_id": f"ff-{name.lower().replace(' ', '-')}",
        "event_phase": phase,
        "event_type": "SCHEDULED_CALENDAR",
        "event_kind": event_kind,
        "headline": f"{currency} — {name}",
        "source": "Forex Factory",
        "event_time": "2026-12-08T03:45:00+00:00",
        "event_priority": priority,
        "news_score": 94,
        "novelty": "NEW",
        "gold_bias": gold_bias,
        "why_it_matters": "ตัวเลขสหรัฐมีผลต่อเส้นทางดอกเบี้ย USD และทอง",
        "actual": actual,
        "forecast": forecast,
        "previous": previous,
        "minutes_to_event": 0,
    }
    if wages[0] is not None or wages[1] is not None:
        row["wage_actual"] = wages[0]
        row["wage_forecast"] = wages[1]
    return row


def build_scenarios() -> list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]]:
    scenarios = [
        ("CPI hot / bearish confirmed", _base_parsed(4268, m5_close=4268, m5_prev=4297), _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI"), {"verdict": "CONFIRMED"}),
        ("CPI hot / price contradiction", _base_parsed(4330, m5_close=4330, m5_prev=4297), _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI"), {"verdict": "CONTRADICTED"}),
        ("CPI soft / bullish confirmed", _base_parsed(4332, m5_close=4332, m5_prev=4297, net_gex=22_000_000), _action("CPI", "CPI", "2.4", "2.7", "2.9", "CPI", gold_bias="POTENTIALLY_SUPPORTIVE"), {"verdict": "CONFIRMED"}),
        ("CPI near forecast / flat", _base_parsed(4297, m5_close=4298, m5_prev=4297), _action("CPI", "CPI", "2.7", "2.7", "2.7", "CPI", gold_bias="MIXED"), {"verdict": "UNCONFIRMED"}),
        ("NFP strong / bearish", _base_parsed(4262, m5_close=4262, m5_prev=4297, net_gex=-55_000_000), _action("NFP", "NFP", "250000", "180000", "165000", "Nonfarm Payrolls"), {"verdict": "CONFIRMED"}),
        ("NFP weak / bullish", _base_parsed(4331, m5_close=4331, m5_prev=4297), _action("NFP", "NFP", "95000", "180000", "165000", "Nonfarm Payrolls", gold_bias="POTENTIALLY_SUPPORTIVE"), {"verdict": "CONFIRMED"}),
        ("Unemployment rises / bullish", _base_parsed(4328, m5_close=4328, m5_prev=4297), _action("Unemployment Rate", "UNEMPLOYMENT", "4.5", "4.1", "4.1", "Unemployment Rate", gold_bias="POTENTIALLY_SUPPORTIVE"), {"verdict": "CONFIRMED"}),
        ("NFP strong / wages weak / mixed", _base_parsed(4295, m5_close=4295, m5_prev=4297), _action("NFP", "NFP", "210000", "180000", "165000", "Nonfarm Payrolls", gold_bias="MIXED", wages=("0.1", "0.3")), {"verdict": "UNCONFIRMED"}),
        ("Core CPI hot", _base_parsed(4269, m5_close=4269, m5_prev=4297), _action("Core CPI", "CORE_PCE", "0.4", "0.3", "0.2", "Core CPI"), {"verdict": "CONFIRMED"}),
        ("FOMC hawkish hold", _base_parsed(4267, m5_close=4267, m5_prev=4297), _action("FOMC Rate Decision", "FED", "4.00", "3.75", "4.00", "FOMC Rate Decision"), {"verdict": "CONFIRMED"}),
        ("FOMC dovish surprise", _base_parsed(4333, m5_close=4333, m5_prev=4297, net_gex=18_000_000), _action("FOMC Rate Decision", "FED", "3.50", "3.75", "4.00", "FOMC Rate Decision", gold_bias="POTENTIALLY_SUPPORTIVE"), {"verdict": "CONFIRMED"}),
        ("FOMC in line / whipsaw", _base_parsed(4298, m5_close=4298, m5_prev=4297), _action("FOMC Rate Decision", "FED", "3.75", "3.75", "4.00", "FOMC Rate Decision", gold_bias="MIXED"), {"verdict": "UNCONFIRMED"}),
        ("PPI hot / CPI soft same window", _base_parsed(4310, m5_close=4310, m5_prev=4297), _action("PPI", "PPI", "1.1", "0.7", "0.5", "PPI"), {"verdict": "PARTIAL"}),
        ("Retail sales hot", _base_parsed(4280, m5_close=4280, m5_prev=4297), _action("Retail Sales", "CONSUMPTION", "0.8", "0.4", "0.2", "Retail Sales"), {"verdict": "PARTIAL"}),
        ("GDP miss / bullish", _base_parsed(4327, m5_close=4327, m5_prev=4297), _action("GDP", "GROWTH", "1.2", "2.0", "1.8", "GDP", gold_bias="POTENTIALLY_SUPPORTIVE"), {"verdict": "CONFIRMED"}),
        ("Negative Gamma shock", _base_parsed(4248, support=4250, resistance=4340, net_gex=-90_000_000, iv=31.0, iv_change=4.8, m5_close=4248, m5_prev=4297), _action("CPI", "CPI", "3.2", "2.7", "2.9", "CPI"), {"verdict": "CONFIRMED"}),
        ("Positive Gamma fade", _base_parsed(4301, support=4275, resistance=4325, net_gex=75_000_000, iv=18.2, iv_change=-1.2, m5_close=4301, m5_prev=4297), _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI"), {"verdict": "PARTIAL"}),
        ("Liquidity sweep / false break", _base_parsed(4330, support=4275, resistance=4325, net_gex=-15_000_000, m5_close=4330, m5_prev=4297), _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI"), {"verdict": "CONTRADICTED"}),
        ("High IV / low price response", _base_parsed(4299, iv=34.0, iv_change=6.0, m5_close=4299, m5_prev=4297), _action("CPI", "CPI", "3.0", "2.7", "2.9", "CPI"), {"verdict": "UNCONFIRMED"}),
        ("Non-USD noise must be excluded", _base_parsed(4300, m5_close=4300, m5_prev=4299), {
            "headline": "EUR — ECB Rate Decision",
            "source": "Forex Factory",
            "currency": "EUR",
            "event_phase": "RELEASE",
            "event_type": "SCHEDULED_CALENDAR",
            "actual": "2.50",
            "forecast": "2.50",
            "previous": "2.75",
            "event_time": "2026-12-08T03:45:00+00:00",
            "event_priority": "CRITICAL",
            "gold_bias": "UNKNOWN",
        }, {"filtered": True}),
    ]
    assert len(scenarios) == 20
    return scenarios


def _score(persona: Persona, text: str, action: dict[str, Any], expected: dict[str, Any], parsed: dict[str, Any]) -> tuple[int, list[str]]:
    score = 100
    complaints: list[str] = []

    raw_internal = (
        "HAWKISH_PRESSURE",
        "DOVISH_PRESSURE",
        "POTENTIALLY_NEGATIVE",
        "POTENTIALLY_SUPPORTIVE",
    )
    required_human = ("ตีความข่าว", "Policy path", "News verdict", "Option Walls", "OI flow")
    if any(token in text for token in raw_internal):
        score -= 25
        complaints.append("พบ enum ภายในใน customer copy")
    if not all(token in text for token in required_human):
        score -= 20
        complaints.append("ข่าวยังไม่ครบชั้นเหตุผล/ผลกระทบ/ราคา/OI")
    if "Negative Gamma" not in text:
        score -= 8
        complaints.append("ไม่เห็น gamma regime")
    if "IV" not in text:
        score -= 5
        complaints.append("ไม่เห็น volatility context")
    verdict = "UNKNOWN"
    for label in ("CONFIRMED", "PARTIAL", "CONTRADICTED", "UNCONFIRMED"):
        if f"News verdict: {label}" in text:
            verdict = label
            break
    if expected.get("verdict") and verdict != expected["verdict"]:
        score -= 18
        complaints.append(f"verdict {verdict} ไม่ตรง expected {expected['verdict']}")

    if persona.priority == "news" and "M5" not in text:
        score -= 8
        complaints.append("news trader ต้องการ M5 reaction")
    if persona.priority == "risk" and "headline" not in text.lower():
        score -= 8
        complaints.append("risk gate ยังไม่เตือนเรื่อง headline")
    if persona.priority == "execution" and "Action:" not in text:
        score -= 8
        complaints.append("execution user ต้องการ action ชัด")
    if persona.experience == "new" and any(x in text for x in raw_internal):
        score -= 10
        complaints.append("ผู้ใช้ใหม่เห็น enum ระบบ")
    if persona.priority == "oi" and "OI flow:" not in text:
        score -= 8
        complaints.append("OI specialist ต้องการ flow ที่อ่านได้")
    if persona.mobile and len(text) > 3000:
        score -= 8
        complaints.append("mobile alert ยาวเกิน")

    return max(0, score), complaints


def run_simulation() -> dict[str, Any]:
    users = build_personas()
    all_scores: list[int] = []
    complaints = Counter()
    feature_requests = Counter()
    rounds: list[dict[str, Any]] = []

    for index, (name, parsed, action, expected) in enumerate(build_scenarios(), start=1):
        if expected.get("filtered"):
            filtered_ok = not is_usd_news(action)
            round_score = 100 if filtered_ok else 20
            round_complaints = [] if filtered_ok else ["non-USD calendar escaped the USD gate"]
            rounds.append({
                "round": index,
                "scenario": name,
                "users": len(users),
                "average_score": round_score,
                "lowest": round_score,
                "pass_80": len(users) if filtered_ok else 0,
                "top_complaints": round_complaints,
            })
            all_scores.extend([round_score] * len(users))
            continue

        action["macro_causality"] = build_macro_event_causality(action, parsed)
        text = format_news_event_alert(action, parsed)
        scores: list[int] = []
        round_complaints = Counter()
        for user in users:
            score, issues = _score(user, text, action, expected, parsed)
            scores.append(score)
            all_scores.append(score)
            round_complaints.update(issues)
            if user.priority == "execution":
                feature_requests["show pending order beside news risk"] += 1
            if user.mobile:
                feature_requests["compact mobile-first news alert"] += 1
            if user.priority == "oi":
                feature_requests["show strike-level OI change beside each wall"] += 1
            if user.priority == "evidence":
                feature_requests["show source/evidence trail without extra prose"] += 1
            if user.priority == "news":
                feature_requests["show explicit T+5/T+30 verdict beside macro path"] += 1
        rounds.append({
            "round": index,
            "scenario": name,
            "users": len(users),
            "average_score": round(sum(scores) / len(scores), 2),
            "lowest": min(scores),
            "pass_80": sum(s >= 80 for s in scores),
            "top_complaints": round_complaints.most_common(5),
        })
        complaints.update(round_complaints)

    return {
        "rounds": len(rounds),
        "users_per_round": len(users),
        "total_user_runs": len(all_scores),
        "average_score": round(sum(all_scores) / len(all_scores), 2),
        "pass_80": sum(s >= 80 for s in all_scores),
        "pass_70": sum(s >= 70 for s in all_scores),
        "lowest": min(all_scores),
        "highest": max(all_scores),
        "top_complaints": complaints.most_common(12),
        "feature_requests": feature_requests.most_common(10),
        "round_results": rounds,
    }


if __name__ == "__main__":
    result = run_simulation()
    print("20-ROUND x 300-USER SYNTHETIC FEEDBACK SIMULATION")
    print(f"rounds={result['rounds']} users_per_round={result['users_per_round']} total_runs={result['total_user_runs']}")
    print(f"average={result['average_score']} pass>=80={result['pass_80']} pass>=70={result['pass_70']} range={result['lowest']}..{result['highest']}")
    print("\\nROUND RESULTS")
    for row in result["round_results"]:
        print(f"- R{row['round']:02d} {row['scenario']}: avg={row['average_score']} low={row['lowest']} pass80={row['pass_80']}")
    print("\\nTOP COMPLAINTS")
    for item, count in result["top_complaints"]:
        print(f"- {count} users: {item}")
    print("\\nFEATURE REQUESTS")
    for item, count in result["feature_requests"]:
        print(f"- {count} users: {item}")
