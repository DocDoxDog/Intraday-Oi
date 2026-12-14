# [run-live] deterministic fallback contract
from src.deterministic_analyst import build_deterministic_fallback


def test_fallback_is_conditional_and_not_raw_dump():
    parsed = {
        "future_price": 4201.5,
        "cfd_price": 4171.6,
        "basis_diff": 29.9,
        "dte": 0.2,
        "vol": 22.96,
        "technical_context": {
            "timeframes": {
                "h4": {"trend": "bearish"},
                "h1": {"trend": "bullish"},
                "m15": {"trend": "bearish"},
                "m5": {"trend": "bearish"},
            }
        },
        "raw_series": {
            "totals": {
                "open_interest_put": 1098,
                "open_interest_call": 1324,
                "oi_change_put": 422,
                "oi_change_call": 503,
                "churn": 27.22,
            },
            "gex": {
                "net_gex": 116314106.11,
                "call_wall": 4170.1,
                "put_wall": 4145.1,
            },
            "market_state": {
                "flow": {
                    "oi_put": 1098,
                    "oi_call": 1324,
                    "oi_change_put": 422,
                    "oi_change_call": 503,
                    "source_churn_total": 27.22,
                },
                "gamma": {
                    "net_gex": 116314106.11,
                    "call_wall": 4170.1,
                    "put_wall": 4145.1,
                },
                "decision_framework": {
                    "steps": {"8_decision": "WAIT_MIXED_STRUCTURE"}
                },
            },
        },
        "news_context": [],
    }
    out = build_deterministic_fallback(parsed, {}, error="LLM_VERIFICATION_FAILED")
    assert out["analysis_status"] == "DEGRADED"
    assert out["bias"] == "SHORT_CONDITIONAL"
    assert out["trade_plan"]["status"] == "CONDITIONAL"
    assert "OI เพิ่มทั้งสองฝั่ง" in out["why"]
    assert "aggressor" in out["why"]
    assert "dealer" in out["market_psychology"]
    assert "raw metrics" not in out["market_overview"]
    assert out["evidence_refs"] == ["itb:oi:deterministic", "itb:oi:history"]



def test_fallback_emits_a_complete_unified_customer_story_when_llm_is_unavailable():
    parsed = {
        "future_price": 4201.5,
        "cfd_price": 4171.6,
        "basis_diff": 29.9,
        "dte": 0.2,
        "vol": 22.96,
        "technical_context": {
            "timeframes": {
                "h4": {"trend": "bearish"},
                "h1": {"trend": "bullish"},
                "m15": {"trend": "bearish"},
                "m5": {"trend": "bearish"},
            }
        },
        "raw_series": {
            "totals": {},
            "gex": {"net_gex": -12_000_000, "call_wall": 4170.1, "put_wall": 4145.1},
            "market_state": {
                "flow": {"oi_put": 1098, "oi_call": 1324, "oi_change_put": 422, "oi_change_call": 503},
                "gamma": {"net_gex": -12_000_000, "call_wall": 4170.1, "put_wall": 4145.1},
                "decision_framework": {"steps": {"8_decision": "WAIT_MIXED_STRUCTURE"}},
                "quant_metrics": {
                    "open_interest": {"call_put_ratio": 1.2, "imbalance": 0.14},
                    "gamma": {"gex_per_total_oi": -0.03},
                },
            },
        },
        "news_context": [],
    }
    out = build_deterministic_fallback(parsed, {}, error="GEMINI_HTTP_ERROR:HTTP_429")

    narrative = out["_market_analyst_v3"]["narrative"]
    story = narrative["market_analysis"]
    assert story == narrative["now"]
    assert "4,171.60" in story
    assert "Gamma เป็นลบ" in story
    assert "H4" in story and "H1" in story and "M15" in story and "M5" in story
    assert "OI เพิ่มขึ้นทั้งฝั่ง Put และ Call" in story
    assert "Call/Put OI ratio" in story
    assert "ATM IV" in story
    assert "Buy-side liquidity sweep" in story
    assert "Spot freshness" in story
    assert "ยังไม่มี historical baseline" in story
    assert story.count("\n\n") <= 3
