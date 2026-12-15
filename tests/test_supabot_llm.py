from __future__ import annotations

from src import supabot_llm


def _fake_generate(envelope, static_prefix, dynamic):
    return {
        "status": "SUCCESS",
        "claims": {
            "analysis_id": "test-analysis",
            "as_of": envelope["as_of"],
            "product": envelope["product"],
            "regime": {
                "state": "RANGE",
                "confidence": 0.8,
                "evidence_refs": ["itb:oi:deterministic"],
                "limitations": [],
            },
            "facts": [],
            "interpretations": [],
            "conflicts": [],
            "scenarios": [{
                "id": "base",
                "bias": "NEUTRAL",
                "priority": "BASE",
                "conditions": ["รอให้ราคายืนยันกรอบ"],
                "triggers": [],
                "invalidation": [],
                "targets": [],
                "evidence_refs": ["itb:oi:deterministic"],
                "confidence": 0.8,
            }],
            "trade_plan": {"state": "WAIT", "long": {}, "short": {}},
            "why_not_long": ["ยังไม่มี trigger"],
            "why_not_short": ["ยังไม่มี trigger"],
            "uncertainties": ["ไม่มี historical reference เพิ่มเติม"],
            "narrative": {
                "now": "ราคายังอยู่ใกล้ระดับอ้างอิง 4300",
                "change": "UNKNOWN — ไม่มี baseline ที่ยืนยันได้",
                "why": "Gamma และ OI เป็นบริบท ไม่ใช่ aggressor flow",
                "conflict": "ยังไม่มี conflict ที่ยืนยันได้",
                "action": "รอการยืนยัน",
                "macro": "ไม่มี macro catalyst ที่ยืนยันได้",
                "derivatives": "Net GEX เป็น model estimate",
                "positioning": "OI เป็นยอดคงค้าง",
            },
            "evidence_refs": ["itb:oi:deterministic"],
        },
        "model": "gateway-model", "actual_model": "gateway-model", "requested_model": "gateway-model",
        "model_version": "test", "run_id": "run-1", "request_id": "req-1",
        "fallback_used": False, "latency_ms": 12, "verification": {"verdict": "PASS"}
    }

def test_builds_governed_envelope(monkeypatch):
    captured = {}
    monkeypatch.setattr(supabot_llm, "generate_market_narrative",
                        lambda envelope, static_prefix, dynamic: (captured.update(envelope=envelope, dynamic=dynamic, static_prefix=static_prefix) or _fake_generate(envelope, static_prefix, dynamic)))
    parsed = {
        "product_symbol":"GC","contract":"GC","future_price":4300,"cfd_price":4297,
        "observed_at":"2026-10-01T06:00:00+00:00",
        "raw_series":{"dte":1.38,"totals":{"open_interest_total":1000},
        "gex":{"net_gex":120000,"gamma_flip":4280,"call_wall":4400,"put_wall":4200},
        "strike_rows":[{"strike":4350,"oiCall":100,"oiPut":50,"net_gex":20000}]}}
    result=supabot_llm.analyze_with_supabot(parsed, history={"today":{"count":2}})
    envelope=captured["envelope"]
    assert envelope["task"]=="market.analyst_v3"
    assert envelope["product"]=="GC"
    assert envelope["data_status"]=="VALID"
    assert envelope["output_schema_version"]=="market-analyst.v3"
    assert envelope["input_refs"]==["itb:oi:deterministic","itb:oi:history"]
    assert "market_snapshot" not in envelope["input_payload"]
    assert "comparative_history" not in envelope["input_payload"]
    assert "deterministic_levels" not in envelope["input_payload"]
    assert "deterministic_levels" in envelope["evidence"]["itb:oi:deterministic"]
    assert captured["dynamic"]["derived_numeric_policy"].startswith("Do not calculate or emit new RR/R-multiple")
    assert "deterministic execution layer owns those calculations" in captured["dynamic"]["derived_numeric_policy"]
    assert result["short_bias"]=="WAIT"
    assert result["llm_run_id"]=="run-1"
    assert result["llm_verification"]["verdict"]=="PASS"


def test_no_model_selection_in_adapter(monkeypatch):
    captured = {}
    monkeypatch.setattr(supabot_llm, "generate_market_narrative",
                        lambda envelope, static_prefix, dynamic: (captured.update(envelope=envelope) or _fake_generate(envelope, static_prefix, dynamic)))
    parsed={"product_symbol":"GC","contract":"GC","future_price":4300,"raw_series":{"strike_rows":[],"totals":{},"gex":{}}}
    supabot_llm.analyze_with_supabot(parsed)
    envelope=captured["envelope"]
    assert envelope["model_policy"]["selection"]=="local_supaBOT_task_router"
    assert "model" not in envelope



def test_gemini_25_flash_sends_temperature_config(monkeypatch):
    from src.llm_router import GeminiRouter

    router = GeminiRouter(api_key="test")
    captured = {}

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {
                "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
                "modelVersion": "gemini-2.5-flash-001",
            }

    monkeypatch.setattr(
        "src.llm_router.requests.post",
        lambda url, **kwargs: (captured.update(url=url, body=kwargs["json"]) or Response()),
    )
    router._call_once(
        router._route("standard"),
        router.task("market.analyst_v3"),
        system_instruction="test",
        user_payload={"ok": True},
        response_schema=None,
    )
    generation = captured["body"]["generationConfig"]
    assert generation["temperature"] == 0.1
    assert captured["url"].endswith("/models/gemini-2.5-flash:generateContent")


def test_gemini_call_sends_provider_schema_without_additional_properties(monkeypatch):
    from src.llm_router import GeminiRouter

    router = GeminiRouter(api_key="test")
    captured = {}

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    monkeypatch.setattr(
        "src.llm_router.requests.post",
        lambda url, **kwargs: (captured.update(body=kwargs["json"]) or Response()),
    )
    router._call_once(
        router._route("standard"),
        router.task("market.narrative"),
        system_instruction="test",
        user_payload={"ok": True},
        response_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {"bias": {"type": "string"}},
            "required": ["bias"],
        },
    )
    generation = captured["body"]["generationConfig"]
    assert generation["responseMimeType"] == "application/json"
    assert "additionalProperties" not in generation["responseSchema"]
    assert generation["responseSchema"]["type"] == "object"



def test_gemini_schema_strips_jsonschema_only_keywords():
    from src.llm_router import _gemini_response_schema

    canonical = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "bias": {
                "type": "string",
                "enum": ["BUY", "SELL", "WAIT"],
                "description": "human-readable bias",
                "minimum": 0,
            },
            "items": {
                "type": "array",
                "items": {"type": "string", "maxLength": 20},
            },
            "conflicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "description": {
                            "type": "string",
                            "description": "actual user-facing conflict description",
                        },
                        "severity": {"type": "string"},
                    },
                    "required": ["description", "severity"],
                },
            },
        },
        "required": ["bias", "conflicts"],
    }

    provider = _gemini_response_schema(canonical)

    assert provider["type"] == "object"
    assert "additionalProperties" not in provider
    assert "description" not in provider["properties"]["bias"]
    assert "minimum" not in provider["properties"]["bias"]
    assert "maxLength" not in provider["properties"]["items"]["items"]
    assert provider["properties"]["bias"]["enum"] == ["BUY", "SELL", "WAIT"]
    conflict_item = provider["properties"]["conflicts"]["items"]
    assert conflict_item["properties"]["description"] == {"type": "string"}
    assert conflict_item["required"] == ["description", "severity"]



def test_market_analyst_v3_gemini_schema_preserves_description_property():
    import json
    from pathlib import Path
    from src.llm_router import _gemini_response_schema

    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "llm" / "market_analyst_v3.json"
    canonical = json.loads(schema_path.read_text(encoding="utf-8"))
    provider = _gemini_response_schema(canonical)
    conflict_item = provider["properties"]["conflicts"]["items"]

    assert "description" in conflict_item["properties"]
    assert "description" in conflict_item["required"]
    assert conflict_item["properties"]["description"]["type"] == "string"


def test_news_context_reaches_analyst_with_ranked_fields(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        supabot_llm,
        "generate_market_narrative",
        lambda envelope, static_prefix, dynamic: (
            captured.update(envelope=envelope, dynamic=dynamic),
            _fake_generate(envelope, static_prefix, dynamic),
        )[1],
    )
    parsed = {
        "product_symbol": "GC",
        "contract": "GC",
        "future_price": 4300,
        "cfd_price": 4297,
        "observed_at": "2026-12-08T03:30:00+00:00",
        "news_context": [{
            "source": "Forex Factory",
            "headline": "USD — CPI",
            "published_at": "2026-12-08T03:15:00+00:00",
            "event_time": "2026-12-08T03:45:00+00:00",
            "actual": None,
            "forecast": "2.7%",
            "previous": "2.9%",
            "revised_previous": "3.0%",
            "unit": "%",
            "currency": "USD",
            "release_status": "UPCOMING",
            "category": "MACRO",
            "relevance": "HIGH",
            "impact_tier": "CRITICAL",
            "news_score": 94,
            "gold_bias": "POTENTIALLY_NEGATIVE",
            "gold_channel": "higher macro pressure",
            "novelty": "NEW",
            "event_type": "SCHEDULED_CALENDAR",
            "market_channels": ["INFLATION", "RATES", "USD"],
            "freshness": "FRESH",
            "rights_status": "SOURCE_POLICY_REVIEW",
        }],
        "economic_calendar": [{
            "event": "US CPI",
            "event_time": "2026-12-08T03:45:00+00:00",
            "forecast": "2.7%",
            "previous": "2.9%",
            "impact": "HIGH",
        }],
        "raw_series": {"strike_rows": [], "totals": {}, "gex": {}},
    }

    supabot_llm.analyze_with_supabot(parsed)
    news = captured["envelope"]["evidence"]["itb:news:latest"]["payload"]["items"][0]

    assert news["impact_tier"] == "CRITICAL"
    assert news["news_score"] == 94
    assert news["gold_bias"] == "POTENTIALLY_NEGATIVE"
    assert news["event_type"] == "SCHEDULED_CALENDAR"
    assert news["novelty"] == "NEW"
    assert news["revised_previous"] == "3.0%"
    assert news["unit"] == "%"
    assert news["release_status"] == "UPCOMING"
    assert "news_context" not in captured["envelope"]["evidence"]["itb:oi:deterministic"]["payload"]
    assert "economic_calendar" not in captured["envelope"]["evidence"]["itb:oi:deterministic"]["payload"]
    assert "itb:news:latest" in captured["envelope"]["input_refs"]
    assert captured["envelope"]["evidence"]["itb:news:latest"]["payload"]["economic_calendar"][0]["event"] == "US CPI"
    assert "INFLATION" in news["market_channels"]
    assert "news_policy" in captured["dynamic"]
    instruction = captured["dynamic"]["desk_note_instruction"]
    assert "one deep, integrated customer-facing Thai market story" in instruction
    assert "3–4 developed paragraphs" in instruction
    assert "strike-level OI/Delta-OI" in instruction
    assert "USD/yields and actual Gold reaction" in instruction
    assert "ย่อหน้าที่สอง" not in instruction
    assert "NOW → CHANGE → WHY → CONFLICT → ACTION" not in instruction
    assert captured["dynamic"]["priority"] == ["ONE_UNIFIED_MARKET_STORY"]


def test_analyst_envelope_contains_immutable_five_target_execution_authority(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        supabot_llm,
        "generate_market_narrative",
        lambda envelope, static_prefix, dynamic: (
            captured.update(envelope=envelope, dynamic=dynamic),
            _fake_generate(envelope, static_prefix, dynamic),
        )[1],
    )
    parsed = {
        "product_symbol": "GC",
        "contract": "GC",
        "future_price": 4300,
        "cfd_price": 4297,
        "observed_at": "2026-12-15T08:00:00+00:00",
        "raw_series": {
            "market_state": {"levels": {"support_current": 4280, "resistance_current": 4320}},
            "canonical_execution_plan": {
                "state": "ARMED",
                "trade_permission": "WAIT_CONFIRMATION",
                "primary_setup": {
                    "side": "LONG",
                    "route": "LONG_RECLAIM",
                    "order_type": "BUY_LIMIT",
                    "state": "ARMED",
                    "entry": 4290,
                    "stop": 4270,
                    "targets": [4310, 4320, 4330, 4340, 4350],
                    "risk": {"status": "PASS"},
                },
            },
            "strike_rows": [],
            "totals": {},
            "gex": {},
        },
    }

    result = supabot_llm.analyze_with_supabot(parsed)
    lock = captured["envelope"]["input_payload"]["decision_authority_lock"]

    assert lock["version"] == "decision-authority.v2"
    assert lock["direction"] == "LONG"
    assert lock["order_type"] == "BUY_LIMIT"
    assert lock["entry_price"] == "4290"
    assert lock["stop_loss"] == "4270"
    assert lock["targets"] == ["4310", "4320", "4330", "4340", "4350"]
    assert lock["risk_gate_status"] == "PASS"
    assert lock["trade_permission"] == "WAIT_CONFIRMATION"
    assert lock["execution_ready"] is False
    assert captured["dynamic"]["decision_authority_lock"] == lock
    assert result["decision_authority_lock"] == lock


def test_analyst_runtime_quality_degradation_is_not_sent_to_llm(monkeypatch):
    called = []
    monkeypatch.setattr(
        supabot_llm,
        "generate_market_narrative",
        lambda *args, **kwargs: (called.append(True) or _fake_generate(args[0],)),
    )
    parsed = {
        "product_symbol": "GC",
        "contract": "GC",
        "raw_series": {
            "runtime_quality": {"status": "DEGRADED", "delivery_allowed": False},
            "market_state": {},
            "strike_rows": [],
            "totals": {},
            "gex": {},
        },
    }

    try:
        supabot_llm.analyze_with_supabot(parsed)
    except supabot_llm.SupaBOTLLMError:
        pass

    assert called == []
