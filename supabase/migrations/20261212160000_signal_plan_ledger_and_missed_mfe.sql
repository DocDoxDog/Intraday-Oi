-- Forward Data Integrity: immutable signal observations and explicit unfilled outcomes.
-- The Signal Ledger is research truth. The trade_plan_journal remains the live lifecycle.

create table if not exists public.signal_plan_ledger (
  signal_id uuid primary key default gen_random_uuid(),
  run_id text not null,
  as_of_ts_utc timestamptz not null,
  expires_at_ts_utc timestamptz not null,
  snapshot_id bigint,
  instrument text not null,
  route text not null default 'UNSPECIFIED',
  direction text not null check (direction in ('LONG', 'SHORT')),
  order_type text,
  entry_price numeric not null,
  stop_loss numeric not null,
  tp1 numeric,
  tp2 numeric,
  tp3 numeric,
  tp4 numeric,
  regime_label text not null default 'UNKNOWN'
    check (regime_label in ('POS_GEX', 'NEG_GEX', 'PINNING', 'UNKNOWN')),
  session_label text not null default 'UNKNOWN',
  gc_xau_basis numeric,
  bid_at_signal numeric,
  ask_at_signal numeric,
  spread_at_signal numeric,
  was_notified boolean not null default false,
  signal_snapshot jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  constraint signal_plan_ledger_expiry_after_signal_chk
    check (expires_at_ts_utc > as_of_ts_utc),
  constraint signal_plan_ledger_price_sane_chk
    check (
      entry_price > 0 and entry_price < 'Infinity'::numeric
      and stop_loss > 0 and stop_loss < 'Infinity'::numeric
      and (tp1 is null or (tp1 > 0 and tp1 < 'Infinity'::numeric))
      and (tp2 is null or (tp2 > 0 and tp2 < 'Infinity'::numeric))
      and (tp3 is null or (tp3 > 0 and tp3 < 'Infinity'::numeric))
      and (tp4 is null or (tp4 > 0 and tp4 < 'Infinity'::numeric))
      and (
        gc_xau_basis is null
        or (gc_xau_basis > '-Infinity'::numeric and gc_xau_basis < 'Infinity'::numeric)
      )
    ),
  constraint signal_plan_ledger_quote_sane_chk
    check (
      (bid_at_signal is null or (bid_at_signal > 0 and bid_at_signal < 'Infinity'::numeric))
      and (ask_at_signal is null or (ask_at_signal > 0 and ask_at_signal < 'Infinity'::numeric))
      and (
        spread_at_signal is null
        or (spread_at_signal >= 0 and spread_at_signal < 'Infinity'::numeric)
      )
    )
);

create index if not exists signal_plan_ledger_asof_idx
  on public.signal_plan_ledger (as_of_ts_utc desc);
create index if not exists signal_plan_ledger_instrument_asof_idx
  on public.signal_plan_ledger (instrument, as_of_ts_utc desc);
create index if not exists signal_plan_ledger_regime_session_idx
  on public.signal_plan_ledger (regime_label, session_label, as_of_ts_utc desc);

alter table public.signal_plan_ledger enable row level security;
create policy signal_plan_ledger_service_role
  on public.signal_plan_ledger
  for all to service_role
  using (true)
  with check (true);
revoke all on table public.signal_plan_ledger from anon, authenticated, service_role;
grant select, insert on table public.signal_plan_ledger to service_role;

-- New paper runs are keyed to immutable signal_id. Keep nullable plan_id only
-- for backward compatibility with any pre-existing PR #189 rows.
alter table public.trade_plan_paper_execution_runs
  add column if not exists signal_id uuid
    references public.signal_plan_ledger(signal_id) on delete cascade,
  add column if not exists gross_r numeric,
  add column if not exists missed_mfe_r numeric,
  add column if not exists recorded_spread_usd numeric;

alter table public.trade_plan_paper_execution_runs
  alter column plan_id drop not null;

alter table public.trade_plan_paper_execution_runs
  add constraint trade_plan_paper_execution_runs_gross_r_finite_chk
    check (
      gross_r is null
      or (gross_r > '-Infinity'::numeric and gross_r < 'Infinity'::numeric)
    ),
  add constraint trade_plan_paper_execution_runs_missed_mfe_r_sane_chk
    check (
      missed_mfe_r is null
      or (missed_mfe_r >= 0 and missed_mfe_r < 'Infinity'::numeric)
    ),
  add constraint trade_plan_paper_execution_runs_recorded_spread_sane_chk
    check (
      recorded_spread_usd is null
      or (recorded_spread_usd >= 0 and recorded_spread_usd < 'Infinity'::numeric)
    );

-- These price/excursion fields are numeric evidence and must never persist NaN/Infinity.
alter table public.trade_plan_paper_execution_runs
  add constraint trade_plan_paper_execution_runs_exit_price_finite_chk
    check (
      exit_price is null
      or (exit_price > '-Infinity'::numeric and exit_price < 'Infinity'::numeric)
    ),
  add constraint trade_plan_paper_execution_runs_mfe_finite_chk
    check (
      mfe is null
      or (mfe > '-Infinity'::numeric and mfe < 'Infinity'::numeric)
    ),
  add constraint trade_plan_paper_execution_runs_mae_finite_chk
    check (
      mae is null
      or (mae > '-Infinity'::numeric and mae < 'Infinity'::numeric)
    );

-- Replace the legacy self-equality check: PostgreSQL numeric NaN compares equal
-- to itself, so r_multiple = r_multiple is not a finite-value guard.
alter table public.trade_plan_journal
  drop constraint if exists trade_plan_journal_r_multiple_finite_chk;

alter table public.trade_plan_journal
  add constraint trade_plan_journal_numeric_fields_finite_chk
  check (
    (cfd_price is null or (cfd_price > '-Infinity'::numeric and cfd_price < 'Infinity'::numeric))
    and (futures_price is null or (futures_price > '-Infinity'::numeric and futures_price < 'Infinity'::numeric))
    and (entry is null or (entry > '-Infinity'::numeric and entry < 'Infinity'::numeric))
    and (stop is null or (stop > '-Infinity'::numeric and stop < 'Infinity'::numeric))
    and (confidence is null or (confidence > '-Infinity'::numeric and confidence < 'Infinity'::numeric))
    and (mfe is null or (mfe > '-Infinity'::numeric and mfe < 'Infinity'::numeric))
    and (mae is null or (mae > '-Infinity'::numeric and mae < 'Infinity'::numeric))
    and (r_multiple is null or (r_multiple > '-Infinity'::numeric and r_multiple < 'Infinity'::numeric))
    and (exit_price is null or (exit_price > '-Infinity'::numeric and exit_price < 'Infinity'::numeric))
  );

alter table public.trade_plan_paper_execution_runs
  drop constraint if exists trade_plan_paper_execution_runs_plan_model_horizon_uq;

alter table public.trade_plan_paper_execution_runs
  add constraint trade_plan_paper_execution_runs_signal_model_horizon_uq
  unique (signal_id, execution_model, outcome_horizon_seconds);

create index if not exists trade_plan_paper_execution_runs_plan_status_idx
  on public.trade_plan_paper_execution_runs (plan_id, status);
create index if not exists trade_plan_paper_execution_runs_session_created_idx
  on public.trade_plan_paper_execution_runs (session, created_at desc);
create index if not exists trade_plan_paper_execution_runs_signal_idx
  on public.trade_plan_paper_execution_runs (signal_id, evaluated_at desc);

alter table public.trade_plan_paper_execution_runs enable row level security;
revoke all on table public.trade_plan_paper_execution_runs from anon, authenticated;
grant select, insert, update, delete on table public.trade_plan_paper_execution_runs to service_role;
