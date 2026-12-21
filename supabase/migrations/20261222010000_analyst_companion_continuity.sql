-- Analyst Companion continuity and lifecycle projection hardening.
-- Additive migration: existing trade-plan status remains a compatibility field.

alter table public.trade_plan_journal
  add column if not exists lifecycle_status text not null default 'PENDING',
  add column if not exists thesis_key text,
  add column if not exists last_event_key text;

create index if not exists trade_plan_journal_lifecycle_status_idx
  on public.trade_plan_journal(instrument, lifecycle_status, updated_at desc);

create table if not exists public.analyst_thesis_memory (
  memory_id uuid primary key default gen_random_uuid(),
  instrument text not null unique,
  thesis_key text not null,
  status text not null default 'VALID',
  market_view text,
  regime text,
  execution_state text,
  primary_thesis text,
  observation text,
  interpretation text,
  evidence_for jsonb not null default '[]'::jsonb,
  evidence_against jsonb not null default '[]'::jsonb,
  what_changes_mind jsonb not null default '{}'::jsonb,
  next_observation text,
  thesis_change jsonb not null default '{}'::jsonb,
  heartbeat_count integer not null default 1,
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  snapshot jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.analyst_thesis_events (
  event_id uuid primary key default gen_random_uuid(),
  instrument text not null,
  thesis_key text not null,
  observed_at timestamptz not null,
  event_type text not null default 'HEARTBEAT',
  thesis_change jsonb not null default '{}'::jsonb,
  thesis_snapshot jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (instrument, thesis_key, observed_at)
);

create index if not exists analyst_thesis_events_time_idx
  on public.analyst_thesis_events(instrument, observed_at desc);

alter table public.analyst_thesis_memory enable row level security;
alter table public.analyst_thesis_events enable row level security;
revoke all on table public.analyst_thesis_memory from anon, authenticated;
revoke all on table public.analyst_thesis_events from anon, authenticated;
grant select, insert, update, delete on table public.analyst_thesis_memory to service_role;
grant select, insert on table public.analyst_thesis_events to service_role;

comment on table public.analyst_thesis_memory is
  'Current Analyst Companion thesis projection, separate from executable trade plans.';
comment on table public.analyst_thesis_events is
  'Append-only thesis heartbeat history for continuity and retrospective review.';
