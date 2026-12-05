-- Trade-plan outcome schema for research / optimization.
-- Additive only: no existing rows are deleted or rewritten.

alter table public.trade_plan_journal
  add column if not exists r_multiple numeric,
  add column if not exists outcome_state text,
  add column if not exists outcome_horizon_seconds integer,
  add column if not exists exit_price numeric;

create index if not exists trade_plan_journal_as_of_idx
  on public.trade_plan_journal (as_of desc);

create index if not exists trade_plan_journal_outcome_idx
  on public.trade_plan_journal (status, evaluated_at desc)
  where r_multiple is not null;

create index if not exists trade_plan_journal_run_idx
  on public.trade_plan_journal (run_id);

alter table public.trade_plan_journal
  drop constraint if exists trade_plan_journal_r_multiple_finite_chk;

alter table public.trade_plan_journal
  add constraint trade_plan_journal_r_multiple_finite_chk
  check (r_multiple is null or r_multiple = r_multiple);

create or replace view public.trade_plan_outcomes_research
with (security_invoker = true)
as
select
  plan_id, run_id, instrument, as_of, side, route, state,
  market_bias, market_regime, entry, stop, targets, status,
  entry_hit_at, sl_hit_at, tp1_hit_at, tp2_hit_at, tp3_hit_at,
  exit_price, r_multiple, mfe, mae, outcome_state,
  outcome_horizon_seconds, evaluated_at
from public.trade_plan_journal
where r_multiple is not null
  and status in ('CLOSED','TP1','TP2','TP3','SL','INVALIDATED');

revoke all on public.trade_plan_outcomes_research from anon, authenticated;
grant select on public.trade_plan_outcomes_research to service_role;
