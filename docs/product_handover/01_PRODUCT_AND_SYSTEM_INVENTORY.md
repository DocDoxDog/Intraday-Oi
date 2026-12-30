# 01 — Product and System Inventory

**Status:** Repository inventory plus live Supabase audit.  
**Audit date:** 2026-12-26.  
**Important:** This document deliberately distinguishes repository implementation from deployed production capability.

## 1. Product definition

Intraday-Oi is an XAUUSD intraday market-intelligence and trade-plan research system. Its product promise should be:

> Explain the current market state using timestamped evidence, identify what changed, show the strongest competing interpretation, publish only a valid risk-defined plan, and preserve enough point-in-time data to measure whether the analysis was useful.

It should not promise that options positioning predicts direction with certainty, that an OHLC level touch equals a real fill, or that a model confidence score is a calibrated probability unless the score has been validated.

## 2. End-to-end architecture

~~~mermaid
flowchart TD
  A[External market and news sources] --> B[Collectors and source adapters]
  B --> C[Raw observations and provenance]
  C --> D[Normalization and quality gates]
  D --> E[Canonical market state]
  E --> F[OHLC and price journey]
  E --> G[Options OI / Greeks / IV / GEX]
  E --> H[Macro / news / COT / economics]
  F --> I[Feature and event synthesis]
  G --> I
  H --> I
  I --> J[Deterministic decision and risk gates]
  J --> K[Governed LLM narrative]
  K --> L[Telegram / LINE / Discord]
  J --> M[Trade plan journal and event ledger]
  M --> N[Paper-path outcome]
  M --> O[Broker read-only event adapter]
  O --> P[Broker order / position projection]
  N --> Q[Research and performance analytics]
  P --> Q
  C --> R[Data health and source freshness]
  R --> J
~~~

The architecture should preserve a strict separation between:
- Market observations and interpretations.
- Strategy plan state and execution state.
- OHLC-based paper outcomes and broker-confirmed outcomes.
- A customer message and the underlying truth it reports.

## 3. Data acquisition

### 3.1 QuikStrike / CME options positioning

**REPO-VERIFIED:** README describes Playwright-based QuikStrike scraping. The current scraper parses the Open Interest View image-map tooltip fields rather than relying on OCR. It retains strike-level values and raw series. The documented strike fields include:
- Strike.
- Call, Put and Straddle premium / settlement fields where present.
- Implied volatility.
- Call/Put Delta.
- Gamma, Vega and Theta.
- Call/Put/Total Open Interest.
- Expected range bands and delta markers where the source exposes them.

Important semantic rules:
- Open Interest is a position stock, not intraday traded volume.
- A difference between snapshots is ΔOI only when comparable snapshots exist.
- Never synthesize volume from a single OI snapshot.
- A missing field is UNKNOWN, not zero.
- The free QuikStrike view may not expose all intraday fields.

**OPEN-PR / source limitation:** The source diagnostic recorded Gold OI chart series without an explicit source trade date/timestamp. The diagnostic therefore marked the data as needing a source date rather than declaring it fresh. A source screenshot or successful HTTP response is not, by itself, proof of the underlying market-data timestamp.

### 3.2 Twelve Data / spot and OHLC

**REPO-VERIFIED:** README and source code describe Twelve Data as the source for XAU/USD spot and OHLC context. The pipeline uses H4, H1, M15, M5 and M1 bars when available. Technical analysis includes EMA50/EMA200, ATR, RSI, Bollinger Bands, VWAP, pivots, market structure, BOS/CHoCH, liquidity sweep, FVG and Fibonacci context.

The Supabase client has an OHLC upsert path that normalizes bar timestamps to UTC, marks whether a bar has closed, deduplicates overlapping bars and writes source/instrument/timeframe/bar-time provenance.

**Important design rule:** a forming candle must not be treated as a closed candle. Every price-path calculation must state its as-of clock, coverage and final-bar policy.

### 3.3 Futures-to-CFD basis

**REPO-VERIFIED:** README describes a same-snapshot spot/futures basis calculation:
- Basis = Futures price − Spot price.
- CFD-equivalent level = Futures level − Basis.

Do not mix futures strike levels and CFD OHLC without an explicit, timestamped basis conversion. The conversion itself must be persisted with the source timestamps and calculation version so historical research can reproduce it.

### 3.4 News, macro, COT and physical economics

**REPO-VERIFIED:** Source modules and workflows include:
- News announcements and event reconciliation.
- Macro state and event context.
- CFTC COT positioning.
- Gold market economics / World Gold Council observations.
- Event outcome measurement and market reactions.
- Weekly recap and next-week plan.

Historical values must retain event time, publication time, retrieval time, revision time and source identity. Revised economic releases must not overwrite the original release value.

### 3.5 CME cross-asset diagnostics

**NEEDS-VALIDATION:** The prior read-only diagnostic recorded HTTP 403 for CME Silver and WTI public quote / volume-and-OI pages, and the CME OAuth options analytics adapter was CONFIG_MISSING because credentials were not configured. Do not describe those feeds as live until entitlement, credentials and source timestamps are verified.

## 4. Analysis and feature engineering

The repository contains a broad set of analytical modules. The following inventory is based on module names and inspected function entry points; it is not a claim that every feature is active in the production schedule.

| Domain | Relevant modules | Purpose |
|---|---|---|
| OI and positioning | scraper.py, parser.py, oi_intelligence.py, oi_positioning.py, multi_expiry.py | Normalize strike data, OI totals, expiration structure and positioning |
| Gamma / options | gex.py, iv_analytics.py, expiry_intelligence.py, options_data_quality.py, options_probability.py | Greeks, GEX, gamma regimes, expiry quality and probability context |
| OHLC / technicals | twelve_data.py, technical_analysis.py, ohlcv_store.py, live_price_refresh.py | Multi-timeframe candles, trend, volatility and structure |
| Price path / market psychology | market_psychology.py, desk_voice.py | Price journey, wall interactions, positioning hypotheses and narrative evidence |
| Flow / liquidity | market_flow_engine.py, order_flow.py, liquidity_engine.py, liquidity_map.py, squeeze_engine.py | Flow, liquidity, squeeze and market microstructure hypotheses |
| Macro / cross-domain | macro_state.py, macro_event_engine.py, macro_causality.py, cftc_cot.py, gold_economics.py, multi_domain_engine.py | Macro catalysts and broader gold-market context |
| Decision and risk | decision_object.py, decision_engine.py, direction_gate.py, risk_engine.py, trade_plan_engine.py | Canonical decision, action gate, risk and trade ticket validation |
| Memory and research | historical_memory.py, market_memory.py, thesis_memory.py, point_in_time.py, continuous_improvement.py | Historical context, thesis continuity, point-in-time controls and research loops |

### 4.1 Price-path interpretation

**OPEN-PR:** PR #230 adds M1 refresh controls and price-journey analysis across short and longer windows. It connects the path of price to option-wall interactions and market narrative.

The intended analyst question is not merely “price is above/below a wall.” It is:
- Where did price start over the measured window?
- What was the path and range?
- Which confirmed levels were approached, crossed, rejected or accepted?
- Did price close beyond the level or only wick through it?
- Was the move supported by current options evidence?
- Did the options snapshot have enough coverage and a comparable timestamp?
- What observation would invalidate the current interpretation?

Do not infer dealer intent or participant identity as fact from price and OI alone. Use labelled hypotheses with evidence and counter-evidence.

### 4.2 Options and OI interpretation

The options layer should distinguish:
- OI stock from volume flow.
- Snapshot-to-snapshot ΔOI from traded volume.
- Call/Put OI concentration from aggressive buyer/seller flow.
- Gamma exposure estimate from directly observed exchange positioning.
- Per-expiry GEX from aggregate multi-expiry exposure.
- A valid gamma flip from a level computed on incomplete or mixed-basis data.

Options sufficiency gates should report row coverage and field coverage. Missing Greeks, IV or OI must disable dependent calculations rather than be imputed.

### 4.3 Canonical decision object and narrative

**REPO-VERIFIED:** The repository contains a DecisionObject layer, evidence fusion, deterministic analyst/risk gates and LLM gateway/verifier modules. README states that the LLM is a downstream adapter and the repository does not select or call Gemini directly; it sends a governed request to the supaBOT gateway.

The LLM should explain the evidence, not invent it. The canonical decision must own action, levels, timestamps, confidence semantics, data-health state and invalidation conditions. Channel formatters may change presentation, not facts.

## 5. Trade plan and lifecycle

The plan engine validates route, side, entry, stop, targets, risk/reward and confirmation conditions. The journal stores plan records and event transitions. The lifecycle model is intended to preserve a stable plan identity across repeated heartbeats and material plan changes.

Distinguish:
- Plan created / published.
- Plan triggered by market price.
- Plan invalidated / expired / superseded.
- Paper entry / target touch inferred from OHLC.
- Broker order submitted / accepted / rejected / cancelled.
- Broker deal fill.
- Broker position open / partially closed / closed.
- Realized net P&L and remaining floating P&L.

A price touching an entry or target is not a broker fill. An OHLC path is a research proxy, not execution evidence.

## 6. Broker execution monitoring

**OPEN-PR:** PR #230 adds a provider-neutral event normalizer and projection logic in execution_monitor.py, plus an additive SQL design migration.

The proposed event ledger includes:
- Broker, account alias and provider event ID.
- Plan ID, client order ID, broker order ID, position ID and deal ID.
- Event type and event timestamp.
- Instrument, side, order type and requested/filled volume.
- Deal price, entry/exit type, commission, swap, fee and currency.
- Position snapshot, average entry, first fill timestamp and current SL/TP.
- Raw event payload, received timestamp and event-source identity.

The proposed projections separate broker orders and broker positions. The renderer distinguishes order acknowledgement from fill, and position snapshot from deal-history proof. It also avoids claiming a TP unless an actual close deal can be matched to the plan target within the defined tolerance.

**Not connected:** No MT5/Exness terminal adapter or authenticated broker webhook is connected. No broker account is linked. The new broker event migration is not applied to the live Supabase project. Actual execution events are not yet delivered through the customer notification outbox. PR #230 explicitly keeps order placement permissions disabled.

## 7. Customer delivery

The platform delivery design in PRs #227–229 assigns different roles:
- Telegram: detailed working desk and full analyst brief.
- LINE: compact mobile digest and dedicated daily plan.
- Discord: Asia pulse, London and New York deep dives, and operational event stream.

The delivery contract requires a single canonical decision object, source freshness, explicit missing-data status, event idempotency and recipient-scoped authorization. Critical events and lifecycle alerts should not be held behind routine cooldowns.

Current delivery implementation and proposed target must be checked separately per PR. PRs #227–230 remain Draft and unmerged at the audit point.

## 8. Current persistence reality

### 8.1 Connected Supabase project

**LIVE-VERIFIED:**
- Project name: OI BOT.
- Region: ap-southeast-1.
- PostgreSQL engine: 17; reported version 17.12.0.010.
- Project status: ACTIVE_HEALTHY.
- Public tables found: quant_forecast_scores, quant_trade_reviews, market_news_revisions, market_news_reactions.
- Row counts for those four tables: zero.
- Applied migration history exposed by the Supabase tool: two records, versions 20261222040015 and 20261222040927.
- Edge Functions found: zero.

### 8.2 Repository migration inventory

The inspected feature branch contains 36 SQL migration files plus a migration README. They cover initial schema, screenshots, customers, OI intelligence, multi-expiry options, news, delivery state, OHLC warehouse, flow intelligence, trade-plan journal, customer access lockdown, delivery observability, outcome research, news revisions, gold economics, paper execution, signal-plan ledger, delivery outbox, lifecycle events, analyst continuity, quality tracking and broker execution.

This is a material mismatch between the repository migration inventory and the live migration ledger/table inventory. Some migrations may have been manually applied, omitted from the migration ledger, applied in a different project, or rolled back. The exact cause is UNKNOWN until a schema diff and migration-history reconciliation is completed.

Do not blindly replay the repository migration directory against production.

### 8.3 Existing code/data-model mismatches to investigate

- src/supabase_client.py writes OHLC to public.market_bars.
- The migration named 019_ohlcv_warehouse.sql creates public.market_ohlcv.
- PR #223's preflight expects both market_bars and market_ohlcv.
- The current live public schema inspection did not show either table.

The PM should make the canonical bar table decision explicit and require a migration compatibility plan before engineering changes table names.

## 9. Current limitations

1. No confirmed broker adapter or live broker event stream.
2. No proof that the intended production tables from the repository are present in the connected Supabase project.
3. No persistent, verified full historical archive across every analytical source.
4. QuikStrike source timestamp/trade-date quality is a known gating issue.
5. CME Silver/WTI and OAuth options diagnostics were blocked by 403/configuration in the previous read-only diagnostic.
6. Price-path CI on PR #230 currently fails four tests; see the evidence register.
7. The public RLS event-trigger function finding remains on the connected Supabase project.
8. No Edge Functions were found in the connected project.
9. No verified cost/volume forecast has been completed for M1 persistence at full retention.

## 10. Product boundary

The product is an analysis, decision-support, research and monitoring system. It is not yet a broker execution engine. The broker adapter must remain read-only until separate product, compliance, security and operational approval is obtained.
