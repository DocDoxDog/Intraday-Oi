# LLM + Telegram + Engineering Upgrade Research

Research date: 2026-12-06.

## LLM stack

1. LiteLLM — first choice for provider resilience.
Use LiteLLM at the shared supaBOT gateway, not in every downstream market repository. It provides one OpenAI-compatible interface across providers, retries, fallbacks, load balancing, cost tracking and observability. Preserve our existing task contract, canonical schema, PIT checks and verifier; change only the provider boundary.
Reference: https://github.com/BerriAI/litellm

2. Langfuse — first choice for LLM observability and evals.
Trace request_id -> task -> prompt_version -> model -> output_schema -> verifier -> Telegram delivery. Build datasets for good notes, hallucinated numbers, unsupported dealer claims, evidence conflicts and news-event cases.
Reference: https://github.com/langfuse/langfuse

3. PydanticAI — selective use.
Useful for new typed agentic research tools, validation, tool calls and retries. Do not replace the deterministic JSON-schema verifier.
Reference: https://github.com/pydantic/pydantic-ai

4. DSPy — offline prompt/model optimization.
Use only in research. Optimize prompt/module variants against a fixed golden market-analysis dataset, then promote only after quality, unsupported-claim, latency and cost gates pass.
Reference: https://github.com/stanfordnlp/dspy

## Telegram stack

1. Keep current outbound HTTP path for now.
The bot is primarily an outbound analyst delivery channel, so an immediate framework migration adds risk without solving the main reliability gap.

2. aiogram 3 — best future choice for an interactive Python bot.
Use when the bot grows into command/UI features such as /oi, /review, /news, /plan, callbacks, FSM and webhook handling.
Reference: https://github.com/aiogram/aiogram

3. python-telegram-bot — strongest alternative.
Async Bot API plus optional rate limiter, webhooks and JobQueue. Good choice if Telegram becomes a larger standalone application.
Reference: https://github.com/python-telegram-bot/python-telegram-bot

4. grammY — architecture reference only.
Its retry/backoff and high-load runner are useful patterns, but it is TypeScript/JavaScript and should not be added to this Python runtime.
Reference: https://github.com/grammyjs/grammY

## Coding stack

Ruff: default Python lint + formatter. Start audit-only, then progressively make high-confidence rules blocking.
Reference: https://github.com/astral-sh/ruff

Pyright: static type checking for src and research modules. Start audit-only because the repository has a large legacy surface.
Reference: https://github.com/microsoft/pyright

Hypothesis: property-based tests for PIT ordering, time normalization, storage retention, schema conversion, numeric verification and basis conversion.
Reference: https://github.com/HypothesisWorks/hypothesis/

Semgrep: CI security/correctness audit. Start report-only, then make high-confidence rules blocking.
Reference: https://github.com/semgrep/semgrep

uv: adopt after the code-quality baseline is clean to create reproducible dependency locking for research/dev without immediately disturbing production.
Reference: https://github.com/astral-sh/uv

## Trading architecture reference

NautilusTrader is a strong reference for keeping research, deterministic simulation and live execution event-driven, with Python as the control plane and a compiled core. Treat it as an architecture reference, not a dependency to insert into the current bot.
Reference: https://github.com/nautechsystems/nautilus_trader

## Priority

P0: restore Supabase service and real historical validation.

P1: LiteLLM + Langfuse in supaBOT; keep Intraday-Oi's evidence/verifier contract unchanged.

P1: Ruff + Pyright + Hypothesis + Semgrep audit loop.

P1: Telegram transport reliability helper (implemented in this iteration).

P2: aiogram command interface when interactive controls are needed.

P2: DSPy offline prompt optimization using a golden market-analysis dataset.

P3: uv lockfile migration and deeper event-driven execution research.
