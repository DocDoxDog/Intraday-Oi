# Intraday-Oi — Analyst, News, Delivery and Paper-Outcome Contract

**Audit date:** 2026-12-15  
**Audited ref:** `main` at `e282cba32cbc7dac1f55ba31016b013e1e69b39c`  
**Document branch:** `docs/intraday-delivery-contract-audit-20261215`  
**Scope:** repository inspection and design/acceptance criteria only. No runtime, renderer, news pipeline, ledger, Discord sender, LINE sender, cron or database behavior was changed.

## 1. Audit conclusion

The repository already has substantial building blocks: a canonical `DecisionObject`, a deterministic scenario/risk path, news ingestion and event-clock modules, per-recipient delivery audit events, an append-only signal ledger, an OHLC paper-outcome grader, and scheduled weekly intelligence. The work should close contract gaps at those existing boundaries rather than introduce parallel subsystems.

The highest-risk gaps are not that these modules are absent; they are that several contracts stop short of end-to-end guarantees. In particular, the analyst card still mixes decision/action language with analysis prose, news collection can return an empty list after source failures, the weekly Discord call targets a function that does not exist, LINE silently clips long text, and paper-outcome counts are not connected to the continuous-improvement gate.

No Critical finding was established by this read-only audit. The P1 findings below should be resolved before treating the new reporting and research workflow as production-ready.

## 2. Evidence-based findings

| Priority | Area | Repository evidence | Audit finding |
| --- | --- | --- | --- |
| P1 | Analysis / ticket boundary | `src/decision_object.py`: `EXECUTION_TOKENS_CARD1`, `sanitize_customer_card`, `render_market_analysis_card`, `render_trade_plan_card` | Card 1 removes a limited list of execution tokens, but still includes the label `คำสั่งตอนนี้` and strategy text. The filter does not define the full prohibited vocabulary in the requested contract (Entry, trigger, TP5 and equivalent Thai/English variants). Card 2 currently includes conditions, RR, cancellation prose and explanatory copy, not just the ticket fields. |
| P1 | Telegram head preservation | `src/decision_object.py`, `render_market_analysis_card` | The current analysis head is `📊 XAUUSD MARKET ANALYSIS — {time} น.` (preceded by `OI BOT:`). Preserve this exact head; do not rename or replace it during the prose/ticket split. |
| P1 | Optional backup plan | `src/decision_object.py`: alternative/contingency construction and `render_trade_plan_card` | The DecisionObject carries alternative/contingency state. The new contract must not render a not-ready placeholder as a backup ticket. A backup is omitted unless its own independent validation passes. |
| P1 | News fetch health | `src/news_announcement.py`: `collect_news`; `intelligence/news/governed_ingestion.py`; `intelligence/news/models.py` | `collect_news` logs source errors but returns only the collected rows. A caller receiving an empty list cannot reliably distinguish a successful no-news result from all sources failing. The governed adapter can also raise from `collect()` without returning a typed health result. |
| P1 | Canonical event identity | `intelligence/news/event_clock.py`: `event_key`; `intelligence/news/reconcile.py` | The event key currently includes source, source-specific external ID, raw event-time text and phase. It is useful for source/phase dedupe, but is not a canonical identity shared across reconciled providers or timestamp representations. |
| P1 | Delivery outbox | `supabase/migrations/20261204190000_delivery_event_observability.sql`; `src/discord.py`; `src/telegram.py`; `src/line.py` | Delivery audit columns exist, and Discord keeps local sent-state, but there is no single durable outbox contract keyed by channel + recipient + canonical event + phase. A delivery log is not an idempotent outbox. |
| P1 | Weekly Discord sender | `src/weekly_intelligence.py`: `send_weekly_report`; `src/discord.py` | Weekly intelligence calls `discord.send_weekly_report(...)`, catches any exception and logs the digest as skipped. The audited `src/discord.py` has no `send_weekly_report` definition. The scheduled workflow therefore does not have a working weekly Discord implementation despite setting the Discord environment variables. |
| P1 | LINE truncation and audit | `src/line.py`: `_text_message`, `send`, `send_news` | `_text_message` applies `text[:5000]`, silently discarding the remainder. The delivery callback records message counts/status but not whether source text was truncated or how many characters/chunks were omitted. |
| P1 | Signal idempotency | `src/trade_plan_journal.py`: `build_signal_plan_ledger_rows`, `append_signal_plan_ledger`; `supabase/migrations/20261212160000_signal_plan_ledger_and_missed_mfe.sql` | Each generated row receives a new `uuid4()` signal ID and is inserted. The table primary key prevents duplicate UUIDs, not duplicate logical signals across repeated runs. There is no stable natural/idempotency key in the insert contract. |
| P1 | Evidence snapshot | Same signal-ledger builder and migration | Evidence is already persisted in `signal_snapshot`; retain and version this immutable point-in-time snapshot. Do not replace it with a pointer to mutable current market state. |
| P1 | Pagination / denominator | `src/plan_outcome_engine.py`: `evaluate_open_trade_plans` | Signal selection is capped at `max_plans=1000`; M5 history is fetched with a single `limit(5000)`; existing paper-run rows are read without explicit pagination. The report counters do not expose fetched/eligible/filled/unfilled/expired/graded denominators, so a capped sample can look complete. |
| P1 | Paper vs realized P&L | `src/plan_outcome_engine.py`; `src/paper_execution.py`; `src/trade_plan_journal.py` | The signal grader explicitly uses `OHLC_TRIGGER_PROXY_V2` and labels its values gross-price-only / not cost-adjusted. The live journal statistics are a separate data path. Keep these populations and labels separate; paper proxy R is not realized P&L or a broker fill. |
| P1 | Continuous improvement input | `scripts/run_continuous_improvement.py`; `src/continuous_improvement.py` | The runner currently passes `trade_outcome_count=0` to `build_report`, even though paper outcomes are persisted elsewhere. The research-only promotion gate exists, but it is not connected to actual closed paper outcomes. |
| P2 | Probability / win-rate presentation | `src/decision_object.py`; `src/continuous_improvement.py`; `src/weekly_intelligence.py` | The current customer confidence is categorical (LOW/MODERATE/HIGH), not a calibrated probability. Weekly realized-trade statistics calculate a win rate from the live journal. Neither should be relabelled as a calibrated paper win probability. |
| P1 | Weekend schedule safety | `.github/workflows/weekly-intelligence.yml`; `tests/test_weekly_intelligence.py` | Saturday/Sunday schedules exist, but the workflow has no dry-run input and its validation step runs `test_run_policy.py` rather than the weekly-intelligence test module. Concurrency uses `cancel-in-progress: true`; retries/manual dispatch need idempotent delivery protection and visible diagnostics. |

### Additional confirmed structure

- `src/decision_object.py` is already the shared analysis/trade-plan renderer input; reuse it as the source of truth.
- `src/discord.py` already has event-based delivery, retry handling and a splitter tested to preserve long content. Keep that event sender separate from the missing weekly digest entry point.
- `src/telegram_delivery.py` has bounded transient retries.
- `src/paper_execution.py` is a separate quote/latency fill-quality simulator. It is not the same model as the M5 OHLC signal grader.
- `supabase/migrations/20261212160000_signal_plan_ledger_and_missed_mfe.sql` currently stores TP1–TP4 in the signal ledger; the requested ticket contract extends through TP5 and requires a deliberate schema/contract alignment during a later implementation.
- Open PR [#191 — deterministic execution authority lock](https://github.com/DocDoxDog/Intraday-Oi/pull/191) is still open and touches the decision/narrative contract. Review its overlap before implementation; this document does not merge or modify it.

## 3. Target customer-output contract

### 3.1 Analysis prose

- Keep the existing Telegram head exactly: `📊 XAUUSD MARKET ANALYSIS — {time} น.`
- Write medium-length, connected prose that synthesizes the evidence and explains why the market is behaving as described. Do not paste raw metrics as a substitute for analysis.
- Keep evidence interpretation (price structure, OI/GEX semantics, volatility, macro/news, conflicting evidence and data limitations) in prose.
- Do not include commands, Entry, SL, TP1–TP5, trigger, order type, or executable instructions in the analysis card. This prohibition applies to English and Thai variants and to fallback prose.
- A categorical confidence label may remain only if it is clearly qualitative. Do not render a percentage or probability unless it has been calibrated and validated separately.

### 3.2 Trade tickets

The primary ticket and an optional backup ticket are separate from analysis prose. Each ticket may contain only:

- Side
- Order type
- Entry
- SL
- TP1–TP5
- Short-lived metadata: stable signal ID, issued/as-of timestamp, expiry timestamp/TTL, instrument and evidence/version reference needed to identify the ticket

Do not add narrative explanations, market thesis, trigger prose, confirmation prose, RR commentary, cancellation instructions, or watch levels to the ticket payload. Those belong in the analysis or internal diagnostics, not the customer ticket.

### 3.3 Validation and rendering

- Validate side/order-type compatibility, finite positive prices, stop on the risk side, target direction and strict TP progression, required fields, source freshness, evidence completeness and expiry.
- Render the primary ticket only when all primary validation gates pass.
- Render a backup only when it independently passes the same gates and is genuinely source-derived. Backup is optional; never create a placeholder to fill space.
- If validation fails, render no ticket. Do not downgrade a failed ticket into a partly populated executable-looking card.
- Ticket TTL must be enforced at render/send time, not merely printed as metadata.

## 4. News event contract

Every event must expose independent fields for:

1. **Identity:** canonical event ID, source IDs/provenance and canonical event timestamp (UTC); presentation timezone is derived, never used as identity.
2. **Publication and observation:** published timestamp, retrieved/observed timestamp and any provider-specific calendar retrieval timestamp.
3. **Surprise:** actual, forecast and previous values; numeric surprise only when types, units, period and source provenance validate. Otherwise mark it unavailable/invalid rather than coercing text into a number.
4. **Reaction:** measured price response with its instrument, reference price, observation window and timestamp. A missing reaction is not a neutral reaction.
5. **Fetch health:** per-source status (OK, PARTIAL, FAILED), retrieval timestamp, item count and sanitized error metadata.

A successful fetch with zero matching events is `NO_ITEMS`. A failed fetch is `FETCH_FAILED`. A partial fetch is `PARTIAL`. Never convert fetch failure into “no news”.

Event phase is a separate lifecycle dimension. Outbox identity must include the canonical event ID and phase so a legitimate later phase can be delivered once without confusing it with a duplicate source record.

## 5. Delivery outbox contract

Use one durable outbox record per:

`(channel, recipient_id, canonical_event_id, phase)`

Required state and behavior:

- States: `PENDING`, `IN_FLIGHT`, `SENT`, `PARTIAL`, `FAILED`.
- Unique constraint on the logical delivery key; retries update the same record rather than create a new logical delivery.
- Store attempt count, created/updated/sent timestamps, message/chunk counts, channel response reference and sanitized failure detail.
- A recipient failure must not overwrite another recipient's result.
- A phase retry must not suppress a different phase of the same event.
- Persist partial progress so a retry does not silently claim full success or blindly duplicate already acknowledged chunks.

### Channel-specific decisions

- **Telegram:** preserve current customer report order and existing head. Reuse the current bounded retry transport; write per-recipient/per-phase outbox state.
- **Discord:** retain the existing event sender and long-message splitter. Implement the weekly digest sender called by `weekly_intelligence`, or remove the unsupported call/contract. The preferred path is to implement it because the weekly workflow and caller already declare the capability.
- **LINE:** replace silent slicing with deterministic chunking that preserves every character within LINE limits. Audit each recipient and chunk; explicitly report PARTIAL/FAILED and never count clipped text as delivered.

## 6. Signal ledger and outcome contract

- Derive a stable idempotency key from the immutable logical signal identity (instrument, route, side, order type, as-of time, entry/stop/targets and contract version). Persist the key under a unique constraint and make repeated heartbeat writes idempotent.
- Keep `signal_id` stable across retries. A changed plan is a new signal version/identity, not an overwrite of prior evidence.
- Persist a versioned immutable evidence snapshot at signal time, including source timestamps/freshness, market-state inputs, validated plan fields and provenance. Missing evidence remains explicitly missing.
- Align the persisted target ladder with TP1–TP5; do not silently truncate a fifth target in the signal ledger or grader.
- Paginate every bounded dataset. Expose page/cursor completion, rows fetched, eligible signals, excluded signals by reason, filled, unfilled, expired, graded, not-ready and failed counts. A configured cap must be visible and must not be presented as a complete denominator.
- Keep outcome classes separate: filled paper outcomes, expired/unfilled signals, not-triggered signals, invalid data and not-ready outcomes.
- The M5 OHLC grader remains explicitly a paper path proxy. Quote-based fill simulation, spread/slippage and broker execution must remain separately identified. Never call gross proxy R “realized P&L”.
- Live journal P&L and paper outcome metrics must use distinct queries, labels, denominators and reporting sections.

## 7. Continuous-improvement and statistics contract

- Read the closed paper-outcome count from the persisted paper ledger for the configured instrument, execution model and horizon; remove the hard-coded zero input.
- Count only eligible completed/filled paper outcomes for the sample gate. Report expired/unfilled and not-triggered signals separately; they do not become wins or losses.
- Preserve the research-only promotion gate. No paper outcome metric may promote a model or alter production thresholds automatically.
- Do not show a win rate when the sample is too small, the denominator is incomplete, the outcome population is mixed, or uncertainty is too wide. When shown, include (n), the exact denominator definition and an uncertainty interval.
- Do not expose an uncalibrated model score, confidence label or raw hit ratio as a probability of winning.

## 8. Weekend workflow contract

The Saturday recap and Sunday forward plan remain separate modes. Before enabling or changing the schedule, require:

- A dry-run mode that builds the report and diagnostics without sending to any channel.
- Idempotency key by report mode + reporting period + channel + recipient.
- Explicit diagnostics for source health, snapshot/news row counts, report generation, recipients selected, each channel result, skipped reason and elapsed time.
- A stable concurrency policy that does not leave a cancelled run half-delivered without recoverable outbox state.
- Tests for dry-run/no-send, duplicate invocation, partial channel failure/retry, empty data, source outage, timezone/week boundaries, and weekly Discord delivery.
- CI must run the weekly-intelligence tests, not only import/compile or unrelated policy tests.

## 9. Implementation order after this document

1. **Contract lock:** finalize the analysis/ticket schema, preserve Telegram head, define validation and backup omission behavior.
2. **News identity and health:** canonicalize event ID/time; return typed source health; validate surprise independently from reaction.
3. **Delivery reliability:** durable per-channel/recipient/phase outbox; repair LINE chunking/audit; implement or remove weekly Discord sender.
4. **Research integrity:** stable signal idempotency, immutable evidence snapshot versioning, TP5 alignment, pagination and explicit denominators.
5. **Metrics and schedule:** connect closed paper outcomes to the research-only improvement gate; add uncertainty-aware statistics and weekend dry-run/idempotency/diagnostics/tests.

Do not combine these phases into one broad refactor. Each phase needs focused regression tests at the domain boundary and independent verification of the persisted and customer-visible behavior.

## 10. Verification status

This document is based on GitHub source, migration, workflow, test and PR inspection at the audited `main` SHA above. It is a design/audit artifact only.

- No application code or tests were changed.
- No local test suite or GitHub Actions workflow was executed by this audit.
- No Supabase migration was applied.
- No Telegram, LINE or Discord message was sent.
- No cron or new workflow was enabled.
- No live or paper trading permission was changed.
