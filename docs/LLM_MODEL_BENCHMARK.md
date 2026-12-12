# Intraday-Oi Shadow LLM Model Benchmark

## Purpose

This benchmark compares model quality on the same frozen, point-in-time market-evidence cases before any provider or production-route change. It is an evaluation harness, not a trading strategy and not a production routing feature.

The harness deliberately reuses the current market.narrative JSON Schema, request envelope, system instruction builder, Point-in-Time request validation and llm_verifier.py. It does not replace the deterministic quant engine, scenario engine, Trade Plan engine or Risk Gate.

## Current model matrix

The model IDs and rate card are versioned in config/llm_benchmark.json. The first comparison includes:

| Key | Provider | Model | Purpose |
|---|---|---|---|
| gemini_35_flash_lite | Google | gemini-3.5-flash-lite | Explicit current low-cost Gemini baseline |
| gemini_36_flash | Google | gemini-3.6-flash | Higher-capability Gemini comparison |
| groq_gpt_oss_120b | Groq | openai/gpt-oss-120b | Large reasoning model |
| groq_qwen_36_27b | Groq | qwen/qwen3.6-27b | Preview-only reasoning model; evaluation only |

Rates in the config are Standard API list prices verified on 2026-12-12 and are estimates only. Gemini 3.6 Flash is $0.75 input / $3.75 output per 1M tokens through 2026-12-31, then $1.50 / $7.50 from 2027-01-01. Gemini 3.6 Flash and Gemini 3.5 Flash-Lite are Stable models; GPT-OSS 120B is a Groq Production model; Qwen 3.6 27B is a Groq Preview model, intended for evaluation only. Update rate cards when providers change their pricing. Free-tier, contract, caching, batch and regional billing may differ.


## Provider references

- Google Gemini stable model inventory: https://ai.google.dev/gemini-api/docs/models
- Google Gemini API pricing: https://ai.google.dev/gemini-api/docs/pricing
- Groq supported model tiers and rates: https://console.groq.com/docs/models
- Groq GPT-OSS 120B model details: https://console.groq.com/docs/model/openai/gpt-oss-120b

## Case format

Each line in the input JSONL file is one frozen case:

    {
      "case_id": "gold-session-2026-12-12-001",
      "envelope": {
        "request_id": "benchmark-req-001",
        "run_id": "benchmark-run-001",
        "task": "market.narrative",
        "repo": "DocDoxDog/Intraday-Oi",
        "product": "GC",
        "as_of": "2026-12-12T08:00:00+00:00",
        "data_status": "VALID",
        "dataset_version": "quikstrike-oi-view-v2",
        "calculation_version": "intraday-oi-calcs-v1",
        "prompt_version": "intraday-oi-market-analyst-v17-gamma-regime-squeeze",
        "input_refs": ["E_PRICE", "E_OPTIONS"],
        "input_payload": {
          "deterministic_levels": [
            {"id": "price:current", "price": 4321.25}
          ]
        },
        "evidence": {
          "E_PRICE": {
            "price": 4321.25,
            "observed_at": "2026-12-12T08:00:00+00:00"
          },
          "E_OPTIONS": {
            "call_wall": 4350,
            "put_wall": 4300,
            "observed_at": "2026-12-12T08:00:00+00:00"
          }
        },
        "model_policy": {"provider": "shadow-benchmark"},
        "output_schema_version": "market-analyst.v2"
      },
      "static_prefix": "Use only supplied evidence. Preserve the analyst contract.",
      "dynamic_suffix": {"benchmark_mode": true}
    }

The timestamps and market values above are illustrative only. Replace them with real, sanitized historical snapshots. Never backfill a historical snapshot with information that was not available at its as_of time. Each case must pass the same PIT validation used by the existing gateway before any provider is called.

## Running

The benchmark is intentionally opt-in because it transmits each case's prompt and evidence to external model providers.

    export GEMINI_API_KEY="..."
    export GROQ_API_KEY="..."

    # Validate the corpus and selected model IDs without calling any provider.
    python -m src.llm_benchmark \
      --cases data/private/llm_benchmark_cases.jsonl \
      --output artifacts/llm_benchmark_dry_run.json \
      --dry-run

    # Run all configured models on the same cases.
    python -m src.llm_benchmark \
      --cases data/private/llm_benchmark_cases.jsonl \
      --output artifacts/llm_benchmark.json \
      --replicates 3 \
      --confirm-external

For a smaller pilot, select specific keys with --models gemini_35_flash_lite,groq_gpt_oss_120b. The runner is sequential by design to reduce rate-limit pressure. --include-output is off by default; without it, the report stores output hashes and evaluation metadata rather than full analyst text.

## Metrics

- Transport success rate and provider error category.
- JSON parse and canonical JSON Schema pass rates.
- Existing deterministic verifier pass rate: known evidence references, numeric support, product identity and forbidden execution claims.
- Median/mean latency and provider-reported input/output tokens.
- Estimated token cost using the versioned rate card.
- Repeated-run agreement for bias, trade_plan.status and trade_plan.direction.
- Request fingerprints, input-reference hashes and deterministic-level-ID hashes to prove every model received the same case contract.

There is deliberately no single weighted winner score. A model with fast responses but unsupported market numbers must not outrank a slower, evidence-faithful model merely through an arbitrary composite score.

## Guardrails and known limits

1. This is Shadow-only. No config/llm_routes.json entry is changed and no production route is switched.
2. The runner does not invoke the repair pass, fallback provider, tool calling, scenario planner, broker, paper executor or live execution.
3. The LLM cannot change deterministic Entry/SL/TP, risk/reward, execution readiness or risk permission.
4. The existing verifier detects schema errors, invalid evidence references, unsupported numeric claims and selected forbidden phrases. It does not prove every qualitative claim is factually correct. A separately validated claim-level critic is a later phase.
5. Repeated agreement is not probability calibration. The current analyst schema does not produce calibrated forecast probabilities or prediction intervals, so Brier/Winkler scoring is not reported for this task.
6. A green unit test or a successful model benchmark does not prove profitable trading performance. Trading edge still requires chronological outcome evaluation, baselines, costs and out-of-sample validation.
7. Input data is never inserted into Supabase by this feature. Use an access-controlled local or CI artifact path and sanitize member/customer identifiers before external evaluation.

## Research basis

The implementation follows the practical methods in:

- TSAG: tool and output matching, answer accuracy, hallucination and latency evaluation for quantitative financial tasks — https://arxiv.org/abs/2604.19633
- TS-Agent: evidence logs, step-wise critic and final answer verification — https://arxiv.org/abs/2510.07432
- FinBench: strict time-gating and proper scoring rules for forecast probabilities/intervals — https://arxiv.org/abs/2607.16229
- AgenticFinBench: separating evidence grounding from factual correctness — https://arxiv.org/abs/2611.04813
- BuySideFlow: point-in-time and temporal leakage audits in investment research — https://arxiv.org/abs/2611.12966
- Benchmarks Are Not Validation: system-level data, generation, agent, governance and operational validation — https://arxiv.org/abs/2607.28840
- Reliability without Validity: judge agreement, repeatability and bias controls — https://arxiv.org/abs/2606.19544

## Next research phase

After creating a representative gold-market case corpus, run the benchmark in three repetitions per case. Manually adjudicate a stratified subset of factual and qualitative claims, then compare the independent claim audit with deterministic verification. Only after that should we evaluate a separate LLM Critic, adaptive reasoning and tool-use trajectories. Provider routing remains unchanged until those tests pass.
