-- Extend immutable research signal geometry and paper outcome timestamps to TP5.
-- This migration is additive and must be applied only after the database service is restored.

alter table public.signal_plan_ledger
  add column if not exists tp5 numeric;

alter table public.signal_plan_ledger
  drop constraint if exists signal_plan_ledger_tp5_finite_chk;

alter table public.signal_plan_ledger
  add constraint signal_plan_ledger_tp5_finite_chk
  check (tp5 is null or (tp5 > 0 and tp5 < 'Infinity'::numeric));

alter table public.trade_plan_paper_execution_runs
  add column if not exists tp4_hit_at timestamptz,
  add column if not exists tp5_hit_at timestamptz;

comment on column public.signal_plan_ledger.tp5 is
  'Fifth source-derived target for the immutable research signal; NULL when not supplied.';
comment on column public.trade_plan_paper_execution_runs.tp5_hit_at is
  'Fifth target timestamp for future multi-stage paper graders; NULL when not reached.';
