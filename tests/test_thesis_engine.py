from src.thesis_engine import build_market_thesis


def _state(
    *,
    bias="BEARISH",
    tactical="BULLISH_AGAINST_STRUCTURE",
    price=3868.07,
    support=3850.0,
    resistance=3900.0,
    net_gex=-11_830_000.0,
    iv_change=-0.4,
    oi_activity="TWO_SIDED_BUILD",
    liquidity_gate="WAITING",
    h4="bearish",
    h1="bearish",
    m15="bullish",
    m5="bullish",
):
    return {
        "price": {"cfd": price},
        "levels": {
            "support_current": support,
            "resistance_current": resistance,
        },
        "technical": {
            "h4": {"trend": h4},
            "h1": {"trend": h1},
            "m15": {"trend": m15},
            "m5": {"trend": m5},
        },
        "gamma": {"net_gex": net_gex},
        "volatility": {"iv_change_1h": iv_change},
        "liquidity": {"gate": liquidity_gate},
        "psychology": {"squeeze": {"status": "NOT_CONFIRMED"}},
        "decision": {
            "structural_bias": bias,
            "tactical_direction": tactical,
            "location": "INSIDE_STRUCTURE",
            "confirmation_state": "NOT_CONFIRMED",
            "decision_state": "WAIT_BEARISH" if bias == "BEARISH" else "WAIT_BULLISH",
            "options_context": {"oi": {"activity": oi_activity}},
            "conflicts": [],
            "what_would_confirm": {
                "BULLISH": ["ยืนเหนือ 3,900.00 และรีเทสต์รับได้"],
                "BEARISH": ["หลุด 3,850.00 และรีเทสต์ไม่ผ่าน"],
            },
        },
    }


def test_thesis_puts_one_argument_above_indicators():
    out = build_market_thesis(_state())

    assert out["version"] == "market-thesis-v1"
    assert out["regime"] == "RANGE"
    assert out["market_view"] == "BEARISH"
    assert "รีบาวด์สวนโครงสร้าง" in out["primary_thesis"]
    assert out["preferred_action"].startswith("รอขอบกรอบ")


def test_thesis_exposes_contradiction_and_invalidation():
    state = _state(
        bias="BEARISH",
        tactical="BULLISH_AGAINST_STRUCTURE",
        iv_change=-0.8,
    )
    out = build_market_thesis(state)

    assert any("สวนโครงสร้าง" in x for x in out["contradictions"])
    assert out["invalidation"]["level"] == 3900.0
    assert "acceptance" in out["invalidation"]["condition"]


def test_thesis_does_not_turn_oi_into_aggressor_direction():
    state = _state(
        bias="BULLISH",
        tactical="BULLISH_ALIGNED",
        oi_activity="TWO_SIDED_BUILD",
        net_gex=15_000_000,
        iv_change=0.2,
        m15="bullish",
        m5="bullish",
    )
    out = build_market_thesis(state)

    assert any("ไม่ใช่หลักฐานว่าใครกำลังไล่ซื้อ" in x for x in out["evidence"])


def test_negative_gamma_iv_and_squeeze_create_expansion_regime():
    state = _state(
        bias="BULLISH",
        tactical="BULLISH_ALIGNED",
        net_gex=-15_000_000,
        iv_change=1.2,
        liquidity_gate="SWEEP_DETECTED",
        m15="bullish",
        m5="bullish",
    )
    state["psychology"]["squeeze"]["status"] = "DEVELOPING"
    out = build_market_thesis(state)

    assert out["regime"] == "EXPANSION"
    assert any("Gamma เป็นลบ" in x for x in out["evidence"])
    assert any("IV กำลังขยาย" in x for x in out["evidence"])


def test_transition_regime_when_htf_disagrees():
    out = build_market_thesis(
        _state(
            bias="BEARISH",
            tactical="BULLISH_AGAINST_STRUCTURE",
            h4="bearish",
            h1="bullish",
        )
    )

    assert out["regime"] == "TRANSITION"
    assert "เปลี่ยนผ่าน" in out["primary_thesis"]


def test_thesis_change_compares_with_prior_snapshot():
    state = _state(bias="BULLISH", tactical="BULLISH_ALIGNED")
    history = {
        "hour_ago": {
            "raw_series": {
                "market_state": {
                    "thesis": {
                        "market_view": "BEARISH",
                        "regime": "RANGE",
                        "execution_state": "WAIT_TRIGGER",
                    }
                }
            }
        }
    }

    out = build_market_thesis(state, history)

    assert out["thesis_change"]["status"] == "VIEW_SHIFT"
    assert "ขาลง" in out["thesis_change"]["headline"]
    assert "ขาขึ้น" in out["thesis_change"]["headline"]


def test_thesis_prefers_observed_wall_rejection_over_generic_range_text():
    state = _state(
        bias="BEARISH",
        tactical="BULLISH_AGAINST_STRUCTURE",
        price=3759.13,
        support=3751.13,
        resistance=3761.13,
        net_gex=20_250_000,
        iv_change=-0.2,
        m15="bearish",
        m5="bearish",
    )
    state["psychology"] = {
        "wall_events": [
            {"reaction": "REJECT_UP", "level": 3771.13},
        ],
        "squeeze": {"status": "NOT_CONFIRMED", "score": 1},
    }

    out = build_market_thesis(state)

    assert "3,771.13" in out["primary_thesis"]
    assert "ไม่ผ่าน" in out["primary_thesis"]
    assert out["key_level"]["side"] == "RESISTANCE"


def test_auction_acceptance_above_value_is_a_contradiction_to_bearish_thesis():
    state = _state(
        bias="BEARISH",
        tactical="BEARISH_ALIGNED",
        h4="bearish",
        h1="bearish",
        m15="bearish",
        m5="bearish",
    )
    state["auction"] = {"intraday_tpo": {
        "status": "VALID",
        "condition": "ACCEPTANCE_ABOVE_VALUE",
        "val": 3855.0, "vah": 3865.0, "poc": 3860.0,
        "read": "ปิดเหนือ Value Area ต่อเนื่อง 2 แท่ง",
    }}
    state["gamma_liquidity"] = {
        "status": "VALID",
        "strongest_cluster": {
            "mid": 3865.5, "domain_count": 3,
            "domains": ["AUCTION", "LIQUIDITY", "OPTIONS"],
            "levels": [{"name": "TPO VAH"}, {"name": "CALL WALL"}],
        },
    }

    out = build_market_thesis(state)

    assert any("สวนกับ thesis ขาลง" in item for item in out["contradictions"])
    assert any("TPO Value Area" in item for item in out["evidence"])
    assert any("หลายชุดมาซ้อนกัน" in item for item in out["evidence"])
    assert out["execution_state"] == "WAIT_TRIGGER"


def test_unavailable_or_unaligned_options_context_never_becomes_gamma_liquidity_evidence():
    state = _state()
    state["auction"] = {"intraday_tpo": {"status": "VALID", "condition": "BALANCE_IN_VALUE",
                                          "val": 3850.0, "vah": 3900.0, "poc": 3875.0}}
    state["gamma_liquidity"] = {
        "status": "VALID",
        "options_comparable": False,
        "strongest_cluster": {
            "mid": 3875.0, "domain_count": 2,
            "domains": ["AUCTION", "LIQUIDITY"],
            "levels": [{"name": "TPO POC"}, {"name": "INTERNAL HIGH"}],
        },
    }

    out = build_market_thesis(state)
    phrase = " ".join(out["evidence"])
    assert "Options" not in phrase
    assert "AUCTION + Liquidity" in phrase or "Auction + Liquidity" in phrase
