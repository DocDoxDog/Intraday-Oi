-- Hot-path indexes for the GOLD OI research/runtime tables.
-- Applied to Supabase project mwqmxxipgdhbcmwoqueg on 2026-12-05.

create index if not exists idx_option_expirations_observed_at
  on public.option_expirations (observed_at desc);

create index if not exists idx_option_strike_observations_expiration_observed
  on public.option_strike_observations (expiration_id, observed_at desc);

create index if not exists idx_options_flow_snapshots_asset_captured_at
  on public.options_flow_snapshots (asset_code, captured_at desc);

create index if not exists idx_trade_plan_journal_outcomes_time
  on public.trade_plan_journal (evaluated_at desc)
  where r_multiple is not null;

-- These are redundant because their left-prefix is already covered by
-- stronger composite/unique indexes.
drop index if exists public.trade_plan_journal_run_idx;
drop index if exists public.idx_option_strike_observations_expiry_strike;

comment on index public.idx_option_expirations_observed_at is
  'Hot-path index for point-in-time options expiration retrieval.';

comment on index public.idx_option_strike_observations_expiration_observed is
  'Hot-path join/index for point-in-time option strike observations.';

comment on index public.idx_options_flow_snapshots_asset_captured_at is
  'Hot-path index for latest asset-specific OI snapshot retrieval.';

comment on index public.idx_trade_plan_journal_outcomes_time is
  'Research index for closed trade outcomes ordered by evaluation time.';
