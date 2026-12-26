# 02 — Supabase Analytics Data Platform Blueprint

**Status:** PROPOSED target architecture informed by LIVE-VERIFIED schema inspection and repository code.  
**Do not apply this document as a production migration.**

## 1. Executive recommendation

Yes, Supabase should be upgraded, but the first task is not “add every analytics table.” The first task is to make the existing data contract real and reproducible.

Recommended order:

1. Reconcile the live schema and migration ledger against the repository.
2. Fix the live SECURITY DEFINER function permission finding.
3. Prove the runtime can persist and read its core market, plan, event and delivery data.
4. Add a versioned point-in-time analytical data layer.
5. Add high-volume time-series partitioning and retention only after measuring actual write volume and query patterns.
6. Add research outcomes and performance marts on top of verified facts.

## 2. Current Supabase audit

| Item | Observed state | Interpretation |
|---|---|---|
| Project | OI BOT | Connected project identified |
| Region | ap-southeast-1 | Singapore region |
| PostgreSQL | 17.12.0.010 / engine 17 | TimescaleDB must not be assumed available |
| Status | ACTIVE_HEALTHY | Database service reports healthy |
| Public tables | 4 | Only four appeared in the public schema inspection |
| Rows in those 4 tables | 0 | No quality/revision research rows yet |
| Migration ledger | 2 records | Significant mismatch with repository migration directory |
| Edge Functions | 0 | No deployed Edge Function found |
| RLS | Enabled on the 4 tables | Advisor reports no RLS policies on those four tables |
| Security function | public.rls_auto_enable() | SECURITY DEFINER executable by anon and authenticated |
| Installed extensions | pgcrypto, uuid-ossp, pg_stat_statements, supabase_vault among platform extensions | See exact extension state in evidence register |
| pg_partman / pg_cron / vector | Available in extension catalog but not installed | Optional capabilities, not active services |

### Security finding

Supabase Advisor reports:
- anon can execute public.rls_auto_enable().
- authenticated can execute public.rls_auto_enable().
- The function is SECURITY DEFINER.

A proposed fix is present in open Draft PR #225, but the live project still reports the issue. Treat this as a priority security remediation. Do not assume a repository PR fixes a connected database until the migration is applied and Advisor is re-run.

## 3. Target logical architecture

~~~mermaid
flowchart TB
  subgraph INGEST[Ingestion and provenance]
    S[Source registry]
    R[Ingestion runs]
    O[Immutable raw observations]
    H[Source health events]
    S --> R --> O
    R --> H
  end
  subgraph FACTS[Normalized market facts]
    B[OHLC bars]
    OC[Options chain snapshots]
    N[News and macro events]
    COT[COT / gold economics]
    O --> B
    O --> OC
    O --> N
    O --> COT
  end
  subgraph INTEL[Versioned intelligence]
    F[Feature snapshots]
    W[Wall / structure events]
    D[Decision runs and evidence]
    B --> F
    OC --> F
    N --> F
    COT --> F
    F --> W
    F --> D
  end
  subgraph PLAN[Plan and execution]
    P[Trade plans and versions]
    PE[Plan event ledger]
    PP[Paper path outcomes]
    BE[Broker event ledger]
    BO[Broker order projection]
    BP[Broker position projection]
    D --> P --> PE
    PE --> PP
    PE --> BE --> BO
    BE --> BP
  end
  subgraph ANALYTICS[Research and delivery]
    Q[Forecast and strategy evaluation]
    OUT[Notification outbox]
    AUD[Delivery attempts and audit]
    PP --> Q
    BP --> Q
    D --> OUT --> AUD
  end
~~~

## 4. Data-layer principles

### 4.1 Immutable evidence before mutable summaries

Keep original provider observations immutable. Corrections or revised releases create new observations linked to the prior observation; do not silently overwrite the original.

Keep current-state tables as rebuildable projections:
- Latest source health.
- Current option-chain snapshot.
- Current market state.
- Active trade plan.
- Current broker order / position.
- Current delivery status.

An event ledger is the historical truth; a projection is a convenience for reads.

### 4.2 Three timestamps are mandatory

For every source observation, retain at least:
- source_as_of_at: when the provider says the data describes the market.
- received_at: when our collector received it.
- normalized_at: when our pipeline validated and normalized it.

For event-driven sources also retain:
- event_at: when the underlying market/news event occurred.
- published_at: when the publisher released the information.
- revised_at: when a correction/revision became available.

This distinction is essential for source freshness, latency analysis and look-ahead-bias prevention.

### 4.3 Version every derived feature

Persist:
- feature_schema_version.
- calculation_version / code commit.
- source observation IDs.
- input snapshot IDs.
- basis conversion version.
- options expiry selection and contract mapping.
- quality gates and missing fields.
- as-of timestamp.

A historical feature must be reproducible from the exact observations available at the decision time.

### 4.4 Explicit unknowns

Use NULL plus a quality status for unknown/missing values. Do not coerce missing OI, volume, Greeks, IV, price, timestamps or execution evidence to zero.

## 5. Proposed domain model

The proposed model is intentionally split into bounded domains.

### A. Reference and source registry

| Entity | Purpose | Key fields |
|---|---|---|
| instruments | Canonical instrument identity | instrument_id, symbol, asset_class, quote_currency, tick_size |
| venues | Exchange / broker / market venue | venue_id, venue_code, timezone |
| data_sources | Provider and product/source contract | source_id, provider, product, entitlement, expected_interval |
| source_instrument_map | Provider symbol to canonical instrument | source_id, provider_symbol, instrument_id, valid_from, valid_to |
| source_freshness_policy | Per-source freshness SLA | source_id, max_age_seconds, required_for_decision, policy_version |

### B. Ingestion and raw evidence

| Entity | Purpose | Key fields |
|---|---|---|
| ingestion_runs | One collector invocation | run_id, source_id, started_at, finished_at, status, row_count, error_code, code_sha |
| source_observations | Immutable source observation metadata | observation_id, source_id, source_as_of_at, received_at, payload_hash, schema_version, object_path |
| source_health_events | Source outage, stale, recovery and quality transitions | source_id, event_type, observed_at, age_seconds, detail |
| raw_payload_archive | Object-store pointer and retention metadata | observation_id, bucket, object_path, checksum, expires_at |

Large raw payloads should normally be stored in a private object-storage bucket, not copied into every downstream feature row. Postgres keeps the hash, timestamps, source ID, parse status and object pointer.

### C. Normalized market facts

| Entity | Purpose | Key fields |
|---|---|---|
| market_bars | Canonical OHLCV bars | source_id, instrument_id, timeframe, bar_open_at, bar_close_at, OHLC, volume, is_final, revision |
| options_chain_snapshots | One capture of a specific expiry/contract universe | snapshot_id, source_id, instrument_id, expiry, trade_date, source_as_of_at, captured_at, underlying_price, basis_id |
| option_strike_observations | Strike-level options data | snapshot_id, strike, option_type, OI, volume_if_reported, IV, delta, gamma, vega, theta |
| market_basis_observations | Spot/futures/CFD basis facts | basis_id, spot_source_time, futures_source_time, spot_price, futures_price, basis_value, conversion_version |
| macro_events | Scheduled macro event identity | event_id, provider_event_id, event_time, currency, impact, title |
| macro_event_revisions | Actual/forecast/previous revision history | event_id, revision_at, actual, forecast, previous, revised_previous, source_id |
| news_items | Canonical news item | news_id, source_id, published_at, event_at, title, category, impact |
| cot_observations | Weekly positioning | report_date, category, long, short, net, source_id |
| gold_economics_observations | Physical/official gold-market series | series_code, observation_period, value, unit, source_id |

Do not store option chain snapshots as one unstructured JSON blob only. Keep the raw payload pointer for replay, but normalize strike rows for query and research.

### D. Analytical feature and decision layer

| Entity | Purpose | Key fields |
|---|---|---|
| market_feature_snapshots | Versioned feature vector for one as-of time | feature_snapshot_id, instrument_id, as_of_at, feature_version, source_quality, feature_json |
| price_journey_windows | Measured path over 1m/5m/15m/1h windows | feature_snapshot_id, window, start/end, coverage, return, range, path_status |
| structure_events | BOS/CHoCH/sweep/FVG and related market events | event_id, instrument_id, timeframe, event_at, level, event_type, evidence |
| wall_interaction_events | Price reaction around Call/Put walls | event_id, snapshot_id, wall_type, level, price_basis, reaction, confirmation, outcome_horizons |
| gamma_state_snapshots | Per-expiry and aggregate gamma state | feature_snapshot_id, expiry, net_gex, flip, gamma_regime, coverage |
| decision_runs | One deterministic decision calculation | decision_id, feature_snapshot_id, decision_version, action, bias, confidence_semantics |
| decision_evidence | Evidence and counter-evidence supporting the decision | decision_id, evidence_type, direction, source_observation_id, weight, quality |

### E. Plans, paper path and broker execution

| Entity | Purpose | Key fields |
|---|---|---|
| trade_plans | Stable plan identity | plan_id, instrument_id, created_at, expires_at, strategy_version |
| trade_plan_versions | Immutable material plan revisions | plan_version_id, plan_id, version, side, route, entry, stop, targets, risk |
| trade_plan_events | Append-only lifecycle events | event_id, plan_id, event_key, event_type, occurred_at, evidence |
| paper_execution_events | OHLC-based paper events | plan_id, event_type, bar_time, price, ambiguity_status, method_version |
| trade_execution_events | Broker event ledger | broker_event_id, account_alias, order/position/deal IDs, event type, occurred_at, received_at |
| trade_execution_orders | Rebuildable order projection | broker_order_id, plan_id, status, requested_volume, filled_volume, avg_fill_price |
| trade_execution_positions | Rebuildable position projection | broker_position_id, plan_id, status, open/closed volume, realized net P&L |
| execution_reconciliations | Mismatch between event ledger and broker snapshot | position_id, checked_at, expected_volume, observed_volume, flags |

Never combine paper outcomes and broker outcomes into one unlabelled win-rate table.

### F. Delivery and research

| Entity | Purpose | Key fields |
|---|---|---|
| delivery_outbox | Durable, idempotent send claim | channel, recipient_id, event_id, phase, payload_hash, state, lease |
| delivery_attempts | Every send attempt and response | delivery_id, attempted_at, result, message_count, error |
| delivery_receipts | Successful recipient-scoped send | channel, recipient_id, event_id, sent_at |
| quant_forecast_scores | Probability forecast and resolved outcome | plan_id/decision_id, model_version, probability, outcome, resolved_at |
| quant_trade_reviews | Human/research classification of trade outcomes | plan_id, failure_type, gross_r, net_r, reviewed_at |
| strategy_evaluations | Aggregate performance by cohort | strategy_version, session, regime, sample_count, expectancy, drawdown |

## 6. Recommended schema boundaries

A pragmatic first release can keep operational tables in public for compatibility with the existing supabase-py/PostgREST code, but:
- Enable RLS on every public table.
- Revoke anon/authenticated privileges by default.
- Grant service_role only the required operations.
- Never expose service_role in the dashboard/browser.
- Keep internal helper functions in a non-exposed schema where possible.
- Expose only deliberately designed, read-only views or RPCs to an authenticated PM dashboard.

If a dedicated non-exposed schema is introduced, verify the chosen database access path. PostgREST only serves configured exposed schemas; changing schema names without updating client schema configuration will break existing calls.

## 7. Time-series strategy

### 7.1 PostgreSQL 17 constraint

Supabase documentation states that TimescaleDB is not available on Supabase Postgres 17. Do not design this project around hypertables or Timescale-specific functions.

Recommended baseline:
- PostgreSQL native declarative range partitioning by event/bar/snapshot time.
- Monthly partitions initially for OHLC and options observations; choose daily only if measured volume justifies it.
- Partition key must be included in unique/primary-key constraints.
- Query parent tables with explicit time filters so partition pruning can work.
- Keep indexes aligned to real query patterns, not every possible field.

### 7.2 Optional partition maintenance

pg_partman is available in the extension catalog but not installed in the connected project. It can automate native partition creation/maintenance after the parent tables have been designed and tested.

pg_cron is also available but not installed. The current system already uses GitHub Actions and an external 15-minute scheduler. Keep that as the initial orchestrator. Add pg_cron only when database-local maintenance jobs are justified, tested and observable.

### 7.3 Do not enable extensions just because they exist

- pg_partman: optional partition lifecycle management.
- pg_cron: optional database-local schedule.
- vector: optional semantic retrieval for text/news/research notes, not a replacement for numeric time-series queries or statistical backtests.
- TimescaleDB: not available for this Supabase Postgres 17 project per current Supabase migration guidance.

## 8. Retention and storage policy

Retention is a product and licensing decision, not merely a database setting.

Proposed starting policy for PM review:

| Data class | Hot Postgres | Archive | Notes |
|---|---|---|---|
| M1 OHLC | 6–12 months | Longer history where vendor terms permit | Keep enough history for intraday evaluation |
| M5/M15/H1/H4 OHLC | 2–5 years | Optional | Useful for regime and structure research |
| Full option strike snapshots | 6–12 months | Compressed archive if permitted | High row count; source licensing applies |
| Daily OI / COT | 3–5 years | Optional | Daily/weekly dimension, not intraday volume |
| Raw provider payloads | 30–90 days hot pointer | Object storage by policy | Retain hashes and lineage after payload expiry |
| Feature / decision snapshots | 2–5 years | Optional | Essential for reproducible point-in-time evaluation |
| Plan and execution events | Long-lived | Backup/archive | Audit and performance evidence |
| Images / charts | Private Storage with lifecycle | As required | Do not archive every heartbeat by default |

These ranges are starting assumptions, not approved retention. Before implementation, quantify rows/day, average payload size, indexes, storage, backup size, egress and source licensing.

## 9. Data quality and freshness contract

Every data domain should produce:
- Source identity.
- Provider as-of timestamp.
- Retrieval timestamp.
- Age in seconds.
- Expected cadence.
- Coverage ratio.
- Missing-field list.
- Basis / contract mapping validity.
- Finality status for OHLC.
- Quality status: LIVE, STALE, MISSING, PARTIAL, INVALID or UNKNOWN.
- Whether the feature is decision-eligible.

The decision engine must declare which sources are mandatory for each decision. A source that is stale must not silently become “live” because a newer collector run occurred.

## 10. RLS and security model

### 10.1 Internal writer

The current Python runtime obtains the Supabase client using SUPABASE_SERVICE_ROLE_KEY. This key bypasses RLS and must remain server-side in GitHub Actions / trusted workers only.

### 10.2 Public schema

For each public table:
1. Enable RLS.
2. Revoke default privileges from anon and authenticated.
3. Grant only the exact operations needed to service_role.
4. If a user-facing dashboard needs access, use a separate authenticated read policy with tenant ownership and minimal columns.
5. Add SQL policy tests for allow and deny cases.

### 10.3 Function security

Revoke direct EXECUTE on SECURITY DEFINER functions from PUBLIC, anon and authenticated unless there is a reviewed reason. Set a fixed search_path and schema-qualify object names. Keep event-trigger/helper functions out of the public Data API surface when possible.

The live rls_auto_enable() Advisor finding is a P0/P1 security backlog item. PR #225 is not a substitute for verifying the live project.

### 10.4 Multi-tenant future

If the product becomes customer-facing:
- Introduce tenant_id / workspace_id on customer-owned objects.
- Use app_metadata or a server-controlled membership table for authorization.
- Do not authorize using user-editable user_metadata.
- Add cross-tenant negative tests.
- Keep broker account IDs aliased; never publish account numbers in customer messages.

## 11. Migration reconciliation plan

This must precede any broad DDL work.

1. Freeze schema changes on production while auditing.
2. Export current schema, constraints, indexes, policies, functions, triggers and grants.
3. Compare current live schema to the repository migration sequence.
4. Compare migration ledger versions to the repository migration filenames.
5. Determine which changes were applied manually, on another project, or not applied.
6. Produce a baseline reconciliation migration or documented baseline, reviewed by the database owner.
7. Apply additive changes first in a staging branch.
8. Run schema preflight and RLS tests.
9. Deploy application code only after the required schema contract is present.
10. Keep rollback and backup restore instructions.

The repository's PR #223 introduces a non-blocking Supabase schema preflight. It should be reviewed and merged as part of the persistence reliability work, but it does not itself reconcile or create missing tables.

## 12. Suggested rollout sequence

| Phase | Supabase change | Exit condition |
|---|---|---|
| S0 | Security fix and read-only inventory | Advisor finding resolved; grants/RLS verified |
| S1 | Schema/migration reconciliation | Repository and live schema have a signed baseline |
| S2 | Core market/plan/outbox persistence | End-to-end write/read/replay tests pass |
| S3 | Source observation and feature snapshot layer | Point-in-time replay is deterministic |
| S4 | Broker event ledger | Demo broker events reconcile to snapshots |
| S5 | Research tables and aggregate views | Forecast and trade metrics reproduce from events |
| S6 | Partitioning/retention automation | Load test and cost forecast approved |

## 13. Supabase documentation references

- PostgreSQL partitioning: https://supabase.com/docs/guides/database/partitions
- pg_partman: https://supabase.com/docs/guides/database/extensions/pg_partman
- TimescaleDB to pg_partman migration guidance: https://supabase.com/docs/guides/database/migrating-to-pg-partman
- Supabase Cron: https://supabase.com/docs/guides/cron
- Row Level Security: https://supabase.com/docs/guides/database/postgres/row-level-security
- Securing the Data API: https://supabase.com/docs/guides/api/securing-your-api
- Current changelog: https://supabase.com/changelog.md
