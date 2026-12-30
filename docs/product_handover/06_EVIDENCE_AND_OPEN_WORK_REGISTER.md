# 06 — Evidence and Open Work Register

**Audit timestamp:** 2026-12-26.  
This register is the authority for what was observed during the handover. Re-run checks before implementation because repository and Supabase state can change.

## 1. Connected Supabase project

**LIVE-VERIFIED**
- Project: OI BOT.
- Project ref: rkrzwvplorbwvzgpcokw.
- Organization: WiseGon.co.
- Region: ap-southeast-1.
- Status: ACTIVE_HEALTHY.
- PostgreSQL engine 17; reported version 17.12.0.010.
- Public schema inspection returned four tables:
  - quant_forecast_scores
  - quant_trade_reviews
  - market_news_revisions
  - market_news_reactions
- Each of the four tables had zero rows at audit time.
- Migration history returned two entries:
  - 20261222040015 / quality_tracking
  - 20261222040927 / news_revision_event_time
- Edge Functions returned an empty list.
- Advisor checks completed for security, performance and health.

### Advisor findings

| Finding | Severity | Resource | Required action |
|---|---|---|---|
| anon_security_definer_function_executable | warning | public.rls_auto_enable() | Revoke EXECUTE from PUBLIC, anon and authenticated or move/restrict the function |
| authenticated_security_definer_function_executable | warning | public.rls_auto_enable() | Same remediation |
| rls_enabled_no_policy | info | Four public research/news tables | Confirm grants and intended service-only access; add explicit policies only if client access is needed |
| unused_index | info | market_news_revisions_market_news_revisions_key_idx | Measure query usage before removing |

The function definition inspected is SECURITY DEFINER and has search_path set to pg_catalog. Supabase Advisor explicitly reports that anon and authenticated can execute it through the Data API. A proposed code fix exists in Draft PR #225, but the live finding remains until verified after migration.

Supabase RLS documentation warns that grants and policies are separate controls. RLS enabled without policies is default-deny for those roles, but table/function grants still need to be reviewed explicitly.

## 2. Extension state

The extension catalog returned many available extensions. The following were installed:
- pgcrypto 1.3
- uuid-ossp 1.1
- pg_stat_statements 1.11
- supabase_vault 0.3.2
- plpgsql 1.0

The following were available but not installed:
- pg_partman (default version 5.3.1)
- pg_cron (default version 1.6.4)
- vector (default version 0.8.2)
- pgaudit (default version 17.1)

Do not describe available-but-not-installed extensions as active capabilities.

## 3. Repository migration inventory

The inspected feature branch contains the following migration files:

- 001_init.sql
- 002_create_screenshot_bucket.sql
- 003_add_screenshot_columns.sql
- 004_add_dte_column.sql
- 005_create_customers.sql
- 006_add_cfd_technical_columns.sql
- 008_oi_intelligence.sql
- 009_multi_expiry_options.sql
- 010_add_gamma_table_columns.sql
- 011_gamma_table_full.sql
- 011_news_announcements.sql
- 012_bot_delivery_state.sql
- 013_news_calendar_reconciliation.sql
- 019_ohlcv_warehouse.sql
- 020_market_news.sql
- 20261008120000_flow_intelligence_backbone_v1.sql
- 20261024120000_trade_plan_journal.sql
- 20261204185500_customer_access_lockdown.sql
- 20261204190000_delivery_event_observability.sql
- 20261205120000_trade_plan_outcome_research_hardening.sql
- 20261205120500_harden_news_bot_rls_initplan.sql
- 20261205144200_optimize_oi_hot_paths.sql
- 20261209160000_trade_plan_journal_tp4.sql
- 20261212135944_harden_claim_market_news_stage_search_path_20261212.sql
- 20261212140000_wgc_gold_economics_observations.sql
- 20261212150000_forward_paper_execution_runs.sql
- 20261212160000_signal_plan_ledger_and_missed_mfe.sql
- 20261215150000_signal_plan_tp5_and_paper_target_timestamps.sql
- 20261215151000_market_news_validated_surprise.sql
- 20261215160000_delivery_outbox.sql
- 20261221010000_trade_plan_lifecycle_events.sql
- 20261222010000_analyst_companion_continuity.sql
- 20261222120000_delivery_outbox_hardening.sql
- 20261222130000_quality_tracking.sql
- 20261222140000_news_revision_event_time.sql
- 20261222150000_desk_bias_journal.sql
- 20261226190000_broker_execution_event_ledger.sql

The live migration ledger returned only two versions. This is not a normal state to ignore. It requires a baseline reconciliation before any migration replay.

## 4. Open pull-request dependency register

All listed PRs were open and Draft at the audit point unless stated otherwise. None was merged.

| PR | Title / area | Base branch | Head branch | State |
|---|---|---|---|---|
| #218 | News pipeline reliability | main | upgrade/news-pipeline-reliability-20261225 | Draft, open |
| #221 | QuikStrike/data freshness authority | main | upgrade/data-truth-integrity-20261225 | Draft, open |
| #222 | COT cache resilience | main | upgrade/cot-cache-resilience-20261225 | Draft, open |
| #223 | Supabase persistence preflight | main | upgrade/persistence-preflight-20261225 | Draft, open |
| #224 | Gold expiry / GEX integrity | main | upgrade/gold-expiry-integrity-20261225 | Draft, open |
| #225 | RLS event-trigger function security | main | security/revoke-client-exec-rls-auto-enable-20261225 | Draft, open |
| #226 | Customer news contract | PR #218 branch | fix/customer-news-contract-20261225 | Draft, open |
| #227 | Discord low-noise session schedule | PR #226 branch | feat/discord-low-noise-session-schedule-20261225 | Draft, open |
| #228 | Platform delivery format matrix | PR #227 branch | feat/platform-delivery-formats-20261225 | Draft, open |
| #229 | LINE compact digest and lifecycle alerts | PR #228 branch | feat/line-compact-daily-delivery-20261225 | Draft, open |
| #230 | Price path and broker execution monitoring | PR #229 branch | feat/price-path-options-briefing-20261226 | Draft, open |

PR #230 is a stacked PR whose base is the PR #229 branch, not main. Its code should not be treated as an independently mergeable release until the stack is reviewed and rebased/merged in dependency order.

### PR #230 snapshot

- Head SHA: ca824cd4874f1eb020c840d047ca3f6464f32fd3.
- Base: feat/line-compact-daily-delivery-20261225.
- 54 commits.
- 19 changed files.
- 2,529 additions / 216 deletions.
- Mergeable reported true at inspection.
- Draft and unmerged.
- Vercel comment reported a deployment rate-limit error (>100 free deployments/day), followed by a later Preview marked Ready. Treat Vercel preview and CI test status separately.

### PR #230 latest inspected CI

Run: 943 / ID 51936149314.  
Result: **failure — 4 failed, 1,106 passed, 4 skipped**.

Failures:
1. test_rejected_wall_measures_outcome_in_reversal_direction — missing outcome_m5_15m key.
2. test_wall_interactions_require_and_apply_spot_to_cfd_basis_alignment — observed 3771.0 while test expected 3831.0.
3. test_price_journey_marks_low_coverage_or_stale_m1_as_unavailable — returned NO_DATA while test expected STALE.
4. test_discord_renderer_distinguishes_broker_order_ack_without_fill — expected “Filled: 0.0” in the message but the renderer omitted it.

The first three indicate price-path / wall-outcome behavior and test contract need reconciliation. The fourth is a renderer/test contract mismatch. Fix and rerun CI before marking PR #230 ready.

## 5. Relevant implementation evidence

### Current README claims / describes
- QuikStrike Open Interest View scraper and parser.
- Twelve Data spot and OHLC enrichment.
- Futures-to-CFD basis conversion.
- Telegram and LINE delivery.
- Weekly recap and next-week plan.
- Supabase Storage image archive, private by default.
- Continuous-improvement research loop.
- Trade-plan lifecycle and outcome persistence design.

### Source modules inspected
- src/main.py — orchestration, data sync, delivery claims, degraded alerts.
- src/supabase_client.py — service-role client, screenshot upload, market bar upsert, snapshots, news, OI intelligence, multi-expiry, WGC economics and delivery audit.
- src/technical_analysis.py — OHLC fetch/refresh and technical context.
- src/market_psychology.py — price journey, wall interactions and positioning hypotheses.
- src/desk_voice.py — analyst note from price path and wall reaction.
- src/trade_plan_engine.py — plan construction, validation and active-state logic.
- src/trade_plan_journal.py — plan journal, events, active plan and OHLC lifecycle.
- src/plan_lifecycle.py — stable lifecycle transitions and idempotent event keys.
- src/delivery_outbox.py — durable channel/recipient/event claims.
- src/execution_monitor.py — provider-neutral broker event normalization and order/position aggregation on PR #230.

## 6. Prior diagnostics and data-source caveats

- QuikStrike Gold OI diagnostic returned Put, Call and Vol/Settle series with 144 points but no trustworthy source timestamp/trade date; freshness gate correctly needs a source date.
- CME Silver and WTI public quote / volume-OI pages returned HTTP 403 in the previous diagnostic.
- CME OAuth Options Analytics adapter reported CONFIG_MISSING due absent credentials.
- CME options analytics and CME futures market-data products may be separate entitlements; do not assume an options analytics credential grants volume/OI history.
- No credentials were provided in chat; do not request secrets in a chat message.

## 7. Official documentation references

- Supabase changelog: https://supabase.com/changelog.md
- PostgreSQL partitioning on Supabase: https://supabase.com/docs/guides/database/partitions
- pg_partman: https://supabase.com/docs/guides/database/extensions/pg_partman
- TimescaleDB migration guidance for Supabase Postgres 17: https://supabase.com/docs/guides/database/migrating-to-pg-partman
- Supabase Cron: https://supabase.com/docs/guides/cron
- RLS: https://supabase.com/docs/guides/database/postgres/row-level-security
- Securing the Data API: https://supabase.com/docs/guides/api/securing-your-api

## 8. Audit caveats

- The Supabase audit used connected project metadata, public table listing, migration listing, extension listing, Edge Function listing, Advisor checks and read-only SQL.
- The audit did not apply DDL, change data, inspect secret values or change broker/customer settings.
- The migration inventory was read from the feature branch listed in this package.
- A current public-schema listing is not a complete substitute for a full schema dump and migration diff. Re-run the audit before execution.
