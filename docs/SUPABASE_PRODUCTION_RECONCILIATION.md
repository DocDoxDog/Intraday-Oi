# Supabase production schema reconciliation

**Audit snapshot:** 2026-12-27  
**Scope:** Repository migration history and the Supabase project inspected through the connected Supabase integration.  
**Change type:** Documentation only. This runbook does not apply, repair, or roll back any database migration.

## Current production snapshot (2026-12-28)

An earlier read-only snapshot on 2026-12-28 exposed 37 public tables: all 36 objects in the selectable runtime preflight contract plus the separate RPC-only `delivery_outbox`. RLS was enabled on all 37 observed tables. At that earlier snapshot the observed tables had zero rows; that zero-row count is historical and is not the current data count.

A later read-only inspection around 06:47 ICT on 2026-12-28 confirmed the same 37-table catalog and found persisted data:
- `market_bars`: 4,000 rows; latest `bar_time` age 30.5 minutes.
- `market_ohlcv`: 1,250 rows (1,249 closed); latest closed bar age 32.5 minutes.
- `options_flow_snapshots`: 1 row; latest `captured_at` age 26.0 minutes.
- `oi_exposure_snapshots`: 1 row; latest `captured_at` age 25.7 minutes.
- `market_news`: 22 rows; latest timestamp age 27.5 minutes.
- `news_announcements`: 12 rows; latest timestamp age 28.3 minutes.
- `market_state_snapshots`: 1 row; latest `as_of` age 28.3 minutes.
- `structural_nodes`: 12 rows; latest `observed_at` age 28.3 minutes.

These counts establish that data has been persisted, but the latest source timestamps were approximately 26–33 minutes old at query time. This is outside the previously configured 120-second freshness gate; do not describe these observations as a fresh LIVE feed or infer that the 15-minute heartbeat is healthy from row counts alone.

The `public.rls_auto_enable()` function remained executable by `service_role`, while EXECUTE was denied to `anon` and `authenticated`; the `ensure_rls` event trigger remained enabled. The remote migration ledger contains four `baseline_*` records and one revoke record without exact matching repository migration versions; the exact baseline SQL provenance remains unverified. Do not infer or fabricate migration source from table names, and do not run `supabase db push` until the full migration lineage is reconciled.

The prior audit sections below are retained as historical snapshots, not the current catalog state. A fresh workflow must still prove the Actions secret targets this project, PostgREST can see the core relations, normal writes succeed, and the final persistence gate passes.

### Repository DDL versus the current Production catalog

The repository contains `supabase/migrations/20261008120000_flow_intelligence_backbone_v1.sql`. It defines canonical DDL for `public.news_event_intelligence`, `public.llm_analysis_runs`, and `public.market_event_documents`, including indexes, RLS enablement, client-role revokes, and `service_role` grants. These three objects must **not** be described as lacking repository DDL.

A fresh read-only catalog inspection on 2026-12-28 found 37 tables in `public`; those three relations were not present in that snapshot. The remote migration ledger also did not contain version `20261008120000`. Because the SQL source for the remote `baseline_*` records has not been recovered, the catalog snapshot cannot establish whether a baseline once created these relations and they were later removed, or whether they were never created. Treat this as a migration-history and runtime-schema reconciliation gap—not as missing canonical DDL. The migration has foreign-key prerequisites that must be verified and rehearsed before any application; do not replay it or run a blind production migration.

The `news_bot` schema is a separate case: it was not present in the same catalog inspection, and the repository migration inventory does not provide a creation migration for `news_bot`, `deduped_digests`, `raw_events`, or `sent_log`. Keep that dependency unresolved until its owning subsystem supplies the canonical schema and an approved migration plan. Do not create placeholder relations merely to satisfy speculative consumers.

## Executive finding

The connected Supabase project is not aligned with the schema expected by the current application. Its `public` schema contains only:

- `market_news_reactions`
- `market_news_revisions`
- `quant_forecast_scores`
- `quant_trade_reviews`

The remote `supabase_migrations.schema_migrations` history contains only two records:

| Remote version | Remote name | Repository migration |
|---|---|---|
| `20261222040015` | `quality_tracking` | `20261222130000_quality_tracking.sql` |
| `20261222040927` | `news_revision_event_time` | `20261222140000_news_revision_event_time.sql` |

These version values do not match the prefixes in the corresponding repository filenames. Treat this as migration-history drift until the project is reconciled; do not infer that the rest of the repository migrations were applied.

Runtime logs from the production recovery run on 2026-12-26 confirm that PostgREST could not find several required tables, including `market_bars`, `market_ohlcv`, `options_flow_snapshots`, `market_news`, `trade_plan_journal`, `analyst_thesis_memory`, `news_announcements`, and `signal_plan_ledger`.

Before making a migration plan, verify that the GitHub Actions `SUPABASE_URL` secret points to the same project inspected during this audit. The secret value itself is not readable through the repository integration.

## Why a blind migration push is unsafe

The repository contains 37 SQL migration files. The migration README says applied files are immutable and specifically records a duplicate historical `011_` prefix:

- `011_gamma_table_full.sql`
- `011_news_announcements.sql`

Do not rename or reorder these files. Confirm how the installed Supabase CLI interprets their versions before attempting to replay the legacy sequence.

There are also unresolved dependencies:

1. `20261204185500_customer_access_lockdown.sql` alters `public.user_entitlements` and `public.delivery_events`. The repository migration inventory does not create these tables.
2. `20261204190000_delivery_event_observability.sql` alters `public.delivery_events`, but no in-repository migration creates that table.
3. `20261205120500_harden_news_bot_rls_initplan.sql` assumes the `news_bot` schema and its `deduped_digests`, `raw_events`, and `sent_log` tables already exist. No repository migration creates them, and the inspected database catalog did not contain a `news_bot` schema.
4. Several later migrations alter earlier tables and assume those earlier migrations have been applied in the correct state. The remote migration history does not establish that prerequisite state.

These are migration-graph blockers, not reasons to bypass the migrations or create placeholder tables. Identify the owning subsystem and its canonical DDL first.

## Preserve the two OHLCV contracts

Do not merge `market_bars` and `market_ohlcv` into one table merely because both contain candles.

- `market_bars` is the instrument/timeframe/bar-time series with source and provenance fields. It supports event and forward-outcome research.
- `market_ohlcv` is the symbol/timeframe/UTC-timestamp warehouse, including the XAUUSD/GC basis and closed-bar state used by lifecycle and plan reconciliation.

They represent different contracts and are both referenced by the application. Reconcile each against its writer, reader, indexes, uniqueness keys, and retention requirements.

## Required reconciliation sequence

### 1. Confirm project identity and preserve evidence

- Confirm the project reference embedded in the GitHub Actions `SUPABASE_URL` matches the project being inspected.
- Take a restorable database backup or export before any DDL.
- Export the complete remote schema: objects, columns, constraints, indexes, functions, triggers, grants, RLS flags and policies, extensions, schemas, and migration history.
- Save the exact repository commit and SHA-256 hashes of all migration files used in the reconciliation.

### 2. Build an explicit migration dependency graph

For every migration, record:

- tables, views, sequences, types, schemas, functions, triggers, and extensions it creates or changes;
- every referenced object that must already exist;
- grants, revokes, RLS policies, and security-definer/search-path changes;
- whether the operation is additive, data-transforming, or destructive;
- the evidence that the remote database already has the expected result.

Do not treat a migration as applied merely because a table with a similar name exists. Compare the actual columns, types, nullability, defaults, constraints, indexes, policies, grants, and function definitions.

### 3. Rehearse on an isolated development database

Use a disposable Supabase development branch or separate project. Rehearse the migration graph there and stop on the first missing dependency, duplicate version, unsafe privilege change, or data transformation that lacks a verified backfill.

The development branch is usage-billed. Obtain explicit project-owner approval before creating one.

### 4. Choose a history-repair strategy only after the rehearsal

Possible outcomes include:

- replaying verified unapplied migrations in dependency order;
- recording a migration as already applied only when the complete resulting schema is independently verified;
- introducing a new forward-only migration for a missing object or safe correction;
- replacing obsolete migration assumptions with a documented baseline on a newly provisioned project.

Do not edit or rename already-applied migration files. Do not run `supabase db push`, `migration repair`, or ad hoc DDL on production until the exact sequence and expected object diffs have been reviewed.

### 5. Verify runtime contracts before production release

At minimum, verify service-role access and expected write/read behavior for:

- Twelve Data OHLC bars in `market_bars` and `market_ohlcv`;
- QuikStrike options-flow snapshots in `options_flow_snapshots`;
- market-news upserts and stage claims in `market_news`;
- append-only `signal_plan_ledger` and the trade-plan lifecycle/journal tables;
- analyst thesis memory and event history;
- recipient-scoped delivery outbox and delivery receipts;
- broker-confirmed execution event tables, without granting order-placement permissions.

Run the application integration tests against the rehearsed schema. Confirm RLS blocks `anon` and `authenticated` access while the service-role path works as intended. Then take a final backup, apply the reviewed forward-only migration set, and run post-deployment smoke checks.

## Security notes

The inspected project has RLS enabled on the four observed public tables. Their server-side/service-role access model must be preserved; do not add broad `anon` or `authenticated` policies to make the bot work.

A separate advisor warning was observed for the event-trigger function `public.rls_auto_enable()`, which is marked `SECURITY DEFINER` and executable by client roles. Inspect its function body, trigger binding, owner, and ACL before deciding whether to revoke direct execution. Do not change it as part of the schema bootstrap without validating that the event trigger continues to operate.

## Current operational boundary

The 2026-12-26 recovery run completed as a GitHub Actions job but recorded missing-table errors and blocked customer delivery because no authorized Telegram recipients were available. A successful Actions conclusion is not proof that persistence or customer delivery succeeded. The runtime observability improvement merged in PR #234 makes future persistence failures visible by component.

**No production migration, schema repair, RLS change, secret change, recipient change, or broker execution was performed as part of this audit.**


## Additional audited access contracts (2026-12-27)

### Delivery outbox is RPC-only

The repository migration `20261215160000_delivery_outbox.sql` intentionally revokes direct table privileges on `public.delivery_outbox` from `anon`, `authenticated`, and `service_role`. The delivery worker uses the `service_role`-granted `claim_delivery_outbox`, `complete_delivery_outbox`, and `fail_delivery_outbox` SECURITY DEFINER functions. Do not classify a direct `SELECT` permission failure on this table as a failed outbox contract. The read-only Actions preflight (PR #237, merged) excludes this object from direct table probes and lists the RPC contract separately; it deliberately does not invoke state-changing claim/complete/fail functions as a health check.

### RLS event function hardening is staged, not applied

The live catalog audit found `public.rls_auto_enable()` is `SECURITY DEFINER` and executable by `PUBLIC`, `anon`, and `authenticated`. The enabled `ensure_rls` event trigger is attached to it. The forward-only migration under review revokes only `EXECUTE` from `PUBLIC`, `anon`, and `authenticated`; it preserves the function, event-trigger binding, owner, and `service_role` permission. The migration has **not** been applied to the live database. It still requires rehearsal on an isolated development project/branch and a post-change check that the event trigger operates correctly. Creating that isolated branch may incur Supabase usage charges and must be separately approved.

### Operational visibility after delivery

The merged read-only persistence preflight checks direct table visibility using `SELECT * LIMIT 0` and is non-blocking before the live analysis/delivery path. A final Actions gate records core persistence degradation only after delivery attempts and durable runtime-state preservation. This means an Actions run may conclude with failure after a safe delivery attempt; that is intentional observability, not a rollback of delivery. RPC-only delivery objects are documented separately and are never probed by executing state-changing RPCs.


## Static migration audit report (2026-12-27, main `2a176ea3`)

The repository contains **38 SQL migration files**. A new offline audit utility, `scripts/audit_supabase_migrations.py`, inventories each file with a SHA-256 hash and reports duplicate versions, missing or forward table dependencies, unresolved foreign-key references, unmanaged RLS policy targets, policy drops, and destructive DDL. It does not connect to Supabase or execute SQL. Run:

```bash
python scripts/audit_supabase_migrations.py
python scripts/audit_supabase_migrations.py --json
python scripts/audit_supabase_migrations.py --strict
```

The current audit confirms these concrete blockers:

1. **Duplicate version prefix `011`:** `011_gamma_table_full.sql` and `011_news_announcements.sql`. The migration README already says not to rename or reorder them. A replay plan must preserve the historical files and resolve the version collision using a separately reviewed baseline/history strategy.
2. **Missing repository creators for altered tables:** `20261204185500_customer_access_lockdown.sql` alters `public.user_entitlements` and `public.delivery_events`; no SQL migration in the repository creates either table. `20261204190000_delivery_event_observability.sql` also alters `public.delivery_events`.
3. **Missing RLS prerequisites:** `20261205120500_harden_news_bot_rls_initplan.sql` drops/recreates policies on `news_bot.deduped_digests`, `news_bot.raw_events`, and `news_bot.sent_log`, but the repository has no `CREATE SCHEMA news_bot` or table creators for these objects.
4. **Unresolved custom foreign-key dependencies:** `20261008120000_flow_intelligence_backbone_v1.sql` references `public.news_events` and `public.economic_events`; no repository migration creates these tables.
5. **Runtime-only missing object:** `public.app_config` is used by runtime configuration persistence but is not created by any repository migration.
6. **Policy mutation:** the customer lockdown and news-bot hardening migrations use `DROP POLICY IF EXISTS`. These are policy replacements, not harmless table creation, and must be reviewed against the actual target policies before any replay.

The connected Production database currently reports only four `public` tables (`market_news_reactions`, `market_news_revisions`, `quant_forecast_scores`, `quant_trade_reviews`), all with zero rows. The remote migration ledger contains two entries:

| Remote version | Name | Repository filename | Result |
|---|---|---|---|
| `20261222040015` | `quality_tracking` | `20261222130000_quality_tracking.sql` | Version mismatch |
| `20261222040927` | `news_revision_event_time` | `20261222140000_news_revision_event_time.sql` | Version mismatch |

The name correspondence suggests the two newer tracking migrations may have been executed under different remote versions, but this is **not proof** that the complete DDL matches. Compare columns, constraints, indexes, RLS, grants, and function definitions before considering any history repair.

Do not apply the legacy migration directory in bulk. First determine the intended project, build an approved baseline for missing external dependencies, resolve the `011` collision without mutating historical files, and rehearse the exact forward-only sequence on an isolated branch/project. No Production DDL or migration-history repair was performed during this audit.

## OHLCV storage contracts (verified 2026-12-27)

The repository intentionally uses **two different OHLCV tables**. They must not be merged merely because both contain candles:

| Table | Purpose | Writer | Readers | Key contract |
|---|---|---|---|---|
| `public.market_bars` | Historical/research bars with source and instrument provenance | `src.supabase_client.upsert_market_bars` | `src.historical_memory`, `resolve_market_event_outcomes` | `source,instrument,timeframe,bar_time`; includes `is_final` and `provenance` |
| `public.market_ohlcv` | Closed-bar warehouse for lifecycle and plan outcome evaluation; includes symbol and basis | `src.ohlcv_store.upsert_market_ohlcv` | `src.plan_outcome_engine` | `symbol,timeframe,ts_utc`; includes `basis` and `is_closed` |

The runtime writes both contracts from the same validated technical context for different consumers. XAU/USD spot/OHLC source authority remains Twelve Data; the two tables are persistence schemas, not competing market-price providers.

**Repository migration evidence:** migration `019_ohlcv_warehouse.sql` creates `market_ohlcv`. The earlier migration `20261008120000_flow_intelligence_backbone_v1.sql` already creates `market_bars` with the existing writer's composite unique key, `is_final`, `provenance`, a history index, RLS enablement, and service-role-only grants. There is therefore no need to add a second `CREATE TABLE market_bars` migration. The fact that the connected Production project reports the relation missing is a migration-lineage/deployment problem, not proof that the repository lacks a creator.

The connected Production schema inspection still reports **neither table exists**. The Production migration ledger still has only the two previously listed entries and does not establish that migration `019`, migration `20261008120000_flow_intelligence_backbone_v1.sql`, or their historical dependencies have been applied. Do not apply either OHLCV migration in isolation or repair migration history in place until the complete baseline and order are reconciled and rehearsed on an isolated project/branch.

The code-side OHLCV hardening in this branch also:
- derives `market_ohlcv.is_closed` from bar start plus timeframe duration when Twelve Data does not provide an explicit closure flag;
- honors an explicit provider `is_closed` value;
- deduplicates overlapping `(symbol,timeframe,ts_utc)` rows before a single PostgREST upsert batch;
- requires `market_bars.is_final = true` in both historical-memory and event-outcome readers, so in-progress candles are not used as completed research evidence.

No Production DDL, RLS, grants, storage, or migration-history changes were performed.


## Production schema re-inspection (2026-12-28, read-only)

A later read-only inspection observed a materially changed schema compared with the 2026-12-27 snapshot above:

- The public schema now exposes all **21 core-required table names** used by the current preflight contract (with `app_config` treated as optional by the runtime-fallback change under review).
- The preflight's optional research set is only partially present; absent optional tables should yield `PARTIAL`, not block core persistence.
- The public schema also exposes `delivery_outbox`. This remains an RPC-only object: direct privileges for `anon`, `authenticated`, and `service_role` are absent by design. Do not test it with direct SELECT or grant direct table access to make a generic preflight pass.
- The inspected tables reported zero rows at the time of this check. Table existence therefore does **not** prove that the live pipeline has successfully persisted new market data.
- RLS was enabled on the observed tables. The catalog check found no table policies on the inspected tables; `anon` and `authenticated` had no direct SELECT privilege, while `service_role` had the expected direct SELECT/INSERT path for core tables. The outbox exception remains intentional.
- Supabase's migration ledger now contains two additional records: `20261227231000 / baseline_oi_core` and `20261227231025 / baseline_news_plans`. No matching migration files or source SQL for these baseline records were present in the inspected repository `main` tree. Their exact DDL provenance is therefore **unverified**; do not create placeholder migration files or mark repository migrations as applied based only on table-name similarity.
- The original two tracking migration version mismatches remain unresolved.
- The Supabase Security Advisor still reports `public.rls_auto_enable()` as a SECURITY DEFINER function executable by `anon` and `authenticated`. The forward-only revoke migration in the repository has not been verified as applied. Preserve the `ensure_rls` event trigger and rehearse the revoke before Production change.

### Interpretation of the 2026-12-27 live run #3796

The supplied Actions log shows the market collection path itself recovered the expired QuikStrike session, scraped two expirations (`OGF7`, `G5TZ6`), and parsed a 54-strike gamma matrix. It then encountered PostgREST `PGRST205` responses for `app_config`, `options_flow_snapshots`, and `market_bars`. These failures have different roles under the current runtime contract: `app_config` is an optional QuikStrike URL convenience store with an encrypted Actions-cache fallback, while `options_flow_snapshots` and `market_bars` are core-required persistence tables. The final core persistence gate failed because core persistence could not be verified; the missing `app_config` table alone would now yield a partial optional-table result, not core DEGRADED.

The later schema inspection shows those core relations now exist, but this does not retroactively make run #3796 healthy and does not prove the next run will write rows. A fresh run must verify project identity, table visibility through the service-role PostgREST client, actual insert/upsert behavior, and nonzero persisted row counts. Do not weaken the final core persistence gate to make the old run appear successful.

No Production DDL, migration-history repair, grants, policies, or data writes were performed as part of this 2026-12-28 inspection.


## Latest Production catalog snapshot (2026-12-28, read-only)

A subsequent inspection after the preceding snapshot observed **37 public tables**. All 36 objects in the current selectable preflight contract were present, plus the separate RPC-only `delivery_outbox`. All 37 reported RLS enabled. The initial catalog census showed zero rows in every table; a subsequent read-only count after the first successful runtime writes is recorded in the post-baseline verification section below.

The current remote migration ledger contains seven records:

| Remote version | Remote name | Repository source status |
|---|---|---|
| `20261222040015` | `quality_tracking` | Name corresponds to repository `20261222130000_quality_tracking.sql`, but version differs |
| `20261222040927` | `news_revision_event_time` | Name corresponds to repository `20261222140000_news_revision_event_time.sql`, but version differs |
| `20261227231000` | `baseline_oi_core` | No matching migration file in inspected repository `main` |
| `20261227231025` | `baseline_news_plans` | No matching migration file in inspected repository `main` |
| `20261227231045` | `baseline_customers_delivery` | No matching migration file in inspected repository `main` |
| `20261227231334` | `baseline_research_and_execution` | No matching migration file in inspected repository `main` |
| `20261227231346` | `revoke_client_execute_rls_auto_enable` | Corresponds by name to the repository forward migration, but the remote version differs from its filename prefix |

A read-only ACL/catalog query confirmed `public.rls_auto_enable()` remains SECURITY DEFINER, but direct EXECUTE is now denied to `anon` and `authenticated`, retained for `service_role`, and the `ensure_rls` event trigger remains enabled. This is the desired ACL outcome; preserve the event trigger.

The post-write Supabase issue check reported INFO-level lint findings: `rls_enabled_no_policy` affected 37 tables, `unindexed_foreign_keys` affected 9 foreign keys, and `unused_index` affected 35 indexes (down from 43 in the preceding inspection after some indexes were used). No warning/critical findings were returned. RLS with no policies currently leaves `anon` and `authenticated` without direct table access, while the service-role backend path remains available. Do not add broad client policies simply to clear the lint; define least-privilege customer policies only when a client-facing access contract requires them. Reassess index usage after representative production volume, and add only covering FK indexes supported by observed query plans.

All observed tables had RLS enabled. The inspected tables had no RLS policies; `anon` and `authenticated` had no direct SELECT privilege. `service_role` had direct SELECT/INSERT on the inspected core tables. `delivery_outbox` remained intentionally inaccessible directly to `service_role` and must continue to be accessed only through its claim/complete/fail RPCs.

**Interpretation:** The schema-visibility issue shown in live run #3796 has been addressed at the catalog level, and subsequent PostgREST logs now show successful writes to core market-history and OI snapshot resources. This is stronger evidence than table visibility alone, but the write contract is only partially exercised: one OI snapshot is not yet an adequate intraday history baseline, the detailed per-expiry strike tables remain empty, and no trade-plan or broker-execution records are present in this snapshot. Continue validating repeat writes across multiple scheduled runs and the next full-chain checkpoint; do not mark the learning or execution lifecycle operational merely because several inserts returned HTTP 201.

## Post-baseline runtime write verification (2026-12-27 23:21 UTC, read-only)

A follow-up catalog count and the Supabase PostgREST edge logs confirm that the first runtime write wave succeeded after the baseline tables became visible. The following POST requests returned HTTP 201:

- `public.options_flow_snapshots` at `23:21:29.253Z`
- `public.market_bars` at `23:21:12.711Z`
- `public.market_ohlcv` at `23:21:04Z`–`23:21:07Z`
- `public.market_state_snapshots`, `public.structural_nodes`, `public.structural_transitions`, and `public.market_events` at approximately `23:21:33Z`–`23:21:36Z`

The corresponding read-only row counts were:

| Table | Rows | Interpretation |
|---|---:|---|
| `app_config` | 1 | The `quikstrike_url` key is present; value contents were not read. Last updated `23:18:09.509551Z`. |
| `market_news` | 22 | News ingestion rows exist. |
| `market_news_revisions` | 8 | News revision history exists. |
| `market_bars` | 4,000 | Research OHLC bars are now present. |
| `market_ohlcv` | 1,250 | Lifecycle/plan OHLCV bars are now present; this remains a distinct contract from `market_bars`. |
| `options_flow_snapshots` | 1 | One raw OI snapshot header/payload is persisted. |
| `oi_exposure_snapshots` | 1 | One derived exposure snapshot exists. |
| `market_state_snapshots` | 1 | One market-state snapshot exists. |
| `structural_nodes` / `structural_transitions` | 12 / 2 | Structural memory has started recording. |
| `market_events` | 1 | One event record exists. |
| `option_expirations` / `option_strike_observations` | 0 / 0 | Detailed chain expansion has not yet been observed in Production. |
| `oi_flow_events` / `oi_migration_events` | 0 / 0 | No persisted OI flow or migration event rows yet. |
| `trade_plan_journal` / `trade_plan_events` / `signal_plan_ledger` | 0 / 0 / 0 | No persisted trade-plan lifecycle rows in this snapshot. This alone does not establish whether no qualifying plan was generated or whether a later plan path remains unexercised. |
| `trade_execution_events` / `trade_execution_orders` / `trade_execution_positions` | 0 / 0 / 0 | No broker-confirmed execution lifecycle rows; no live broker ingress has been established. |
| `delivery_outbox` / `delivery_events` | 0 / 0 | No durable customer-delivery lifecycle rows in this snapshot. |

The current code separates frequent raw snapshot persistence from detailed chain expansion: `options_flow_snapshots` is written on the normal runtime path, while `option_expirations` and `option_strike_observations` are gated by `policy.persist_chain` and are intended for full-chain checkpoint runs. The supplied desk run showed `persist_chain=false`; its missing detailed strike rows should therefore not be misdiagnosed as a failed raw-snapshot insert. A single snapshot is still insufficient to populate an hour-ago/two-hours-ago baseline; the scheduled cadence must accumulate repeated snapshots before that history becomes usable.

These results establish that the Supabase URL pointed at the expected project and that several PostgREST write paths succeeded. They do **not** demonstrate that every persistence path is healthy, that a full-chain checkpoint completed, that a qualifying trade plan was produced, or that any broker order was placed. No Production DDL or data write was performed by this documentation update; all counts and log observations were read-only.

The four `baseline_*` migration records are remote-only from the repository's current perspective. Obtain and version-control their exact source SQL (or an authoritative schema export and reviewed baseline strategy) before future migrations are based on them. Do not reconstruct or invent their DDL from table names. The two original tracking version mismatches also remain to be reconciled.

No database DDL or data writes were performed by this inspection. The remote schema and migration ledger changed between read-only inspections; the actor and deployment path responsible for those changes are not established by this audit.
