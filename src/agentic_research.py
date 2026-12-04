"""GOLD OI BOT V3.2 agentic research harness.

This module adds an evidence-first research layer without taking ownership of
market truth or execution. Every signal card is deterministic and source-bound.
LLMs can consume these cards later, but they cannot fabricate prices, GEX, OI
direction, or execution levels.

V3.2 state machine:
Evidence Packet -> Information Agents -> Scenario Tree -> Skeptical Evaluator

Execution remains owned by the existing deterministic trade-plan + risk gates.
The harness is currently SHADOW_ONLY.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Any, Iterable


VERSION = "agentic-research-v1"
SHADOW_MODE = "SHADOW_ONLY"


def _n(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _upper(value: Any) -> str:
    return _text(value).upper()


def _stable_id(prefix: str, payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{prefix}_{sha256(raw.encode('utf-8')).hexdigest()[:12]}"


def _state(parsed: dict[str, Any]) -> dict[str, Any]:
    return (parsed.get("raw_series") or {}).get("market_state") or {}


def _runtime_ok(runtime_quality: dict[str, Any] | None) -> bool:
    if not runtime_quality:
        return True
    return bool(runtime_quality.get("delivery_allowed", True))


@dataclass(frozen=True)
class SignalCard:
    card_id: str
    agent: str
    domain: str
    state: str
    claim: str
    mechanism: str
    evidence_refs: tuple[str, ...] = ()
    quality: str = "OBSERVED"
    status: str = "READY"
    limitations: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    name: str
    direction: str
    trigger: dict[str, Any]
    mechanism: str
    target: Any = None
    invalidation: dict[str, Any] | None = None
    status: str = "ARMED"
    evidence_refs: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class InformationAgent:
    name = "base"
    domain = "general"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        raise NotImplementedError


class PriceAgent(InformationAgent):
    name = "price"
    domain = "price"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        p = packet["price"]
        g = packet["gamma"]
        current = _n(p.get("cfd"))
        call_wall = _n(g.get("call_wall"))
        put_wall = _n(g.get("put_wall"))
        cards: list[SignalCard] = []

        if current is None:
            return cards

        if put_wall is not None and current <= put_wall:
            claim = f"CFD {_fmt(current)} อยู่ที่/ใต้ Put Wall {_fmt(put_wall)}"
            state = "AT_OR_BELOW_PUT_WALL"
            mechanism = "price is interacting with the lower observed structural node"
        elif call_wall is not None and current >= call_wall:
            claim = f"CFD {_fmt(current)} อยู่ที่/เหนือ Call Wall {_fmt(call_wall)}"
            state = "AT_OR_ABOVE_CALL_WALL"
            mechanism = "price is interacting with the upper observed structural node"
        elif put_wall is not None and call_wall is not None:
            claim = f"CFD {_fmt(current)} อยู่ระหว่าง Put Wall {_fmt(put_wall)} และ Call Wall {_fmt(call_wall)}"
            state = "BETWEEN_WALLS"
            mechanism = "price is inside the observed structural range; chasing the middle is lower quality"
        else:
            claim = f"CFD อยู่ที่ {_fmt(current)}"
            state = "PRICE_ONLY"
            mechanism = "price location is available but structural walls are incomplete"

        refs = tuple(x for x in packet["refs_by_domain"].get("price", ()) if x)
        cards.append(_card(self, state, claim, mechanism, refs))
        return cards


class GammaAgent(InformationAgent):
    name = "gamma"
    domain = "gamma"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        g = packet["gamma"]
        net_gex = _n(g.get("net_gex"))
        current = _n(packet["price"].get("cfd"))
        cards: list[SignalCard] = []

        if net_gex is not None:
            if net_gex < 0:
                state = "NEGATIVE_GAMMA"
                mechanism = "negative modeled gamma can amplify moves when price leaves important levels"
                claim = f"Net GEX = {_fmt(net_gex, 0)}"
            elif net_gex > 0:
                state = "POSITIVE_GAMMA"
                mechanism = "positive modeled gamma can damp movement around important levels"
                claim = f"Net GEX = {_fmt(net_gex, 0)}"
            else:
                state = "NEAR_ZERO_GAMMA"
                mechanism = "modeled gamma is near zero, so the gamma mechanism is less directional"
                claim = "Net GEX is near zero"
            refs = tuple(packet["refs_by_domain"].get("gamma", ()))
            cards.append(_card(self, state, claim, mechanism, refs, quality="DERIVED_FROM_CHAIN"))

        call_wall = _n(g.get("call_wall"))
        put_wall = _n(g.get("put_wall"))
        if current is not None and call_wall is not None and put_wall is not None:
            upper_gap = call_wall - current
            lower_gap = current - put_wall
            closer = "CALL_WALL" if upper_gap < lower_gap else "PUT_WALL"
            claim = f"ราคาอยู่ใกล้ {closer} มากกว่า: Call {_fmt(call_wall)} / Put {_fmt(put_wall)}"
            cards.append(
                _card(
                    self,
                    "WALL_PROXIMITY",
                    claim,
                    "nearest observed gamma wall defines the first structural decision point",
                    refs=("evidence_gamma_walls",),
                    quality="OBSERVED",
                )
            )

        return cards


class VolatilityAgent(InformationAgent):
    name = "volatility"
    domain = "volatility"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        v = packet["volatility"]
        parts = []
        iv = _n(v.get("iv"))
        skew = _n(v.get("skew"))
        dte = _n(v.get("dte"))
        if iv is not None:
            parts.append(f"IV {_fmt(iv)}%")
        if skew is not None:
            parts.append(f"Put-Call IV skew {_fmt(skew)}")
        if dte is not None:
            parts.append(f"DTE {_fmt(dte)}")

        if not parts:
            return []

        if skew is not None and skew > 0:
            state = "PUT_SKEW_PREMIUM"
            mechanism = "puts carry higher implied volatility at the measured point"
        elif skew is not None and skew < 0:
            state = "CALL_SKEW_PREMIUM"
            mechanism = "calls carry higher implied volatility at the measured point"
        else:
            state = "VOL_SURFACE"
            mechanism = "volatility context is descriptive; it does not create direction alone"

        return [
            _card(
                self,
                state,
                " | ".join(parts),
                mechanism,
                tuple(packet["refs_by_domain"].get("volatility", ())),
                quality="OBSERVED",
            )
        ]


class FlowAgent(InformationAgent):
    name = "flow"
    domain = "flow"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        f = packet["flow"]
        put_change = _n(f.get("oi_change_put"))
        call_change = _n(f.get("oi_change_call"))
        churn = _n(f.get("churn"))
        delta = _n(f.get("net_delta_exposure"))
        parts = []

        if put_change is not None or call_change is not None:
            parts.append(f"OI change Put {_fmt(put_change, 0)} / Call {_fmt(call_change, 0)}")
        if churn is not None:
            parts.append(f"Churn {_fmt(churn)}")
        if delta is not None:
            parts.append(f"Net delta exposure {_fmt(delta, 0)}")

        if not parts:
            return []

        return [
            _card(
                self,
                "POSITIONING_ACTIVITY",
                " | ".join(parts),
                "OI and positioning describe activity; without classified trade side they do not prove buy/sell aggression",
                tuple(packet["refs_by_domain"].get("flow", ())),
                quality="OBSERVED",
                limitations=("OI activity is not identical to aggressor direction.",),
            )
        ]


class MacroEventAgent(InformationAgent):
    name = "macro_event"
    domain = "macro"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        macro = packet["macro"]
        news = packet["news"]
        cards: list[SignalCard] = []
        bias = _upper(macro.get("macro_bias") or macro.get("bias"))
        if bias:
            cards.append(
                _card(
                    self,
                    "MACRO_REGIME",
                    f"Macro state = {bias}",
                    "macro is a context channel and must agree with observed price response before it gains directional weight",
                    tuple(packet["refs_by_domain"].get("macro", ())),
                    quality="CONTEXT",
                )
            )

        high = [x for x in news if isinstance(x, dict) and _upper(x.get("impact_tier")) in {"CRITICAL", "HIGH"}]
        if high:
            top = high[0]
            cards.append(
                _card(
                    self,
                    "HIGH_IMPACT_EVENT",
                    f"High-impact event: {_text(top.get('headline'))[:180]}",
                    "event risk can alter volatility and invalidates naive continuation assumptions",
                    ("evidence_news_top",),
                    quality="OBSERVED",
                )
            )
        return cards


class LiquidityAgent(InformationAgent):
    name = "liquidity"
    domain = "liquidity"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        l = packet["liquidity"]
        if not l:
            return []
        preferred = _upper(l.get("preferred_event"))
        gate = _upper(l.get("gate"))
        sweep = _text(l.get("sweep"))
        if preferred or gate or sweep:
            state = gate or "LIQUIDITY_CONTEXT"
            claim = " | ".join(
                x for x in (
                    f"preferred={preferred}" if preferred else "",
                    f"gate={gate}" if gate else "",
                    f"sweep={sweep}" if sweep else "",
                ) if x
            )
            return [
                _card(
                    self,
                    state,
                    claim,
                    "liquidity events are execution context; they do not create a price level by themselves",
                    tuple(packet["refs_by_domain"].get("liquidity", ())),
                    quality="OBSERVED",
                )
            ]
        return []


class AnomalyAgent(InformationAgent):
    name = "anomaly"
    domain = "anomaly"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        q = packet["quant"]
        anomalies: list[str] = []
        for tf, row in (q.get("timeframes") or {}).items():
            if not isinstance(row, dict):
                continue
            z = _n(row.get("return_zscore"))
            pct = _n(row.get("atr_percentile"))
            if z is not None and abs(z) >= 2.5:
                anomalies.append(f"{tf}: return z={_fmt(z)}")
            if pct is not None and pct >= 95:
                anomalies.append(f"{tf}: ATR percentile={_fmt(pct, 1)}")
        if not anomalies:
            return []
        return [
            _card(
                self,
                "ANOMALY_DETECTED",
                "; ".join(anomalies[:6]),
                "price/volatility behavior is unusual relative to its local historical distribution",
                ("evidence_quant_anomaly",),
                quality="DERIVED",
            )
        ]


class RegimeAgent(InformationAgent):
    name = "regime"
    domain = "regime"

    def run(self, packet: dict[str, Any]) -> list[SignalCard]:
        d = packet["decision"]
        structural = _upper(d.get("structural_bias"))
        tactical = _upper(d.get("tactical_direction"))
        regime = _upper(d.get("regime") or d.get("market_regime"))
        pieces = [x for x in (regime, structural, tactical) if x]
        if not pieces:
            return []
        return [
            _card(
                self,
                "MARKET_REGIME",
                " / ".join(pieces),
                "regime determines which scenarios deserve priority; mixed structure should lower execution confidence",
                tuple(packet["refs_by_domain"].get("regime", ())),
                quality="DERIVED",
            )
        ]


DEFAULT_AGENTS = (
    PriceAgent(),
    GammaAgent(),
    VolatilityAgent(),
    FlowAgent(),
    MacroEventAgent(),
    LiquidityAgent(),
    AnomalyAgent(),
    RegimeAgent(),
)


def _card(
    agent: InformationAgent,
    state: str,
    claim: str,
    mechanism: str,
    refs: tuple[str, ...],
    *,
    quality: str = "OBSERVED",
    limitations: tuple[str, ...] = (),
) -> SignalCard:
    cid = _stable_id(agent.name, {"state": state, "claim": claim, "refs": refs})
    return SignalCard(
        card_id=cid,
        agent=agent.name,
        domain=agent.domain,
        state=state,
        claim=claim,
        mechanism=mechanism,
        evidence_refs=refs,
        quality=quality,
        limitations=limitations,
    )


def _fmt(value: Any, digits: int = 2) -> str:
    number = _n(value)
    return f"{number:,.{digits}f}" if number is not None else "—"


def build_evidence_packet(
    parsed: dict[str, Any],
    *,
    market_state: dict[str, Any] | None = None,
    execution_plan: dict[str, Any] | None = None,
    runtime_quality: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the single evidence object exposed to research agents/LLMs."""
    state = market_state or _state(parsed)
    raw = parsed.get("raw_series") or {}
    gamma = state.get("gamma") or raw.get("gex") or {}
    flow = state.get("flow") or {}
    volatility = state.get("volatility") or {}
    technical = state.get("technical") or {}
    decision = state.get("decision") or {}
    liquidity = state.get("liquidity") or {}
    quant = state.get("quant") or raw.get("quant_metrics") or {}
    macro = state.get("macro") or raw.get("macro_state") or {}

    price = {
        "cfd": _n(parsed.get("cfd_price")),
        "future": _n(parsed.get("future_price")),
        "basis": _n(parsed.get("basis_diff")),
        "observed_at": parsed.get("observed_at") or parsed.get("retrieved_at"),
    }
    volatility_payload = {
        "iv": _n(volatility.get("iv")),
        "skew": _n(volatility.get("skew")),
        "dte": _n(parsed.get("dte")),
        "iv_change_1h": _n(volatility.get("iv_change_1h")),
    }

    refs_by_domain = {
        "price": ("evidence_price_cfd", "evidence_price_futures", "evidence_basis"),
        "gamma": ("evidence_gamma_net_gex", "evidence_gamma_walls"),
        "volatility": ("evidence_iv", "evidence_iv_skew"),
        "flow": ("evidence_oi_flow", "evidence_delta_exposure"),
        "macro": ("evidence_macro_state",),
        "liquidity": ("evidence_liquidity",),
        "regime": ("evidence_regime",),
    }

    items = [
        {
            "id": ref,
            "domain": domain,
            "value": (
                price if domain == "price" else
                gamma if domain == "gamma" else
                volatility_payload if domain == "volatility" else
                flow if domain == "flow" else
                macro if domain == "macro" else
                liquidity if domain == "liquidity" else
                decision if domain == "regime" else {}
            ),
            "source": "canonical_market_state",
            "observed_at": price["observed_at"],
        }
        for domain, refs in refs_by_domain.items()
        for ref in refs[:1]
    ]

    packet_payload = {
        "version": VERSION,
        "observed_at": price["observed_at"],
        "price": price,
        "gamma": {
            "net_gex": _n(gamma.get("net_gex")),
            "call_wall": _n(gamma.get("call_wall")),
            "put_wall": _n(gamma.get("put_wall")),
            "gamma_flip": _n(gamma.get("gamma_flip")),
            "positive_zone": _n(gamma.get("positive_zone")),
            "negative_zone": _n(gamma.get("negative_zone")),
            "gex_change_1h": _n(gamma.get("gex_change_1h")),
        },
        "volatility": volatility_payload,
        "flow": {
            "oi_put": _n(flow.get("oi_put")),
            "oi_call": _n(flow.get("oi_call")),
            "oi_change_put": _n(flow.get("oi_change_put")),
            "oi_change_call": _n(flow.get("oi_change_call")),
            "churn": _n(flow.get("churn")),
            "net_delta_exposure": _n(flow.get("net_delta_exposure")),
        },
        "technical": technical,
        "decision": decision,
        "liquidity": liquidity,
        "quant": quant,
        "macro": macro,
        "news": list(parsed.get("news_context") or [])[:12],
        "historical_memory": raw.get("historical_memory") or {},
        "execution_plan": execution_plan or {},
        "runtime_quality": runtime_quality or {},
        "refs_by_domain": refs_by_domain,
        "evidence_items": items,
    }

    packet_payload["packet_id"] = _stable_id(
        "packet",
        {
            "observed_at": packet_payload["observed_at"],
            "price": packet_payload["price"],
            "gamma": packet_payload["gamma"],
            "volatility": packet_payload["volatility"],
            "flow": packet_payload["flow"],
        },
    )
    return packet_payload


def build_signal_cards(
    packet: dict[str, Any],
    agents: Iterable[InformationAgent] = DEFAULT_AGENTS,
) -> list[dict[str, Any]]:
    cards: list[SignalCard] = []
    for agent in agents:
        try:
            cards.extend(agent.run(packet))
        except Exception as exc:
            cards.append(
                SignalCard(
                    card_id=_stable_id("agent_error", {"agent": agent.name, "error": type(exc).__name__}),
                    agent=agent.name,
                    domain=agent.domain,
                    state="ERROR",
                    claim=f"{agent.name} agent failed: {type(exc).__name__}",
                    mechanism="agent failure; no directional inference",
                    quality="ERROR",
                    status="ERROR",
                )
            )
    return [card.as_dict() for card in cards if card.status != "ERROR"]


def _candidate_scenarios(packet: dict[str, Any], cards: list[dict[str, Any]]) -> list[Scenario]:
    price = _n(packet["price"].get("cfd"))
    gamma = packet["gamma"]
    levels = packet["execution_plan"] or {}
    primary = levels.get("primary_setup") or {}

    up = _n(gamma.get("call_wall"))
    down = _n(gamma.get("put_wall"))
    targets = primary.get("targets") or []

    scenarios: list[Scenario] = []
    if up is not None and price is not None:
        scenarios.append(
            Scenario(
                scenario_id=_stable_id("scenario", {"name": "UPSIDE_BREAK", "level": up}),
                name="UPSIDE_BREAK",
                direction="LONG",
                trigger={"event": "BREAK_ACCEPT", "close_above": up},
                mechanism="upper structural node gives way; continuation is assessed from observed next nodes",
                target=targets[0] if str(primary.get("side") or "").upper().startswith("LONG") and targets else None,
                invalidation={"event": "RECLAIM_BELOW", "level": up},
                evidence_refs=("evidence_gamma_walls",),
            )
        )

    if down is not None and price is not None:
        scenarios.append(
            Scenario(
                scenario_id=_stable_id("scenario", {"name": "DOWNSIDE_BREAK", "level": down}),
                name="DOWNSIDE_BREAK",
                direction="SHORT",
                trigger={"event": "BREAK_ACCEPT", "close_below": down},
                mechanism="lower structural node gives way; continuation is assessed from observed next nodes",
                target=targets[0] if str(primary.get("side") or "").upper().startswith("SHORT") and targets else None,
                invalidation={"event": "RECLAIM_ABOVE", "level": down},
                evidence_refs=("evidence_gamma_walls",),
            )
        )

    scenarios.append(
        Scenario(
            scenario_id=_stable_id("scenario", {"name": "NO_TRADE", "price": price}),
            name="NO_TRADE",
            direction="FLAT",
            trigger={"event": "NO_EDGE"},
            mechanism="flat is preferred when price is between structural nodes or evidence/risk quality is insufficient",
            target=None,
            invalidation={"event": "NEW_EDGE_DETECTED"},
            status="DEFAULT",
            evidence_refs=("evidence_price_cfd", "evidence_regime"),
        )
    )
    return scenarios


def evaluate_scenarios(
    packet: dict[str, Any],
    cards: list[dict[str, Any]],
    scenarios: list[Scenario],
    *,
    runtime_quality: dict[str, Any] | None = None,
) -> dict[str, Any]:
    primary = packet["execution_plan"].get("primary_setup") or {}
    runtime_allowed = _runtime_ok(runtime_quality)
    risk = primary.get("risk") or {}
    rr = _n((primary.get("rr") or [None])[0]) if primary.get("rr") else None

    checks = {
        "evidence_complete": all(_n(packet["price"].get(k)) is not None for k in ("cfd", "future"))
        and bool(packet.get("observed_at")),
        "runtime_allowed": runtime_allowed,
        "execution_geometry": all(primary.get(k) is not None for k in ("trigger", "stop"))
        and bool(primary.get("targets")),
        "risk_pass": _upper(risk.get("status")) == "PASS",
        "minimum_rr": rr is not None and rr >= 1.0,
        "mechanism_present": any(c.get("domain") in {"gamma", "price", "liquidity"} for c in cards),
    }

    live_candidate = all(checks.values())
    if not primary:
        decision = "NO_TRADE_DEFAULT"
    elif not runtime_allowed:
        decision = "REJECT"
    elif live_candidate and bool(primary.get("execution_ready")):
        decision = "APPROVE_SHADOW"
    elif primary.get("risk_blocked"):
        decision = "REJECT"
    else:
        decision = "SEND_BACK"

    reasons = []
    if not checks["evidence_complete"]:
        reasons.append("evidence_incomplete")
    if not checks["runtime_allowed"]:
        reasons.append("runtime_quality_blocked")
    if not checks["execution_geometry"]:
        reasons.append("execution_geometry_incomplete")
    if not checks["risk_pass"]:
        reasons.append("risk_gate_not_passed")
    if not checks["minimum_rr"]:
        reasons.append("rr_below_1")
    if not checks["mechanism_present"]:
        reasons.append("no_structural_mechanism")

    if not reasons and decision == "APPROVE_SHADOW":
        reasons.append("all_deterministic_shadow_gates_passed")

    return {
        "evaluator_version": "skeptical-evaluator-v1",
        "decision": decision,
        "default_policy": "NO_TRADE",
        "checks": checks,
        "reasons": reasons,
        "candidate_route": primary.get("route"),
        "historical_edge_status": "UNVALIDATED",
        "live_permission": "DISABLED",
        "mode": SHADOW_MODE,
    }


def build_agentic_research(
    parsed: dict[str, Any],
    market_state: dict[str, Any] | None = None,
    execution_plan: dict[str, Any] | None = None,
    *,
    runtime_quality: dict[str, Any] | None = None,
) -> dict[str, Any]:
    packet = build_evidence_packet(
        parsed,
        market_state=market_state,
        execution_plan=execution_plan,
        runtime_quality=runtime_quality,
    )
    cards = build_signal_cards(packet)
    scenarios = _candidate_scenarios(packet, cards)
    evaluation = evaluate_scenarios(packet, cards, scenarios, runtime_quality=runtime_quality)

    anomaly = any(card.get("state") == "ANOMALY_DETECTED" for card in cards)
    event = any(card.get("state") == "HIGH_IMPACT_EVENT" for card in cards)

    return {
        "version": VERSION,
        "mode": SHADOW_MODE,
        "packet": packet,
        "signal_cards": cards,
        "scenario_tree": [scenario.as_dict() for scenario in scenarios],
        "evaluator": evaluation,
        "routing": {
            "cheap_monitoring": True,
            "deep_reasoning_trigger": bool(anomaly or event or evaluation["decision"] == "APPROVE_SHADOW"),
            "execution_tools_exposed": False,
            "llm_can_override_market_truth": False,
        },
        "summary": {
            "signal_count": len(cards),
            "scenario_count": len(scenarios),
            "decision": evaluation["decision"],
            "shadow_only": True,
        },
    }


__all__ = [
    "InformationAgent",
    "SignalCard",
    "Scenario",
    "build_evidence_packet",
    "build_signal_cards",
    "evaluate_scenarios",
    "build_agentic_research",
]
