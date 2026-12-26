# 04 — Roadmap, Acceptance Criteria and Risk Register

**Status:** Proposed delivery plan for Product Manager review.

## 1. Prioritization

The roadmap is deliberately ordered by data trust before analytical breadth. New model sophistication has low value if the input history is incomplete, timestamps are ambiguous or outcomes are not attributable.

## 2. Phase roadmap

### Phase 0 — Security and schema truth (P0)

**Objective:** Know what the live database contains and remove known exposure.

Work:
- Resolve public.rls_auto_enable() execution permissions.
- Export current live schema, grants, RLS policies, indexes, triggers and function definitions.
- Compare live migration ledger with the repository migration directory.
- Identify missing tables and RPCs required by the runtime.
- Resolve market_bars vs market_ohlcv naming and migration mismatch.
- Validate storage bucket access and current object inventory.
- Add a non-blocking schema preflight to the runtime workflow.
- Produce a signed baseline reconciliation plan.

Acceptance:
- Supabase Advisor no longer reports anon/authenticated execution of the event-trigger function.
- Every public table has explicit RLS and least-privilege grants.
- No secret/service-role key is present in browser code or public build artifacts.
- Migration ledger and schema diff are understood and documented.
- Read-only smoke tests verify required tables/RPCs.
- No migration is applied to production without backup and rollback plan.

### Phase 1 — Core persistence contract (P0)

**Objective:** Make the runtime's existing persistence reliable.

Work:
- Establish canonical market bar table.
- Verify options snapshot and multi-expiry tables.
- Verify news, macro and COT persistence.
- Verify trade_plan_journal, trade_plan_events and signal_plan_ledger.
- Verify delivery_outbox and delivery RPCs.
- Add ingestion run and source health event records.
- Add persistence success/failure and row-count audit.

Acceptance:
- A complete analysis run can be replayed from persisted evidence.
- A failed optional source does not erase valid data from other sources.
- A failed persistence operation is visible after customer delivery.
- No customer message claims data was persisted when it was not.
- Duplicate heartbeat does not duplicate plan or delivery events.

### Phase 2 — Point-in-time market data and features (P1)

**Objective:** Reconstruct what the system knew at each decision time.

Work:
- Add source registry and source-instrument mapping.
- Normalize source_as_of_at, received_at and normalized_at.
- Persist M1/M5/M15/H1/H4 OHLC with final-bar status.
- Persist options snapshot headers and strike rows.
- Persist basis conversion observations.
- Persist feature snapshots and source-quality gates.
- Persist price-path windows and wall-interaction events.
- Add versioned feature definitions and deterministic replay.

Acceptance:
- Given a decision ID, the system can reproduce its feature inputs.
- Historical queries never use a later source observation.
- Stale, incomplete and mixed-basis observations are ineligible where policy requires.
- Price path and wall events have coverage and outcome horizons.

### Phase 3 — Plan lifecycle and paper research (P1)

**Objective:** Track every plan from publication to paper outcome.

Work:
- Stable plan identity and immutable plan versions.
- Append-only plan event ledger.
- Separate paper path and broker execution states.
- MFE/MAE and fixed-horizon outcome resolution.
- OHLC ambiguity handling.
- Trade reviews and forecast scores.
- Cohort analytics by session, regime and source quality.

Acceptance:
- Every published plan has an ID, expiry and invalidation criteria.
- Every transition has a stable idempotency key.
- Paper path is never reported as actual execution.
- Outcome resolution is reproducible from the same bars and method version.
- Research labels are not written before their horizon has elapsed.

### Phase 4 — Broker read-only adapter (P1/P2)

**Objective:** Confirm real order/deal/position outcomes without allowing order placement.

Work:
- Build MT5/Exness demo adapter.
- Authenticate and sign event payloads.
- Deduplicate broker event IDs.
- Normalize order submitted/accepted/rejected/cancelled, deals and position snapshots.
- Handle split fills, partial exits, cancel-after-partial-fill, netting/hedging and restart/replay.
- Reconcile projections against broker snapshots.
- Route actual lifecycle notifications only after outbox and recipient tests.

Acceptance:
- One demo account has a stable alias.
- Event signatures and replay protection pass.
- Average fill, first fill time and volumes reconcile to broker history.
- Partial TP attribution uses actual close deals.
- Snapshot-only positions do not invent fill timestamps.
- Stop-out is distinct from planned SL.
- Shadow mode runs for at least one full trading week with all discrepancies explained.
- Order placement, modification and cancellation permissions remain disabled.

### Phase 5 — Research and PM analytics (P2)

**Objective:** Measure actual edge and operating quality.

Work:
- Data reliability dashboard.
- Price-path / options / wall-reaction dashboard.
- Plan funnel and execution dashboard.
- Forecast calibration dashboard.
- Strategy cohort analysis.
- Experiment registry and model promotion workflow.

Acceptance:
- Every chart shows sample size, period, cohort and version.
- Metrics distinguish paper and broker-confirmed outcomes.
- All results use out-of-sample evaluation and realistic costs.
- Model promotion has an auditable approval record.

### Phase 6 — Scale, retention and cost optimization (P2/P3)

**Objective:** Keep the data platform performant and cost-controlled.

Work:
- Measure actual write volume and storage growth.
- Partition high-volume tables with native Postgres partitioning.
- Evaluate pg_partman for partition maintenance.
- Evaluate pg_cron only if database-local jobs are useful.
- Archive older raw payloads to private object storage.
- Add query performance budgets and slow-query monitoring.
- Evaluate read replicas / warehouse export only after evidence of need.

Acceptance:
- Load test reflects expected daily rows and concurrent queries.
- Partition pruning is verified with EXPLAIN.
- Retention deletion is tested in staging and has an archive/restore path.
- Monthly storage/compute/egress cost forecast is approved.

## 3. Suggested epics and user stories

| Epic | Example story | Priority |
|---|---|---|
| Persistence integrity | As an operator, I can see which required tables/RPCs are missing after a run | P0 |
| Security hardening | As a database owner, I can verify no public role can execute privileged helper functions | P0 |
| Source lineage | As an analyst, I can see source as-of and received timestamps for every feature | P0 |
| OHLC warehouse | As a researcher, I can query closed bars by instrument/timeframe/time range | P1 |
| Options history | As a researcher, I can compare comparable expiry/strike snapshots | P1 |
| Decision replay | As a PM, I can reproduce why a decision was published | P1 |
| Plan lifecycle | As a trader, I can follow a plan through trigger, invalidation and outcome | P1 |
| Broker monitor | As an operator, I can distinguish order acknowledgement, fill, snapshot and close deal | P1 |
| Research analytics | As a quant researcher, I can compare expectancy and calibration by regime | P2 |
| Capacity management | As a platform owner, I can forecast retention and storage cost | P2 |

## 4. Non-functional requirements

| Area | Requirement |
|---|---|
| Data correctness | No silent coercion of missing values to zero |
| Temporal correctness | UTC storage; source, event, receive and normalize times separated |
| Reproducibility | Every decision links to immutable input observations and calculation version |
| Idempotency | Stable event IDs and unique keys for ingestion, plan, execution and delivery |
| Security | RLS, least-privilege grants, server-only secrets, signed broker events |
| Availability | Source failures are isolated; persistence degradation is surfaced |
| Performance | Explicit time filters and indexes; partition only when justified |
| Observability | Run IDs, correlation IDs, error codes, latency and reconciliation flags |
| Audit | Append-only evidence for plan, execution and delivery transitions |
| Licensing | Raw market data retained and distributed only within provider terms |

## 5. Risk register

| ID | Risk | Impact | Mitigation / owner |
|---|---|---|---|
| R-01 | Live schema differs from repository migration inventory | Runtime writes/reads fail or persist incompletely | DB owner: baseline and reconciliation before DDL |
| R-02 | Public SECURITY DEFINER function executable by client roles | Privileged function exposure | Security owner: resolve Advisor finding and verify live |
| R-03 | OHLC and options data use mismatched price bases | False wall interactions and levels | Data owner: basis_id and timestamp gates |
| R-04 | QuikStrike source timestamp missing | Stale/unknown OI presented as current | Data owner: fail closed without trade date |
| R-05 | OI interpreted as volume | Incorrect flow narrative | Quant owner: preserve stock/flow semantics |
| R-06 | OHLC bar touches treated as real fill | False trade performance | Trading systems owner: separate paper and broker evidence |
| R-07 | Event replay duplicates or reorders fills | Incorrect volume/P&L | Execution owner: idempotent event ledger and reconciliation |
| R-08 | Macro revisions leak into historical backtest | Inflated model performance | Research owner: point-in-time revisions |
| R-09 | Over-retention / market-data licensing breach | Cost or contractual risk | PM/legal: approved retention and distribution policy |
| R-10 | M1 write volume overwhelms DB | Cost and query latency | Platform owner: volume forecast, partition, archive |
| R-11 | Stacked PRs remain Draft/unmerged | Features described as live when not deployed | Release owner: dependency map and staged merge |
| R-12 | Small samples drive model selection | Overfit strategy | Research owner: OOS, N, confidence intervals |

## 6. Release gates

A phase is not complete because code merged. It is complete only when:
- Migration is applied to the intended environment.
- Schema preflight passes.
- Tests and RLS policy tests pass.
- Observability shows successful persistence.
- Replay and reconciliation tests pass.
- Runbook and rollback are documented.
- PM accepts the user-facing behavior and limitations.

## 7. PM decisions required

1. Is the first analytics consumer an internal operator/PM dashboard or a customer-facing product?
2. What is the required history depth for M1, M5, options and macro data?
3. Which sources are mandatory for each class of market decision?
4. Is the broker monitor strictly read-only for the foreseeable future?
5. Which broker/account is the first demo integration target?
6. What market-data licensing terms permit archival and customer redistribution?
7. What monthly Supabase/storage budget should constrain retention and refresh cadence?
